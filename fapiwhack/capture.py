"""Region-scoped screen capture.

Every grab is bounded by a configured rectangle; the playfield arrives as one
small frame that all cell searches slice out of.
"""

from __future__ import annotations

import importlib.util
import logging
import threading

import numpy as np

from . import winapi

log = logging.getLogger(__name__)


class Region:
    """An axis-aligned screen rectangle, in physical pixels."""

    __slots__ = ("x", "y", "w", "h")

    def __init__(self, x: int, y: int, w: int, h: int) -> None:
        self.x = int(x)
        self.y = int(y)
        self.w = max(1, int(w))
        self.h = max(1, int(h))

    @classmethod
    def from_dict(cls, d: dict) -> "Region":
        return cls(d["x"], d["y"], d["w"], d["h"])

    def to_dict(self) -> dict:
        return {"x": self.x, "y": self.y, "w": self.w, "h": self.h}

    @classmethod
    def from_points(cls, x1: float, y1: float, x2: float, y2: float) -> "Region":
        left, right = sorted((int(x1), int(x2)))
        top, bottom = sorted((int(y1), int(y2)))
        return cls(left, top, right - left, bottom - top)

    @classmethod
    def centered(cls, cx: float, cy: float, w: float, h: float) -> "Region":
        return cls(round(cx - w / 2), round(cy - h / 2), round(w), round(h))

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    @property
    def center(self) -> tuple[int, int]:
        return (self.x + self.w // 2, self.y + self.h // 2)

    def contains(self, x: float, y: float) -> bool:
        return self.x <= x < self.right and self.y <= y < self.bottom

    def expanded(self, pad: int) -> "Region":
        return Region(self.x - pad, self.y - pad, self.w + 2 * pad, self.h + 2 * pad)

    def union(self, other: "Region") -> "Region":
        return Region.from_points(
            min(self.x, other.x),
            min(self.y, other.y),
            max(self.right, other.right),
            max(self.bottom, other.bottom),
        )

    def clipped_to_desktop(self) -> "Region":
        vx, vy, vw, vh = winapi.virtual_screen()
        if vw <= 0 or vh <= 0:
            return self
        left = max(vx, self.x)
        top = max(vy, self.y)
        right = min(vx + vw, self.right)
        bottom = min(vy + vh, self.bottom)
        if right <= left or bottom <= top:
            return Region(max(vx, min(self.x, vx + vw - 1)), max(vy, min(self.y, vy + vh - 1)), 1, 1)
        return Region(left, top, right - left, bottom - top)

    def __repr__(self) -> str:
        return f"Region(x={self.x}, y={self.y}, w={self.w}, h={self.h})"


def game_window_area(title_contains: str) -> Region | None:
    """The game window's client area on screen, or None if it isn't found."""
    rect = winapi.client_rect(winapi.find_window(title_contains))
    return Region(*rect) if rect else None


def focus_game(title_contains: str) -> bool:
    """Raise the game window before a screenshot, if it can be found."""
    if not title_contains:
        return False
    hwnd = winapi.find_window(title_contains)
    if not hwnd:
        log.info("No window matching %r - make sure the game is on screen", title_contains)
        return False
    if winapi.focus_window(hwnd):
        log.info("Brought %r to the front", title_contains)
        return True
    log.warning("Found %r but could not raise it - click it yourself", title_contains)
    return False


class ScreenCapture:
    """Grabs screen rectangles as BGR numpy arrays (mss, or PIL as a fallback)."""

    def __init__(self) -> None:
        self._local = threading.local()  # mss objects are not thread safe
        if importlib.util.find_spec("mss") is not None:
            self.backend = "mss"
        else:
            self.backend = "pil"
            log.info("mss not installed - falling back to PIL.ImageGrab (slower)")

    def _sct(self):
        sct = getattr(self._local, "sct", None)
        if sct is None:
            import mss

            sct = getattr(mss, "MSS", mss.mss)()  # mss >= 10 renamed the class
            self._local.sct = sct
        return sct

    def grab(self, region: Region) -> np.ndarray:
        """Return the rectangle as an (h, w, 3) uint8 BGR array.

        Always exactly region-sized: parts off the desktop are padded black
        rather than cropped, so offsets computed from screen coordinates stay valid.
        """
        visible = region.clipped_to_desktop()
        raw = self._grab_exact(visible)
        if (visible.x, visible.y, visible.w, visible.h) == (region.x, region.y, region.w, region.h):
            return raw

        frame = np.zeros((region.h, region.w, 3), dtype=np.uint8)
        dx = visible.x - region.x
        dy = visible.y - region.y
        frame[dy: dy + raw.shape[0], dx: dx + raw.shape[1]] = raw
        return frame

    def _grab_exact(self, region: Region) -> np.ndarray:
        if self.backend == "mss":
            raw = self._sct().grab(
                {"left": region.x, "top": region.y, "width": region.w, "height": region.h}
            )
            return np.asarray(raw, dtype=np.uint8)[:, :, :3]  # drop alpha

        from PIL import ImageGrab

        img = ImageGrab.grab(
            bbox=(region.x, region.y, region.right, region.bottom), all_screens=True
        ).convert("RGB")
        return np.asarray(img, dtype=np.uint8)[:, :, ::-1]

    def is_offscreen(self, region: Region) -> bool:
        """True when part of the region falls outside every monitor."""
        visible = region.clipped_to_desktop()
        return (visible.x, visible.y, visible.w, visible.h) != (
            region.x, region.y, region.w, region.h
        )

    def close(self) -> None:
        sct = getattr(self._local, "sct", None)
        if sct is not None:
            try:
                sct.close()
            except Exception:
                pass
            self._local.sct = None

    def __enter__(self) -> "ScreenCapture":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
