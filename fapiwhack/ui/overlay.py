"""Fullscreen canvas over a frozen screenshot of the desktop, plus a control panel.

A screenshot backdrop (rather than a see-through window) keeps every pixel
clickable - Windows makes colour-keyed transparent pixels click-through.
"""

from __future__ import annotations

import time
import tkinter as tk

from ..winapi import enable_dpi_awareness, virtual_screen

PALETTE = {
    "grid": "#00E5FF",
    "cell": "#00FF88",
    "origin": "#FFD400",
    "pitch_x": "#FF7A00",
    "pitch_y": "#FF00C8",
    "start": "#FFEB3B",
    "ready": "#4FC3F7",
    "text": "#FFFFFF",
    "shadow": "#101010",
}


class OverlayWindow:
    """Covers every monitor with a frozen screenshot to draw on."""

    def __init__(self, title: str = "FAPI-WHACK", delay: float = 0.0,
                 window_title: str = "") -> None:
        enable_dpi_awareness()
        self.window_title = window_title
        self._photo = None
        self._capture_screen(delay)

        self.root = tk.Tk()
        self.root.title(title)

        vx, vy, vw, vh = virtual_screen()
        if vw <= 0 or vh <= 0:  # non-Windows
            vx, vy = 0, 0
            vw, vh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.offset = (vx, vy)
        self.size = (vw, vh)

        self.root.geometry(f"{vw}x{vh}+{vx}+{vy}")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg="#000000")
        self.canvas = tk.Canvas(self.root, bg="#000000", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self._draw_backdrop()
        self.root.after(50, self.root.focus_force)

    # -- backdrop ----------------------------------------------------------- #

    def _capture_screen(self, delay: float = 0.0) -> None:
        from ..capture import Region, ScreenCapture, focus_game

        raised = focus_game(self.window_title)
        if delay > 0 and not raised:
            print(f"Freezing the screen in {delay:.0f}s - "
                  "bring the Whack-A-Potato screen to the front.")
            for remaining in range(int(delay), 0, -1):
                print(f"  {remaining}...", end="\r", flush=True)
                time.sleep(1)
            print(" " * 24, end="\r")

        vx, vy, vw, vh = virtual_screen()
        with ScreenCapture() as capture:
            self._shot = capture.grab(Region(vx, vy, vw or 1920, vh or 1080))

    def _draw_backdrop(self) -> None:
        from PIL import Image, ImageTk

        self._photo = ImageTk.PhotoImage(Image.fromarray(self._shot[:, :, ::-1]))
        self.canvas.create_image(0, 0, image=self._photo, anchor="nw")

    def refreeze(self) -> None:
        """Re-take the screenshot, e.g. after the game window moved."""
        self.root.withdraw()
        self.root.update()
        time.sleep(0.25)
        self._capture_screen(0)
        self.root.deiconify()
        self.root.attributes("-topmost", True)
        self._draw_backdrop()

    # -- coordinates -------------------------------------------------------- #

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        return (int(x) + self.offset[0], int(y) + self.offset[1])

    def to_canvas(self, x: float, y: float) -> tuple[int, int]:
        return (int(x) - self.offset[0], int(y) - self.offset[1])

    # -- drawing ------------------------------------------------------------ #

    def label(self, x: float, y: float, text: str, color: str, anchor: str = "w",
              size: int = 10) -> None:
        """Text with a dark drop shadow, readable over any background."""
        font = ("Segoe UI", size, "bold")
        self.canvas.create_text(x + 1, y + 1, text=text, fill=PALETTE["shadow"],
                                anchor=anchor, font=font)
        self.canvas.create_text(x, y, text=text, fill=color, anchor=anchor, font=font)

    def tab(self, x: float, y: float, text: str, color: str) -> None:
        """A filled label strip above a box."""
        width = max(60, 8 * len(text) + 14)
        self.canvas.create_rectangle(x, y - 18, x + width, y, fill=color, outline="")
        self.canvas.create_text(x + 7, y - 9, text=text, fill="#101010",
                                anchor="w", font=("Segoe UI", 9, "bold"))

    def crosshair(self, x: float, y: float, color: str, arm: int = 14, width: int = 3) -> None:
        self.canvas.create_line(x - arm, y, x + arm, y, fill=color, width=width)
        self.canvas.create_line(x, y - arm, x, y + arm, fill=color, width=width)
        self.canvas.create_oval(x - 2, y - 2, x + 2, y + 2, fill=color, outline=PALETTE["text"])

    def handle(self, x: float, y: float, color: str, size: int = 9) -> None:
        half = size // 2
        self.canvas.create_rectangle(x - half, y - half, x + half, y + half,
                                     fill=color, outline=PALETTE["text"], width=2)

    def move_handle(self, x: float, y: float, color: str, size: int = 15) -> None:
        """A square grip with a four-way arrow."""
        self.handle(x, y, color, size)
        arm = size // 2 - 4
        dark = PALETTE["shadow"]
        self.canvas.create_line(x - arm, y, x + arm, y, fill=dark, width=2, arrow="both",
                                arrowshape=(3, 3, 2))
        self.canvas.create_line(x, y - arm, x, y + arm, fill=dark, width=2, arrow="both",
                                arrowshape=(3, 3, 2))

    def clear(self) -> None:
        """Wipe the drawing, keeping the backdrop."""
        self.canvas.delete("all")
        if self._photo is not None:
            self.canvas.create_image(0, 0, image=self._photo, anchor="nw")

    def destroy(self) -> None:
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def run(self) -> None:
        self.root.mainloop()


class ControlPanel:
    """Opaque companion window with instructions, readouts and buttons."""

    BG = "#14161a"

    def __init__(self, parent: tk.Misc, title: str, geometry: str = "440x560+40+40") -> None:
        self.window = tk.Toplevel(parent)
        self.window.title(title)
        self.window.geometry(geometry)
        self.window.attributes("-topmost", True)
        self.window.configure(bg=self.BG)

        tk.Label(self.window, text=title, bg=self.BG, fg="#ffffff",
                 font=("Segoe UI", 13, "bold")).pack(pady=(12, 6))

        self.body = tk.Frame(self.window, bg=self.BG)
        self.body.pack(fill="both", expand=True, padx=14)

        self.status = tk.Label(self.window, text="", bg=self.BG, fg="#8ee6a0",
                               font=("Consolas", 9), justify="left", anchor="w")
        self.status.pack(fill="x", padx=14, pady=(0, 4))

        self.buttons = tk.Frame(self.window, bg=self.BG)
        self.buttons.pack(fill="x", padx=14, pady=(0, 12))

    def text_block(self, lines: list[str], color: str = "#c9d1d9", font_size: int = 9) -> tk.Label:
        label = tk.Label(self.body, text="\n".join(lines), bg=self.BG, fg=color,
                         font=("Segoe UI", font_size), justify="left", anchor="w")
        label.pack(fill="x", pady=(2, 6))
        return label

    def button(self, text: str, command, color: str = "#238636") -> tk.Button:
        btn = tk.Button(self.buttons, text=text, command=command, bg=color, fg="white",
                        activebackground=color, relief="flat",
                        font=("Segoe UI", 10, "bold"), padx=10, pady=6, cursor="hand2")
        btn.pack(side="left", padx=(0, 8))
        return btn

    def set_status(self, text: str, color: str = "#8ee6a0") -> None:
        self.status.configure(text=text, fg=color)

    def lift(self) -> None:
        try:
            self.window.lift()
            self.window.attributes("-topmost", True)
        except tk.TclError:
            pass

    def destroy(self) -> None:
        try:
            self.window.destroy()
        except tk.TclError:
            pass
