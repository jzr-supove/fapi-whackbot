"""A window with a button per command, for people who'd rather not use a terminal.

Each command runs as ``run.py <command>`` in a child process, so the setup and
tuner windows work exactly as they do from the command line; its output is
shown in the log, and status lines it redraws in place go to the line above.
"""

from __future__ import annotations

import codecs
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path

from .. import APP_NAME, __version__
from ..paths import CAPTURES_DIR, CONFIG_FILE, ROOT

BG = "#14161a"
PANEL = "#1c1f24"
TEXT = "#c9d1d9"
MUTED = "#8b949e"
GREEN = "#238636"
BLUE = "#1f6feb"
RED = "#da3633"
GREY = "#30363d"

STOP_GRACE_MS = 3000

# (label, run.py arguments, needs a saved setup, colour)
STEPS = [
    ("1. Set up", ["setup"], False, BLUE),
    ("2. Tune", ["tune"], True, BLUE),
    ("3. Test run", ["play", "--dry-run"], True, BLUE),
    ("4. Play", ["play"], True, GREEN),
]
TOOLS = [
    ("Doctor", ["doctor"], False),
    ("Verify", ["verify"], True),
    ("Click test", ["clicktest"], True),
    ("Re-record playfield", ["reference"], True),
    ("Capture templates", ["grab"], False),
]


def child_python() -> str:
    """A console interpreter for the children, even when this runs under pythonw."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").exists():
        return str(exe.with_name("python.exe"))
    return str(exe)


class Launcher:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.command: list[str] = []
        self.output: queue.Queue[str | None] = queue.Queue()
        self.pending = ""
        self.buttons: list[tuple[tk.Button, bool]] = []

        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.geometry("760x560")
        self.root.minsize(620, 420)
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._build()
        self.refresh()

    # -- layout ------------------------------------------------------------- #

    def _button(self, parent, text, command, color, big=True) -> tk.Button:
        btn = tk.Button(parent, text=text, command=command, bg=color, fg="white",
                        activebackground=color, activeforeground="white",
                        disabledforeground="#6e7681", relief="flat", cursor="hand2",
                        font=("Segoe UI", 11 if big else 9, "bold" if big else "normal"),
                        padx=14 if big else 10, pady=8 if big else 4)
        btn.pack(side="left", padx=(0, 8))
        return btn

    def _build(self) -> None:
        head = tk.Frame(self.root, bg=BG)
        head.pack(fill="x", padx=16, pady=(14, 4))
        tk.Label(head, text=f"{APP_NAME} {__version__}", bg=BG, fg="#ffffff",
                 font=("Segoe UI", 15, "bold")).pack(side="left")
        self.hint = tk.Label(self.root, bg=BG, fg=MUTED, font=("Segoe UI", 10),
                             justify="left", anchor="w")
        self.hint.pack(fill="x", padx=16, pady=(0, 10))

        steps = tk.Frame(self.root, bg=BG)
        steps.pack(fill="x", padx=16)
        for label, args, needs_setup, color in STEPS:
            btn = self._button(steps, label, lambda a=args: self.run(a), color)
            self.buttons.append((btn, needs_setup))
        self.stop_button = self._button(steps, "Stop", self.stop, RED)

        tools = tk.Frame(self.root, bg=BG)
        tools.pack(fill="x", padx=16, pady=(10, 0))
        for label, args, needs_setup in TOOLS:
            btn = self._button(tools, label, lambda a=args: self.run(a), GREY, big=False)
            self.buttons.append((btn, needs_setup))

        self.live = tk.Label(self.root, text="", bg=BG, fg="#8ee6a0",
                             font=("Consolas", 10), anchor="w")
        self.live.pack(fill="x", padx=16, pady=(12, 2))

        frame = tk.Frame(self.root, bg=PANEL)
        frame.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        scroll = tk.Scrollbar(frame)
        scroll.pack(side="right", fill="y")
        self.log = tk.Text(frame, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat",
                           font=("Consolas", 9), wrap="word", padx=8, pady=6,
                           yscrollcommand=scroll.set, state="disabled")
        self.log.pack(side="left", fill="both", expand=True)
        self.log.tag_configure("cmd", foreground="#58a6ff")
        scroll.configure(command=self.log.yview)

    def refresh(self) -> None:
        running = self.proc is not None
        configured = CONFIG_FILE.exists()
        for btn, needs_setup in self.buttons:
            usable = not running and (configured or not needs_setup)
            btn.configure(state="normal" if usable else "disabled")
        self.stop_button.configure(state="normal" if running else "disabled")
        if running:
            hint = "Running - Stop ends it. While playing, ESC stops the bot and F8 pauses."
        elif not configured:
            hint = ("Open the Whack-A-Potato screen in the game, then press 1. Set up.\n"
                    "The game should be windowed and fully visible.")
        else:
            hint = ("Check the setup with 2. Tune and 3. Test run, then press 4. Play.\n"
                    "Re-run 1. Set up after resizing the game window; moving it is fine.")
        self.hint.configure(text=hint)

    def write(self, text: str, tag: str | None = None) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n", tag or ())
        self.log.see("end")
        self.log.configure(state="disabled")

    # -- running commands --------------------------------------------------- #

    def run(self, args: list[str]) -> None:
        if self.proc is not None:
            return
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8",
                   FAPIWHACK_STOP_ON_EOF="1")
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        self.write(f"> {' '.join(args)}", "cmd")
        try:
            self.proc = subprocess.Popen(
                [child_python(), str(ROOT / "run.py"), *args], cwd=ROOT, env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=flags)
        except OSError as exc:
            self.write(f"Could not start: {exc}")
            return
        self.command = args
        self.pending = ""
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
        self.refresh()
        self.root.after(50, self.poll)

    def _read(self, proc: subprocess.Popen) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        fd = proc.stdout.fileno()
        while True:
            chunk = os.read(fd, 4096)
            if not chunk:
                break
            self.output.put(decoder.decode(chunk))
        self.output.put(decoder.decode(b"", final=True))
        self.output.put(None)

    def poll(self) -> None:
        finished = False
        while True:
            try:
                text = self.output.get_nowait()
            except queue.Empty:
                break
            if text is None:
                finished = True
                break
            self.pending += text
            self._flush()
        if finished:
            self._flush(final=True)
            self._finished()
        else:
            self.root.after(50, self.poll)

    def _flush(self, final: bool = False) -> None:
        """Lines go to the log; text ending in a bare \\r is a status line."""
        buf = self.pending
        while True:
            cut = min((i for i in (buf.find("\n"), buf.find("\r")) if i >= 0), default=-1)
            if cut < 0:
                break
            if buf[cut] == "\r" and cut + 1 == len(buf) and not final:
                break  # might be the first half of \r\n
            line, sep = buf[:cut], buf[cut]
            if sep == "\r" and buf[cut + 1: cut + 2] == "\n":
                sep, cut = "\n", cut + 1
            buf = buf[cut + 1:]
            if sep == "\n":
                if line.strip():
                    self.write(line.rstrip())
            else:
                self.live.configure(text=line.strip())
        if final and buf.strip():
            self.write(buf.rstrip())
            buf = ""
        self.pending = buf

    def _finished(self) -> None:
        code = self.proc.wait()
        self.proc = None
        self.live.configure(text="")
        if code not in (0, None):
            self.write(f"(ended with code {code})", "cmd")
        if self.command == ["verify"] and code == 0:
            picture = CAPTURES_DIR / "verify.png"
            if picture.exists() and hasattr(os, "startfile"):
                os.startfile(picture)
        self.refresh()

    def stop(self) -> None:
        """Ask the command to finish (the bot releases the mouse), then insist."""
        proc = self.proc
        if proc is None:
            return
        self.live.configure(text="stopping ...")
        try:
            proc.stdin.close()
        except OSError:
            pass
        self.root.after(STOP_GRACE_MS, lambda: proc.poll() is None and proc.terminate())

    def on_close(self) -> None:
        if self.proc is not None:
            self.stop()
            try:
                self.proc.wait(timeout=STOP_GRACE_MS / 1000)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
        self.root.destroy()

    def mainloop(self) -> None:
        self.root.mainloop()


def main() -> None:
    Launcher().mainloop()
