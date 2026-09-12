"""Clicking and hotkey polling.

Uses ctypes on Windows and falls back to pyautogui/pynput elsewhere.
"""

from __future__ import annotations

import logging
import time

from . import winapi

log = logging.getLogger(__name__)

_pyautogui = None
_pynput_state: dict[str, bool] = {}
_pynput_listener = None


def _get_pyautogui():
    global _pyautogui
    if _pyautogui is None:
        import pyautogui

        pyautogui.PAUSE = 0  # the bot does its own pacing
        pyautogui.FAILSAFE = False
        _pyautogui = pyautogui
    return _pyautogui


class Mouse:
    """Clicks screen coordinates.

    With ``restore`` the cursor goes back where the user left it when
    :meth:`release` is called - at the end of a round, never between clicks,
    since warping away immediately can make the game miss the click.
    """

    def __init__(self, restore: bool = True, move_delay_ms: int = 8,
                 hold_ms: int = 30) -> None:
        self.restore = restore
        self.move_delay_ms = move_delay_ms
        self.hold_ms = hold_ms
        self.rejected = 0
        self._parked: tuple[int, int] | None = None

    def click(self, x: int, y: int) -> bool:
        if winapi.IS_WINDOWS:
            if self.restore and self._parked is None:
                self._parked = winapi.get_cursor_pos()
            ok = winapi.click_at(int(x), int(y), self.move_delay_ms, self.hold_ms)
            if not ok:
                self.rejected += 1
            return ok

        pg = _get_pyautogui()
        if self.restore and self._parked is None:
            self._parked = pg.position()
        pg.click(int(x), int(y))
        return True

    def release(self) -> None:
        """Return the cursor to where it was before the first click."""
        if self._parked is None:
            return
        x, y = self._parked
        self._parked = None
        if not self.restore:
            return
        try:
            if winapi.IS_WINDOWS:
                winapi.set_cursor_pos(x, y)
            else:
                _get_pyautogui().moveTo(x, y)
        except Exception:
            pass


class Hotkeys:
    """Edge-triggered global hotkeys (GetAsyncKeyState on Windows, pynput elsewhere)."""

    def __init__(self, keys: tuple[str, ...] = ("esc", "f8")) -> None:
        self._prev = {k: False for k in keys}
        if not winapi.IS_WINDOWS:
            self._start_pynput()

    def _start_pynput(self) -> None:
        global _pynput_listener
        if _pynput_listener is not None:
            return
        try:
            from pynput import keyboard
        except ImportError:
            log.warning("pynput is not installed - hotkeys are disabled on this platform")
            return

        lookup = {keyboard.Key.esc: "esc", keyboard.Key.f8: "f8"}

        def on_press(key):
            if key in lookup:
                _pynput_state[lookup[key]] = True

        def on_release(key):
            if key in lookup:
                _pynput_state[lookup[key]] = False

        _pynput_listener = keyboard.Listener(on_press=on_press, on_release=on_release)
        _pynput_listener.daemon = True
        _pynput_listener.start()

    def _down(self, name: str) -> bool:
        if winapi.IS_WINDOWS:
            vk = winapi.VK_NAMES.get(name)
            return winapi.key_down(vk) if vk else False
        return _pynput_state.get(name, False)

    def pressed(self, name: str) -> bool:
        """True once per physical press."""
        now = self._down(name)
        was = self._prev.get(name, False)
        self._prev[name] = now
        return now and not was


def interruptible_sleep(seconds: float, should_stop, tick: float = 0.05) -> bool:
    """Sleep in small slices; False if ``should_stop()`` fired first."""
    deadline = time.monotonic() + seconds
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return True
        if should_stop():
            return False
        time.sleep(min(tick, remaining))
