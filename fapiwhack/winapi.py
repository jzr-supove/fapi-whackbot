"""Thin ctypes wrapper over the Win32 calls the bot needs.

Clicking and hotkeys go through ctypes on Windows, so pyautogui/pynput are only
needed elsewhere (see :mod:`fapiwhack.input`).
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes

IS_WINDOWS = sys.platform == "win32"

_user32 = ctypes.WinDLL("user32", use_last_error=True) if IS_WINDOWS else None


# --------------------------------------------------------------------------- #
# Display
# --------------------------------------------------------------------------- #

def enable_dpi_awareness() -> None:
    """Make the process per-monitor DPI aware.

    Must run before Tk opens a window or any screen grab, otherwise tkinter
    reports logical pixels while captures return physical ones.
    """
    if not IS_WINDOWS:
        return
    for call in (
        lambda: ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)),
        lambda: ctypes.windll.shcore.SetProcessDpiAwareness(2),
        lambda: ctypes.windll.user32.SetProcessDPIAware(),
    ):
        try:
            call()
            return
        except Exception:
            continue


def virtual_screen() -> tuple[int, int, int, int]:
    """Bounding box (left, top, width, height) covering every monitor."""
    if not IS_WINDOWS:
        return (0, 0, 0, 0)
    return tuple(_user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))


# --------------------------------------------------------------------------- #
# Mouse
# --------------------------------------------------------------------------- #

INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT)]

    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


def _absolute(x: int, y: int) -> tuple[int, int]:
    """Screen pixels to SendInput's 0..65535 virtual-desktop space."""
    vx, vy, vw, vh = virtual_screen()
    return (
        int(round((x - vx) * 65535 / max(1, vw))),
        int(round((y - vy) * 65535 / max(1, vh))),
    )


def get_cursor_pos() -> tuple[int, int]:
    pt = wintypes.POINT()
    _user32.GetCursorPos(ctypes.byref(pt))
    return (pt.x, pt.y)


def set_cursor_pos(x: int, y: int) -> None:
    _user32.SetCursorPos(int(x), int(y))


def _send(ax: int, ay: int, flags: int) -> int:
    event = _INPUT()
    event.type = INPUT_MOUSE
    event.mi = _MOUSEINPUT(ax, ay, 0, flags, 0, 0)
    return _user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(_INPUT))


def click_at(x: int, y: int, move_delay_ms: int = 8, hold_ms: int = 30) -> bool:
    """Move to a point and click it. Returns False if Windows refused the input.

    Move, press and release are sent separately with short gaps: games that
    sample the pointer once per frame miss a click batched into one call.
    """
    ax, ay = _absolute(x, y)
    flags = MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK

    accepted = _send(ax, ay, MOUSEEVENTF_MOVE | flags)
    if move_delay_ms > 0:
        time.sleep(move_delay_ms / 1000)
    accepted += _send(ax, ay, MOUSEEVENTF_LEFTDOWN | flags)
    if hold_ms > 0:
        time.sleep(hold_ms / 1000)
    accepted += _send(ax, ay, MOUSEEVENTF_LEFTUP | flags)
    return accepted == 3


# --------------------------------------------------------------------------- #
# Windows
# --------------------------------------------------------------------------- #

GA_ROOT = 2

if IS_WINDOWS:
    _user32.WindowFromPoint.argtypes = [wintypes.POINT]
    _user32.WindowFromPoint.restype = wintypes.HWND
    _user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    _user32.GetAncestor.restype = wintypes.HWND


def _window_text(hwnd) -> str:
    length = _user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    _user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def foreground_window_title() -> str:
    hwnd = _user32.GetForegroundWindow()
    return _window_text(hwnd) if hwnd else ""


def find_window(title_contains: str) -> int:
    """Handle of the first visible top-level window whose title contains the text."""
    if not IS_WINDOWS or not title_contains:
        return 0
    needle = title_contains.lower()
    found = []

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd, _lparam):
        if _user32.IsWindowVisible(hwnd) and needle in _window_text(hwnd).lower():
            found.append(hwnd)
            return False
        return True

    _user32.EnumWindows(WNDENUMPROC(visit), 0)
    return found[0] if found else 0


def focus_window(hwnd: int) -> bool:
    """Bring a window to the front and wait until it is actually there."""
    if not IS_WINDOWS or not hwnd:
        return False
    if _user32.IsIconic(hwnd):
        _user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    _user32.SetForegroundWindow(hwnd)
    for _ in range(20):
        if _user32.GetForegroundWindow() == hwnd:
            return True
        time.sleep(0.05)
    return False


def client_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """Screen position and size (x, y, w, h) of a window's client area.

    None for a minimised or zero-sized window, whose rectangle means nothing.
    """
    if not IS_WINDOWS or not hwnd or _user32.IsIconic(hwnd):
        return None
    rect = wintypes.RECT()
    if not _user32.GetClientRect(hwnd, ctypes.byref(rect)):
        return None
    corner = wintypes.POINT(0, 0)
    if not _user32.ClientToScreen(hwnd, ctypes.byref(corner)):
        return None
    w, h = rect.right - rect.left, rect.bottom - rect.top
    if w <= 0 or h <= 0:
        return None
    return (corner.x, corner.y, w, h)


def window_at(x: int, y: int) -> int:
    """Top-level window occupying a screen point, respecting Z-order."""
    if not IS_WINDOWS:
        return 0
    hwnd = _user32.WindowFromPoint(wintypes.POINT(int(x), int(y)))
    if not hwnd:
        return 0
    return _user32.GetAncestor(hwnd, GA_ROOT) or hwnd


def is_process_elevated() -> bool:
    """Whether this process runs elevated.

    Windows silently drops input sent to an elevated window from a normal
    process (the cursor still moves, clicks never arrive).
    """
    try:
        handle = wintypes.HANDLE()
        if not ctypes.windll.advapi32.OpenProcessToken(
            ctypes.windll.kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(handle)
        ):
            return False
        elevation = wintypes.DWORD()
        size = wintypes.DWORD()
        ok = ctypes.windll.advapi32.GetTokenInformation(
            handle, 20, ctypes.byref(elevation), ctypes.sizeof(elevation), ctypes.byref(size)
        )
        ctypes.windll.kernel32.CloseHandle(handle)
        return bool(ok and elevation.value)
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# Keyboard
# --------------------------------------------------------------------------- #

VK_NAMES = {"esc": 0x1B, "f8": 0x77}


def key_down(vk: int) -> bool:
    """True while the key is physically held, whichever window has focus."""
    return bool(_user32.GetAsyncKeyState(vk) & 0x8000)
