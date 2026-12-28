"""Drag-and-drop setup of the grid, the START button and the banner region.

Three markers define the whole grid: the top-left toilet, the one to its right
(column spacing) and the one below it (row spacing).
"""

from __future__ import annotations

import logging
from tkinter import messagebox

import numpy as np

from ..align import follow_game_window
from ..capture import Region, ScreenCapture, game_window_area
from ..config import Config, Point, load
from ..detect import GridDetector, save_playfield_reference
from ..paths import CONFIG_FILE
from ..templates import TemplatePack
from .overlay import PALETTE, ControlPanel, OverlayWindow

log = logging.getLogger(__name__)

HANDLE_HIT = 13  # click radius, in pixels, for handles
MIN_CELL = 12
MIN_REGION = 24

SELECTION_ORDER = ["origin", "pitch_x", "pitch_y", "cell_size", "start",
                   "ready_move", "ready_resize", "grid"]


class SetupTool:
    def __init__(self, cfg: Config | None = None, delay: float = 3.0) -> None:
        self.cfg = cfg if cfg is not None else load()
        self.saved = False
        self.show_all_cells = True
        self.selected = "origin"
        self._drag: tuple[str, int, int] | None = None

        self.overlay = OverlayWindow("FAPI-WHACK setup", delay=delay,
                                     window_title=self.cfg.window_title)
        self._sync_window()
        self._seed_defaults()
        self._build_panel()
        self._bind()
        self.redraw()

    def _sync_window(self) -> None:
        """Tie the markers to where the game window is in the screenshot.

        If it moved or was resized since the setup was saved, the markers
        follow it. If it can't be found, the saved setup won't follow it later.
        """
        area = game_window_area(self.cfg.window_title)
        if area is None:
            self.cfg.window = None
            log.warning("No window titled %r - the setup will work, but won't follow the "
                        "game window if it moves", self.cfg.window_title)
        elif self.cfg.window is None:
            self.cfg.window = area  # first setup: the markers are placed against this
        elif follow_game_window(self.cfg, area, self._frozen) is not None:
            self.cfg.window = area
            log.warning("Couldn't find the toilets at the new window size - place the "
                        "markers by hand")

    def _seed_defaults(self) -> None:
        """Place unconfigured elements somewhere visible."""
        vw, vh = self.overlay.size
        cx, cy = self.overlay.to_screen(vw // 2, vh // 2)
        grid = self.cfg.grid

        if not (grid.origin.x or grid.origin.y):
            grid.pitch = Point(max(60, vw // 14), max(60, vh // 8))
            grid.cell = Point(int(grid.pitch.x * 0.5), int(grid.pitch.y * 0.4))
            grid.origin = Point(
                cx - (grid.cols - 1) * grid.pitch.x // 2,
                cy - (grid.rows - 1) * grid.pitch.y // 2,
            )
        if not (self.cfg.start_button.x or self.cfg.start_button.y):
            bounds = grid.bounds()
            self.cfg.start_button = Point(bounds.center[0], bounds.bottom + 80)
        if self.cfg.region("ready") is None:
            self.cfg.set_region(
                "ready",
                Region.centered(self.cfg.start_button.x, self.cfg.start_button.y, 200, 80),
            )

    # -- control panel ------------------------------------------------------ #

    def _build_panel(self) -> None:
        self.panel = ControlPanel(self.overlay.root, "FAPI-WHACK setup", "470x560+40+40")
        self.panel.text_block([
            "Position these over the Whack-A-Potato screen:",
            "",
            "  ①  YELLOW ring  →  centre of the TOP-LEFT toilet bowl",
            "  ②  ORANGE ring  →  centre of the bowl to its RIGHT",
            "  ③  PINK ring    →  centre of the bowl BELOW it",
            "  ■  GREEN corner →  search box size - keep it inside the bowl",
            "  ✥  START cross  →  the START button",
            "  □  BLUE box     →  the banner above the playfield",
            "",
            "Put the blue box on the banner that reads 'Potatoes are ready...',",
            "not on the START button - the button looks the same during cooldown.",
        ])
        self.panel.text_block([
            "Drag inside a box to move it; ✥ grips move, corner squares resize.",
            "Arrow keys nudge 1px (Shift 10px) · Tab cycles · G toggles the grid",
            "R re-takes the screenshot · SPACE saves · ESC cancels",
        ], color="#8b949e")
        self.readout = self.panel.text_block([], color="#79c0ff", font_size=9)
        self.panel.button("Save (Space)", self.save)
        self.panel.button("Re-freeze (R)", self.refreeze, color="#1f6feb")
        self.panel.button("Cancel (Esc)", self.cancel, color="#6e2f2f")

    # -- events ------------------------------------------------------------- #

    def _bind(self) -> None:
        canvas = self.overlay.canvas
        canvas.bind("<Button-1>", self.on_press)
        canvas.bind("<B1-Motion>", self.on_drag)
        canvas.bind("<ButtonRelease-1>", self.on_release)
        for widget in (self.overlay.root, self.panel.window):
            for key in ("<KeyPress-space>", "<KeyPress-s>", "<KeyPress-S>"):
                widget.bind(key, lambda e: self.save())
            widget.bind("<Escape>", lambda e: self.cancel())
            widget.bind("<KeyPress-g>", lambda e: self.toggle_cells())
            widget.bind("<KeyPress-r>", lambda e: self.refreeze())
            widget.bind("<KeyPress-R>", lambda e: self.refreeze())
            widget.bind("<Tab>", self.cycle_selection)
            for key, dx, dy in (("Left", -1, 0), ("Right", 1, 0), ("Up", 0, -1), ("Down", 0, 1)):
                widget.bind(f"<KeyPress-{key}>", lambda e, dx=dx, dy=dy: self.nudge(dx, dy))
                widget.bind(f"<Shift-KeyPress-{key}>",
                            lambda e, dx=dx, dy=dy: self.nudge(dx * 10, dy * 10))
        self.panel.window.protocol("WM_DELETE_WINDOW", self.cancel)

    def _points(self) -> dict[str, tuple[int, int]]:
        grid = self.cfg.grid
        return {
            "origin": grid.cell_center(0, 0),
            "pitch_x": grid.cell_center(0, 1),
            "pitch_y": grid.cell_center(1, 0),
            "start": self.cfg.start_button.as_tuple(),
        }

    def _cell_size_handle(self) -> tuple[int, int]:
        first = self.cfg.grid.cell_region(0, 0)
        return first.right, first.bottom

    def hit_test(self, sx: int, sy: int) -> str | None:
        """Which element is under the screen point, most specific first."""
        def near(px, py):
            return abs(sx - px) <= HANDLE_HIT and abs(sy - py) <= HANDLE_HIT

        if near(*self._cell_size_handle()):
            return "cell_size"
        ready = self.cfg.region("ready")
        if ready is not None:
            if near(ready.right, ready.bottom):
                return "ready_resize"
            if near(ready.x, ready.y):
                return "ready_move"
        bounds = self.cfg.play_area
        if near(bounds.x, bounds.y):
            return "grid"
        for name, (px, py) in self._points().items():
            if near(px, py):
                return name
        if ready is not None and ready.contains(sx, sy):
            return "ready_move"
        if bounds.contains(sx, sy):
            return "grid"
        return None

    def on_press(self, event) -> None:
        sx, sy = self.overlay.to_screen(event.x, event.y)
        name = self.hit_test(sx, sy)
        self._drag = (name, sx, sy) if name else None
        if name:
            self.selected = name
            self.redraw()

    def on_drag(self, event) -> None:
        if self._drag is None:
            return
        name, last_x, last_y = self._drag
        sx, sy = self.overlay.to_screen(event.x, event.y)
        self.apply_move(name, sx - last_x, sy - last_y, sx, sy)
        self._drag = (name, sx, sy)
        self.redraw()

    def on_release(self, event) -> None:
        self._drag = None

    def _handle_position(self, name: str) -> tuple[int, int]:
        if name == "cell_size":
            return self._cell_size_handle()
        ready = self.cfg.region("ready")
        if name == "ready_resize" and ready is not None:
            return ready.right, ready.bottom
        return self._points().get(name, (0, 0))

    def nudge(self, dx: int, dy: int) -> str:
        px, py = self._handle_position(self.selected)
        self.apply_move(self.selected, dx, dy, px + dx, py + dy)
        self.redraw()
        return "break"

    def cycle_selection(self, event=None) -> str:
        index = SELECTION_ORDER.index(self.selected) if self.selected in SELECTION_ORDER else -1
        self.selected = SELECTION_ORDER[(index + 1) % len(SELECTION_ORDER)]
        self.redraw()
        return "break"

    def apply_move(self, name: str, dx: int, dy: int, sx: int, sy: int) -> None:
        """Apply a drag or nudge on ``name`` to the config."""
        grid = self.cfg.grid
        if name in ("origin", "grid"):
            grid.origin = Point(grid.origin.x + dx, grid.origin.y + dy)
        elif name == "pitch_x":
            grid.pitch = Point(max(MIN_CELL, grid.pitch.x + dx), grid.pitch.y)
            grid.clamp_cell(MIN_CELL)
        elif name == "pitch_y":
            grid.pitch = Point(grid.pitch.x, max(MIN_CELL, grid.pitch.y + dy))
            grid.clamp_cell(MIN_CELL)
        elif name == "cell_size":
            cx, cy = grid.cell_center(0, 0)
            grid.cell = Point(max(MIN_CELL, (sx - cx) * 2), max(MIN_CELL, (sy - cy) * 2))
            grid.clamp_cell(MIN_CELL)
        elif name == "start":
            self.cfg.start_button = Point(self.cfg.start_button.x + dx,
                                          self.cfg.start_button.y + dy)
        elif name in ("ready_move", "ready_resize"):
            r = self.cfg.region("ready")
            if r is None:
                return
            if name == "ready_move":
                r = Region(r.x + dx, r.y + dy, r.w, r.h)
            else:
                r = Region(r.x, r.y, max(MIN_REGION, sx - r.x), max(MIN_REGION, sy - r.y))
            self.cfg.set_region("ready", r)

    def refreeze(self) -> str:
        self.panel.window.withdraw()  # keep the panel out of the screenshot
        self.panel.window.update()
        self.overlay.refreeze()
        self._sync_window()
        self.panel.window.deiconify()
        self.redraw()
        self.panel.set_status("screen re-frozen")
        return "break"

    def toggle_cells(self) -> str:
        self.show_all_cells = not self.show_all_cells
        self.redraw()
        return "break"

    # -- drawing ------------------------------------------------------------ #

    def redraw(self) -> None:
        overlay = self.overlay
        overlay.clear()
        grid = self.cfg.grid
        c = overlay.to_canvas

        bounds = self.cfg.play_area
        bx, by = c(bounds.x, bounds.y)
        overlay.canvas.create_rectangle(
            bx, by, bx + bounds.w, by + bounds.h, outline=PALETTE["grid"],
            width=4 if self.selected == "grid" else 2, dash=(6, 4),
        )
        overlay.tab(bx + 14, by, f"MOVE WHOLE GRID  ·  CAPTURE AREA {bounds.w}×{bounds.h}px",
                    PALETTE["grid"])
        overlay.move_handle(bx, by, PALETTE["grid"])

        cells = list(grid.cells()) if self.show_all_cells else [next(iter(grid.cells()))]
        for _, row, col, region in cells:
            rx, ry = c(region.x, region.y)
            first = row == 0 and col == 0
            overlay.canvas.create_rectangle(
                rx, ry, rx + region.w, ry + region.h,
                outline=PALETTE["origin"] if first else PALETTE["cell"], width=3 if first else 1,
            )
            cx, cy = c(*grid.cell_center(row, col))
            overlay.canvas.create_oval(cx - 2, cy - 2, cx + 2, cy + 2,
                                       fill=PALETTE["cell"], outline="")

        hx, hy = c(*self._cell_size_handle())
        overlay.handle(hx, hy, PALETTE["cell"], 11)
        overlay.label(hx + 10, hy + 10, f"search box {grid.cell.x}×{grid.cell.y}",
                      PALETTE["cell"], size=9)

        # Numbers go inside the rings; captions hang off in different directions
        # so they don't overlap when toilets are close together.
        markers = (
            ("origin", "1", "", PALETTE["origin"]),
            ("pitch_x", "2", f"+{grid.pitch.x}px →", PALETTE["pitch_x"]),
            ("pitch_y", "3", f"↓ +{grid.pitch.y}px", PALETTE["pitch_y"]),
        )
        points = self._points()
        for name, number, caption, color in markers:
            px, py = c(*points[name])
            radius = 16 if name == self.selected else 12
            overlay.canvas.create_oval(px - radius, py - radius, px + radius, py + radius,
                                       outline=color, width=4)
            overlay.label(px, py, number, color, anchor="center", size=11)
            if name == "pitch_x":
                overlay.label(px + radius + 8, py, caption, color, anchor="w", size=9)
            elif name == "pitch_y":
                overlay.label(px, py + radius + 8, caption, color, anchor="n", size=9)

        sx, sy = c(*points["start"])
        overlay.crosshair(sx, sy, PALETTE["start"], arm=18, width=4)
        overlay.label(sx + 22, sy, "START BUTTON", PALETTE["start"])

        ready = self.cfg.region("ready")
        if ready is not None:
            rx, ry = c(ready.x, ready.y)
            selected = self.selected in ("ready_move", "ready_resize")
            overlay.canvas.create_rectangle(rx, ry, rx + ready.w, ry + ready.h,
                                            outline=PALETTE["ready"],
                                            width=4 if selected else 2, dash=(4, 3))
            overlay.tab(rx + 14, ry, f"READY BANNER  {ready.w}×{ready.h}", PALETTE["ready"])
            overlay.move_handle(rx, ry, PALETTE["ready"])
            overlay.handle(rx + ready.w, ry + ready.h, PALETTE["ready"], 13)

        self._update_readout()
        self.panel.lift()

    def _frozen(self, region: Region) -> np.ndarray:
        """A region of the frozen screenshot, padded black where it runs off it."""
        ox, oy = self.overlay.offset
        shot = self.overlay._shot
        out = np.zeros((region.h, region.w, 3), shot.dtype)
        x0, y0 = region.x - ox, region.y - oy
        left, top = max(0, x0), max(0, y0)
        right, bottom = min(shot.shape[1], x0 + region.w), min(shot.shape[0], y0 + region.h)
        if right > left and bottom > top:
            out[top - y0: bottom - y0, left - x0: right - x0] = shot[top:bottom, left:right]
        return out

    def _frozen_play_area(self) -> np.ndarray:
        return self._frozen(self.cfg.play_area)

    def _false_positives(self) -> tuple[int, int]:
        """(cells reading as a potato, total cells) on the frozen screenshot."""
        detector = GridDetector(self.cfg, TemplatePack())
        scan = detector.scan(self._frozen_play_area())
        return len(scan.hits), len(scan.cells)

    def _update_readout(self) -> None:
        grid = self.cfg.grid
        ready = self.cfg.region("ready")
        area = self.cfg.play_area
        firing, total = self._false_positives()
        lines = [
            f"selected      {self.selected}",
            f"origin        {grid.origin.x}, {grid.origin.y}",
            f"pitch         {grid.pitch.x} × {grid.pitch.y}",
            f"search box    {grid.cell.x} × {grid.cell.y}"
            f"  ({grid.cell.x / max(1, grid.pitch.x):.0%} × {grid.cell.y / max(1, grid.pitch.y):.0%}"
            " of pitch)",
            f"capture area  {area.w} × {area.h}",
            f"start button  {self.cfg.start_button.x}, {self.cfg.start_button.y}",
            f"banner box    {ready.w} × {ready.h}" if ready else "banner box    -",
            f"cells firing  {firing} of {total}",
        ]
        self.readout.configure(text="\n".join(lines))

        # On an empty board this must read zero.
        if firing == 0:
            self.panel.set_status("search box looks clean - no empty cell reads as a potato")
        elif firing >= total:
            self.panel.set_status(
                f"ALL {total} cells read as a potato - the search box is over the\n"
                "wooden board, which is potato-coloured. Drag the green corner in.",
                "#f85149")
        else:
            self.panel.set_status(
                f"{firing} of {total} cells read as a potato. If the board is empty,\n"
                "shrink the search box until this reads 0.", "#f0883e")

    # -- actions ------------------------------------------------------------ #

    def _validate(self) -> list[str]:
        problems = []
        grid = self.cfg.grid
        ready = self.cfg.region("ready")
        if grid.pitch.x < MIN_CELL * 2 or grid.pitch.y < MIN_CELL * 2:
            problems.append("The toilet spacing looks far too small - check markers 2 and 3.")
        if ready is None:
            problems.append("No banner region: the bot can't tell ready from cooldown.")
        elif ready.contains(*grid.cell_center(0, 0)):
            problems.append("The banner region overlaps the grid; it belongs on the banner.")
        firing, total = self._false_positives()
        if total and firing >= total:
            problems.append(f"All {total} cells read as a potato on this screenshot - the "
                            "search box is over the wooden board.")
        with ScreenCapture() as capture:
            offscreen = [f"{r},{c}" for _, r, c, region in grid.cells()
                         if capture.is_offscreen(region)]
        if offscreen:
            problems.append("These cells fall outside the desktop: " + ", ".join(offscreen))
        return problems

    def save(self) -> str:
        problems = self._validate()
        if problems:
            message = "\n\n".join(problems) + "\n\nSave anyway?"
            if not messagebox.askyesno("Check your setup", message, parent=self.panel.window):
                return "break"
        self._save_playfield_reference()
        self.cfg.save()
        self.saved = True
        log.info("Configuration written to %s", CONFIG_FILE)
        self.close()
        return "break"

    def _save_playfield_reference(self) -> None:
        frame = self._frozen_play_area()
        # Only record it if this really is the minigame board.
        if GridDetector(self.cfg, TemplatePack()).bowl_score(frame) < 0.5:
            log.warning("This does not look like the Whack-A-Potato board, so no playfield "
                        "reference was saved. Open the minigame and run 'python run.py reference'.")
            return
        try:
            save_playfield_reference(frame)
        except Exception as exc:
            log.warning("Could not save the playfield reference: %s", exc)

    def cancel(self) -> str:
        if messagebox.askyesno("Cancel setup", "Exit without saving?", parent=self.panel.window):
            self.close()
        return "break"

    def close(self) -> None:
        self.panel.destroy()
        self.overlay.destroy()

    def run(self) -> bool:
        self.overlay.run()
        return self.saved


def main(cfg: Config | None = None, delay: float = 3.0) -> bool:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    tool = SetupTool(cfg, delay=delay)
    print("Position the markers over the game, then press SPACE to save (ESC cancels).")
    return tool.run()


if __name__ == "__main__":
    main()
