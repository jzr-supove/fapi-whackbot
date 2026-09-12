"""Cut your own templates off a frozen screenshot into ``templates/user/``."""

from __future__ import annotations

import logging
import time
import tkinter as tk

import cv2
import numpy as np
from PIL import Image, ImageTk

from ..capture import Region, ScreenCapture, focus_game
from ..config import Config, load
from ..paths import USER_TEMPLATE_PACK, ensure_dirs
from ..winapi import enable_dpi_awareness, virtual_screen

log = logging.getLogger(__name__)

BG = "#14161a"
FG = "#c9d1d9"

KINDS = (
    ("good", "good potato  (whack it)"),
    ("bad", "bad potato   (leave it)"),
    ("ui", "interface landmark"),
)
UI_KEYS = ("ready",)
DEFAULT_NAMES = {"good": "potato_1", "bad": "potato_bad_1", "ui": "ready"}


class TemplateGrabber:
    def __init__(self, cfg: Config | None = None, delay: float = 3.0) -> None:
        self.cfg = cfg if cfg is not None else load()
        self.delay = delay
        self.saved: list[str] = []
        self.selection: Region | None = None
        self._anchor: tuple[int, int] | None = None
        ensure_dirs()

        enable_dpi_awareness()
        vx, vy, vw, vh = virtual_screen()
        if vw <= 0:  # non-Windows
            vx = vy = 0
            vw, vh = 1920, 1080
        self.offset = (vx, vy)
        self.size = (vw, vh)

        self.capture = ScreenCapture()
        self.shot = self._freeze()

        self.root = tk.Tk()
        self.root.title("FAPI-WHACK template capture")
        self.root.geometry(f"{vw}x{vh}+{vx}+{vy}")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)

        self.canvas = tk.Canvas(self.root, highlightthickness=0, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)
        self._rubber = None
        self._show_shot()

        self._build_panel()
        self._bind()

    def _freeze(self) -> np.ndarray:
        raised = focus_game(self.cfg.window_title)
        if self.delay > 0 and not raised:
            print(f"Capturing the screen in {self.delay:.0f}s - make sure a potato is up.")
            for remaining in range(int(self.delay), 0, -1):
                print(f"  {remaining}...", end="\r", flush=True)
                time.sleep(1)
            print(" " * 20, end="\r")
        return self.capture.grab(Region(self.offset[0], self.offset[1], *self.size))

    def _show_shot(self) -> None:
        self._photo = ImageTk.PhotoImage(Image.fromarray(self.shot[:, :, ::-1]))
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, image=self._photo, anchor="nw")
        self._rubber = None

    # -- panel -------------------------------------------------------------- #

    def _build_panel(self) -> None:
        self.panel = tk.Toplevel(self.root)
        self.panel.title("Save template")
        self.panel.geometry("340x520+40+40")
        self.panel.attributes("-topmost", True)
        self.panel.configure(bg=BG)
        self.panel.protocol("WM_DELETE_WINDOW", self.finish)

        tk.Label(self.panel, text="Template capture", bg=BG, fg="white",
                 font=("Segoe UI", 12, "bold")).pack(pady=(10, 2))
        tk.Label(self.panel, bg=BG, fg="#8b949e", font=("Segoe UI", 9), justify="left",
                 text=("Drag a tight box around one thing on the screenshot.\n\n"
                       "R re-freezes the screen · Enter saves · ESC finishes"),
                 ).pack(padx=12, anchor="w")

        self.zoom = tk.Label(self.panel, bg="#000000", width=300, height=140)
        self.zoom.pack(pady=8)

        self.kind = tk.StringVar(value="good")
        for value, text in KINDS:
            tk.Radiobutton(self.panel, text=text, variable=self.kind, value=value,
                           command=self._sync_name, bg=BG, fg=FG, selectcolor="#22262c",
                           activebackground=BG, activeforeground=FG, anchor="w",
                           font=("Consolas", 9)).pack(fill="x", padx=12)

        row = tk.Frame(self.panel, bg=BG)
        row.pack(fill="x", padx=12, pady=(8, 0))
        tk.Label(row, text="name", bg=BG, fg=FG, font=("Consolas", 9)).pack(side="left")
        self.name = tk.Entry(row, bg="#22262c", fg=FG, insertbackground=FG,
                             relief="flat", font=("Consolas", 10))
        self.name.pack(side="left", fill="x", expand=True, padx=(8, 0))
        self.name.insert(0, DEFAULT_NAMES["good"])

        tk.Label(self.panel, bg=BG, fg="#8b949e", font=("Consolas", 8), justify="left",
                 text=f"Landmark names the bot uses: {', '.join(UI_KEYS)}"
                 ).pack(anchor="w", padx=12, pady=(2, 0))

        buttons = tk.Frame(self.panel, bg=BG)
        buttons.pack(fill="x", padx=12, pady=10)
        tk.Button(buttons, text="Save selection", command=self.save_selection, bg="#238636",
                  fg="white", relief="flat", font=("Segoe UI", 9, "bold"), padx=10, pady=5,
                  cursor="hand2").pack(side="left")
        tk.Button(buttons, text="Done", command=self.finish, bg="#1f6feb", fg="white",
                  relief="flat", font=("Segoe UI", 9, "bold"), padx=10, pady=5,
                  cursor="hand2").pack(side="left", padx=6)

        self.status = tk.Label(self.panel, bg=BG, fg="#8ee6a0", font=("Consolas", 9),
                               justify="left", anchor="w", wraplength=310)
        self.status.pack(fill="x", padx=12)

    def _sync_name(self) -> None:
        self.name.delete(0, "end")
        self.name.insert(0, DEFAULT_NAMES[self.kind.get()])

    # -- events ------------------------------------------------------------- #

    def _bind(self) -> None:
        self.canvas.bind("<Button-1>", self.on_press)
        self.canvas.bind("<B1-Motion>", self.on_drag)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)
        for widget in (self.root, self.panel):
            widget.bind("<Escape>", lambda e: self.finish())
            widget.bind("<KeyPress-r>", lambda e: self.refreeze())
            widget.bind("<Return>", lambda e: self.save_selection())
        self.root.after(50, self.root.focus_force)

    def on_press(self, event) -> None:
        self._anchor = (event.x, event.y)
        if self._rubber:
            self.canvas.delete(self._rubber)
        self._rubber = self.canvas.create_rectangle(
            event.x, event.y, event.x, event.y, outline="#00FF88", width=2)

    def on_drag(self, event) -> None:
        if self._anchor is None:
            return
        x0, y0 = self._anchor
        self.canvas.coords(self._rubber, x0, y0, event.x, event.y)
        self._set_selection(x0, y0, event.x, event.y)

    def on_release(self, event) -> None:
        if self._anchor is None:
            return
        x0, y0 = self._anchor
        self._anchor = None
        self._set_selection(x0, y0, event.x, event.y)

    def _set_selection(self, x0, y0, x1, y1) -> None:
        region = Region.from_points(x0, y0, x1, y1)
        if region.w < 2 or region.h < 2:
            self.selection = None
            return
        self.selection = region
        crop = self.shot[region.y: region.bottom, region.x: region.right]
        if crop.size == 0:
            return
        scale = min(300 / crop.shape[1], 140 / crop.shape[0], 8.0)
        preview = cv2.resize(
            crop, (max(1, int(crop.shape[1] * scale)), max(1, int(crop.shape[0] * scale))),
            interpolation=cv2.INTER_NEAREST)
        photo = ImageTk.PhotoImage(Image.fromarray(preview[:, :, ::-1]))
        self.zoom.configure(image=photo)
        self.zoom.image = photo
        self.status.configure(text=f"selection {region.w}×{region.h} px", fg="#8b949e")

    # -- actions ------------------------------------------------------------ #

    def save_selection(self) -> None:
        if self.selection is None:
            self.status.configure(text="drag a box on the screenshot first", fg="#f0883e")
            return
        name = self.name.get().strip().replace(" ", "_") or "unnamed"
        kind = self.kind.get()
        region = self.selection
        crop = self.shot[region.y: region.bottom, region.x: region.right]
        path = USER_TEMPLATE_PACK / f"{kind}_{name}.png"
        ok, buf = cv2.imencode(".png", crop)
        if not ok:
            self.status.configure(text="could not encode the crop", fg="#f85149")
            return
        buf.tofile(str(path))
        self.saved.append(path.name)
        log.info("Saved %s (%dx%d)", path, region.w, region.h)

        note = ""
        if kind == "ui" and name not in UI_KEYS:
            note = f"\n'{name}' is not a landmark the bot uses ({', '.join(UI_KEYS)})"
        self.status.configure(
            text=f"saved {path.name} ({region.w}×{region.h}){note}",
            fg="#f0883e" if note else "#8ee6a0")

        # Auto-increment a trailing number so repeated captures don't overwrite.
        head, _, tail = name.rpartition("_")
        if head and tail.isdigit():
            self.name.delete(0, "end")
            self.name.insert(0, f"{head}_{int(tail) + 1}")

    def refreeze(self) -> str:
        self.root.withdraw()
        self.panel.withdraw()
        self.root.update()
        time.sleep(0.25)
        self.shot = self.capture.grab(Region(self.offset[0], self.offset[1], *self.size))
        self.root.deiconify()
        self.panel.deiconify()
        self._show_shot()
        self.selection = None
        self.status.configure(text="screen re-frozen", fg="#8b949e")
        return "break"

    def finish(self) -> None:
        if self.saved and self.cfg.detection.template_pack != "user":
            self.cfg.detection.template_pack = "user"
            self.cfg.save()
        self.capture.close()
        try:
            self.panel.destroy()
            self.root.destroy()
        except tk.TclError:
            pass

    def run(self) -> list[str]:
        self.root.mainloop()
        return self.saved


def main(cfg: Config | None = None, delay: float = 3.0) -> list[str]:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    saved = TemplateGrabber(cfg, delay).run()
    if saved:
        print(f"Saved {len(saved)} template(s) into {USER_TEMPLATE_PACK}:")
        for name in saved:
            print(f"  {name}")
    else:
        print("No templates saved.")
    return saved


if __name__ == "__main__":
    main()
