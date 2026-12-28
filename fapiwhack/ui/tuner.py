"""Live detection tuner: the bot's view with live scores and threshold sliders.

Click a potato in the preview to teach the colour range. Nothing here clicks.
"""

from __future__ import annotations

import logging
import time
import tkinter as tk

import cv2
import numpy as np
from PIL import Image, ImageTk

from ..align import follow_game_window
from ..capture import ScreenCapture, game_window_area
from ..config import Config, load
from ..detect import (BAD, GOOD, MAX_SENSIBLE_COVERAGE, GridDetector, UiDetector,
                      hsv_mask, ink_coverage, range_from_samples)
from ..templates import TemplatePack

log = logging.getLogger(__name__)

PREVIEW_MAX = (760, 560)
BG = "#14161a"
FG = "#c9d1d9"
ACCENT = "#79c0ff"


class Tuner:
    def __init__(self, cfg: Config | None = None) -> None:
        self.cfg = cfg if cfg is not None else load()
        self.capture = ScreenCapture()
        self.pack = TemplatePack.load(self.cfg.detection.template_pack)
        self.detector = GridDetector(self.cfg, self.pack)
        self.ui = UiDetector(self.cfg, self.pack, self.capture)
        self.samples: list[np.ndarray] = []
        self.frame: np.ndarray | None = None
        self.preview_scale = 1.0
        self.running = True

        self.root = tk.Tk()
        self.root.title("FAPI-WHACK detection tuner")
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self._build()
        self._after_id = self.root.after(60, self.tick)

    # -- layout ------------------------------------------------------------- #

    def _build(self) -> None:
        outer = tk.Frame(self.root, bg=BG)
        outer.pack(fill="both", expand=True, padx=10, pady=10)

        left = tk.Frame(outer, bg=BG)
        left.pack(side="left", fill="both", expand=True)
        self.preview = tk.Label(left, bg="#000000", cursor="crosshair")
        self.preview.pack()
        self.preview.bind("<Button-1>", self.on_sample)
        self.info = tk.Label(left, bg=BG, fg=ACCENT, font=("Consolas", 9),
                             justify="left", anchor="w")
        self.info.pack(fill="x", pady=(8, 0))
        tk.Label(left, bg=BG, fg="#8b949e", font=("Segoe UI", 9), justify="left", anchor="w",
                 text=("Click the bright part of a potato to teach the colour range -\n"
                       "not the bowl or the board. Green box = will whack, red = skip.")
                 ).pack(fill="x", pady=(4, 0))

        right = tk.Frame(outer, bg=BG)
        right.pack(side="left", fill="y", padx=(14, 0))
        self._build_controls(right)

    def _section(self, parent: tk.Misc, title: str) -> tk.Frame:
        tk.Label(parent, text=title, bg=BG, fg="#ffffff",
                 font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(10, 2))
        frame = tk.Frame(parent, bg=BG)
        frame.pack(fill="x")
        return frame

    def _check(self, parent, text, var, command=None) -> None:
        tk.Checkbutton(parent, text=text, variable=var, command=command, bg=BG, fg=FG,
                       selectcolor="#22262c", activebackground=BG, activeforeground=FG,
                       anchor="w", font=("Consolas", 9)).pack(fill="x")

    def _slider(self, parent, label, value, lo, hi, setter, resolution=1) -> tk.DoubleVar:
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x", pady=1)
        tk.Label(row, text=label, bg=BG, fg=FG, width=13, anchor="w",
                 font=("Consolas", 9)).pack(side="left")
        var = tk.DoubleVar(value=value)
        tk.Scale(row, from_=lo, to=hi, resolution=resolution, orient="horizontal",
                 variable=var, command=lambda _v: setter(var.get()), bg=BG, fg=FG,
                 troughcolor="#22262c", highlightthickness=0, length=190,
                 sliderrelief="flat", font=("Consolas", 8)).pack(side="left")
        return var

    def _build_controls(self, parent: tk.Misc) -> None:
        det = self.cfg.detection

        frame = self._section(parent, "Strategy")
        self.strategy = tk.StringVar(value=det.strategy)
        for value, text in (("hybrid", "hybrid   (colour + template veto)"),
                            ("color", "color    (HSV masks only)"),
                            ("template", "template (captured templates only)")):
            tk.Radiobutton(frame, text=text, variable=self.strategy, value=value,
                           command=self._apply_strategy, bg=BG, fg=FG, selectcolor="#22262c",
                           activebackground=BG, activeforeground=FG, anchor="w",
                           font=("Consolas", 9)).pack(fill="x")
        self.require_template = tk.BooleanVar(value=det.require_template)
        self._check(frame, "require a template match too", self.require_template,
                    self._apply_strategy)

        frame = self._section(parent, "Good potato colour (HSV)")
        lo, hi = det.color_good
        self.lo_vars, self.hi_vars = [], []
        for i, (name, limit) in enumerate(zip(("hue", "saturation", "value"), (179, 255, 255))):
            self.lo_vars.append(self._slider(frame, f"{name} min", lo[i], 0, limit,
                                             lambda v, i=i: self._set_color(0, i, v)))
            self.hi_vars.append(self._slider(frame, f"{name} max", hi[i], 0, limit,
                                             lambda v, i=i: self._set_color(1, i, v)))
        self._slider(frame, "min blob px", det.min_pixels, 1, 400,
                     lambda v: setattr(det, "min_pixels", int(v)))
        self.show_mask = tk.BooleanVar(value=True)
        self._check(frame, "tint matching pixels", self.show_mask)

        frame = self._section(parent, "Templates (from 'run.py grab')")
        self._slider(frame, "good thresh", det.good_threshold, 0.0, 1.0,
                     lambda v: setattr(det, "good_threshold", round(v, 2)), resolution=0.01)
        self._slider(frame, "bad thresh", det.bad_threshold, 0.0, 1.0,
                     lambda v: setattr(det, "bad_threshold", round(v, 2)), resolution=0.01)

        frame = self._section(parent, "Banner")
        self._slider(frame, "ready ink min", det.ready_ink_min, 0.0, 0.30,
                     lambda v: setattr(det, "ready_ink_min", round(v, 4)), resolution=0.002)
        self._slider(frame, "ready thresh", det.ready_threshold, 0.0, 1.0,
                     lambda v: setattr(det, "ready_threshold", round(v, 2)), resolution=0.01)
        self.ui_info = tk.Label(frame, bg=BG, fg="#8b949e", font=("Consolas", 9),
                                justify="left", anchor="w")
        self.ui_info.pack(fill="x", pady=(4, 0))

        buttons = tk.Frame(parent, bg=BG)
        buttons.pack(fill="x", pady=(16, 0))
        for text, command, color in (
            ("Undo sample", self.undo_sample, "#6e7681"),
            ("Reset colours", self.reset_defaults, "#8a6d1f"),
            ("Save", self.save, "#238636"),
        ):
            tk.Button(buttons, text=text, command=command, bg=color, fg="white", relief="flat",
                      font=("Segoe UI", 9, "bold"), padx=10, pady=5,
                      cursor="hand2").pack(side="left", padx=(0, 6))

        self.status = tk.Label(parent, bg=BG, fg="#8ee6a0", font=("Consolas", 9),
                               anchor="w", justify="left")
        self.status.pack(fill="x", pady=(8, 0))

    # -- settings ----------------------------------------------------------- #

    def _apply_strategy(self) -> None:
        self.cfg.detection.strategy = self.strategy.get()
        self.cfg.detection.require_template = self.require_template.get()

    def _set_color(self, bound: int, channel: int, value: float) -> None:
        self.cfg.detection.color_good[bound][channel] = int(value)

    def _coverage(self, hsv_range) -> float:
        return ink_coverage(self.frame, *hsv_range) if self.frame is not None else 0.0

    def _apply_range(self, hsv_range) -> None:
        self.cfg.detection.color_good = hsv_range
        for i in range(3):
            self.lo_vars[i].set(int(hsv_range[0][i]))
            self.hi_vars[i].set(int(hsv_range[1][i]))

    def on_sample(self, event) -> None:
        """Widen the good-colour range to include the clicked pixels.

        A sample that would make the range cover most of the playfield (a click
        on the bowl or board) is refused.
        """
        if self.frame is None:
            return
        fx = int(event.x / self.preview_scale)
        fy = int(event.y / self.preview_scale)
        h, w = self.frame.shape[:2]
        if not (0 <= fx < w and 0 <= fy < h):
            return
        patch = self.frame[max(0, fy - 2): fy + 3, max(0, fx - 2): fx + 3]
        hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV).reshape(-1, 3)

        candidate = range_from_samples(self.samples + [hsv], Config().detection.color_good)
        coverage = self._coverage(candidate)
        if coverage > MAX_SENSIBLE_COVERAGE:
            med = np.median(hsv, axis=0).astype(int)
            self.status.configure(
                text=(f"Refused: H{med[0]} S{med[1]} V{med[2]} would make the range match\n"
                      f"{coverage:.0%} of the playfield. Click the bright part of a potato."),
                fg="#f85149")
            return

        self.samples.append(hsv)
        self._apply_range(candidate)
        lo, hi = candidate
        self.status.configure(
            text=(f"{len(self.samples)} sample(s) → H{lo[0]}-{hi[0]} S{lo[1]}-{hi[1]} "
                  f"V{lo[2]}-{hi[2]}   covers {coverage:.1%}"),
            fg="#8ee6a0")

    def undo_sample(self) -> None:
        if not self.samples:
            self.status.configure(text="no samples to undo", fg="#8b949e")
            return
        self.samples.pop()
        self._apply_range(range_from_samples(self.samples, Config().detection.color_good))
        self.status.configure(text=f"undone - {len(self.samples)} sample(s) left", fg="#8b949e")

    def reset_defaults(self) -> None:
        stock = Config().detection
        self.samples.clear()
        self._apply_range([list(v) for v in stock.color_good])
        self.cfg.detection.color_bad = [list(v) for v in stock.color_bad] if stock.color_bad else None
        self.cfg.detection.min_pixels = stock.min_pixels
        self.status.configure(text="colour ranges reset to the defaults", fg="#8ee6a0")

    def save(self) -> None:
        self._apply_strategy()
        self.cfg.save()
        self.status.configure(text="saved to config.json", fg="#8ee6a0")

    # -- live loop ---------------------------------------------------------- #

    def tick(self) -> None:
        if not self.running:
            return
        now = time.monotonic()
        if now >= getattr(self, "_next_follow", 0.0):
            self._next_follow = now + 0.5
            follow_game_window(self.cfg, game_window_area(self.cfg.window_title),
                               self.capture.grab)
        try:
            self.render()
        except Exception as exc:  # keep the window alive if a frame goes wrong
            log.exception("tuner frame failed: %s", exc)
            self.status.configure(text=f"error: {exc}", fg="#f85149")
        self._after_id = self.root.after(60, self.tick)

    def render(self) -> None:
        area = self.cfg.play_area
        started = time.perf_counter()
        self.frame = self.capture.grab(area)
        scan = self.detector.scan(self.frame)
        scan_ms = (time.perf_counter() - started) * 1000

        canvas = self.frame.copy()
        if self.show_mask.get() and self.cfg.detection.strategy in ("color", "hybrid"):
            hsv = cv2.cvtColor(self.frame, cv2.COLOR_BGR2HSV)
            mask = hsv_mask(hsv, *self.cfg.detection.color_good)
            tint = np.zeros_like(canvas)
            tint[:, :, 1] = 255
            canvas = np.where(mask[:, :, None] > 0,
                              cv2.addWeighted(canvas, 0.45, tint, 0.55, 0), canvas)

        for cell in scan.cells:
            region = self.cfg.grid.cell_region(cell.row, cell.col)
            x0, y0 = region.x - area.x, region.y - area.y
            color = {GOOD: (60, 255, 60), BAD: (60, 60, 255)}.get(cell.label, (110, 110, 110))
            cv2.rectangle(canvas, (x0, y0), (x0 + region.w, y0 + region.h), color,
                          2 if cell.label in (GOOD, BAD) else 1)
            caption = f"{cell.good_area}"
            if cell.good_score or cell.bad_score:
                caption += f" {cell.good_score:.2f}/{cell.bad_score:.2f}"
            cv2.putText(canvas, caption, (x0 + 3, y0 + 14), cv2.FONT_HERSHEY_SIMPLEX,
                        0.4, color, 1, cv2.LINE_AA)
            if cell.hit:
                cv2.drawMarker(canvas, (cell.point[0] - area.x, cell.point[1] - area.y),
                               (0, 255, 255), cv2.MARKER_CROSS, 14, 2)
        self._show(canvas)

        coverage = self._coverage(self.cfg.detection.color_good)
        bad = sum(1 for c in scan.cells if c.label == BAD)
        too_wide = coverage > MAX_SENSIBLE_COVERAGE
        note = (f"colour range matches {coverage:.0%} of the playfield - far too wide, "
                "press 'Reset colours'" if too_wide
                else f"colour range matches {coverage:.1%} of the playfield")
        self.info.configure(
            text=(f"capture {area.w}×{area.h} @ ({area.x},{area.y})   "
                  f"backend {self.capture.backend}\n"
                  f"scan {scan_ms:5.1f} ms   hits {len(scan.hits)}   skipped-bad {bad}\n"
                  f"{note}"),
            fg="#f85149" if too_wide else ACCENT)

        is_ready = self.ui.ready()
        is_over = self.ui.game_over()
        self.ui_info.configure(
            text=(f"banner ink {self.ui.last_ready_ink * 100:5.2f}%   "
                  f"{'READY' if is_ready else ('round over' if is_over else 'busy')}"),
            fg="#8ee6a0" if is_ready else "#8b949e")

    def _show(self, bgr: np.ndarray) -> None:
        h, w = bgr.shape[:2]
        self.preview_scale = min(PREVIEW_MAX[0] / w, PREVIEW_MAX[1] / h, 1.0)
        if self.preview_scale < 1.0:
            bgr = cv2.resize(bgr, (int(w * self.preview_scale), int(h * self.preview_scale)),
                             interpolation=cv2.INTER_AREA)
        photo = ImageTk.PhotoImage(Image.fromarray(bgr[:, :, ::-1]))
        self.preview.configure(image=photo)
        self.preview.image = photo  # keep a reference or Tk drops the pixels

    # -- lifecycle ---------------------------------------------------------- #

    def close(self) -> None:
        self.running = False
        if self._after_id is not None:
            try:
                self.root.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None
        self.capture.close()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def main(cfg: Config | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    from ..winapi import enable_dpi_awareness

    enable_dpi_awareness()
    Tuner(cfg).run()


if __name__ == "__main__":
    main()
