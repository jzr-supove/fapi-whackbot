"""Annotated screenshot of the current configuration and the detector's verdict."""

from __future__ import annotations

import logging
import time
from pathlib import Path

import cv2
import numpy as np

from .capture import Region, ScreenCapture, focus_game
from .config import Config, load
from .detect import BAD, GOOD, GridDetector, hsv_mask
from .paths import CAPTURES_DIR, ensure_dirs
from .winapi import enable_dpi_awareness, virtual_screen

log = logging.getLogger(__name__)

# BGR
COLORS = {
    "area": (255, 229, 0),
    "cell": (136, 255, 0),
    "origin": (0, 212, 255),
    "start": (59, 235, 255),
    "ready": (247, 195, 79),
    "hit": (80, 255, 80),
    "skip": (70, 70, 255),
    "text": (255, 255, 255),
}


def _label(img: np.ndarray, text: str, x: int, y: int, color) -> None:
    cv2.putText(img, text, (x + 1, y + 1), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 3, cv2.LINE_AA)
    cv2.putText(img, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1, cv2.LINE_AA)


def _tint(patch: np.ndarray, mask: np.ndarray, channel: int) -> None:
    tint = np.zeros_like(patch)
    tint[:, :, channel] = 255
    patch[:] = np.where(mask[:, :, None] > 0, cv2.addWeighted(patch, 0.45, tint, 0.55, 0), patch)


def annotate(cfg: Config, screen: np.ndarray, origin: tuple[int, int], scan=None) -> np.ndarray:
    """Draw the config and the detector's verdict onto a desktop screenshot.

    Pixels matching the good range are tinted green, the bad range red.
    """
    img = screen.copy()
    ox, oy = origin

    def pt(x, y):
        return (int(x - ox), int(y - oy))

    area = cfg.play_area
    x0, y0 = pt(area.x, area.y)
    patch = img[y0: y0 + area.h, x0: x0 + area.w]
    if patch.size:
        hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
        _tint(patch, hsv_mask(hsv, *cfg.detection.color_good), 1)
        if cfg.detection.color_bad:
            _tint(patch, hsv_mask(hsv, *cfg.detection.color_bad), 2)

    cv2.rectangle(img, pt(area.x, area.y), pt(area.right, area.bottom), COLORS["area"], 2)
    _label(img, f"CAPTURE AREA {area.w}x{area.h}", *pt(area.x, area.y - 8), COLORS["area"])

    verdicts = {(c.row, c.col): c for c in scan.cells} if scan else {}
    for _, row, col, region in cfg.grid.cells():
        cell = verdicts.get((row, col))
        if cell is not None and cell.label in (GOOD, BAD):
            color, width = (COLORS["hit"] if cell.label == GOOD else COLORS["skip"]), 2
        elif (row, col) == (0, 0):
            color, width = COLORS["origin"], 2
        else:
            color, width = COLORS["cell"], 1
        cv2.rectangle(img, pt(region.x, region.y), pt(region.right, region.bottom), color, width)
        cv2.drawMarker(img, pt(*cfg.grid.cell_center(row, col)), color, cv2.MARKER_CROSS, 10, 1)
        caption = f"{row},{col}" + (f" {cell.good_area}px" if cell is not None else "")
        _label(img, caption, *pt(region.x + 3, region.y + 14), color)

    sx, sy = cfg.start_button.as_tuple()
    cv2.drawMarker(img, pt(sx, sy), COLORS["start"], cv2.MARKER_TILTED_CROSS, 26, 3)
    _label(img, "START", *pt(sx + 16, sy - 8), COLORS["start"])

    footprint = area.w * area.h
    ready = cfg.region("ready")
    if ready is not None:
        cv2.rectangle(img, pt(ready.x, ready.y), pt(ready.right, ready.bottom), COLORS["ready"], 2)
        _label(img, f"BANNER {ready.w}x{ready.h}", *pt(ready.x, ready.y - 8), COLORS["ready"])
        footprint += ready.w * ready.h

    total = img.shape[0] * img.shape[1]
    grid = cfg.grid
    summary = [
        f"grid {grid.rows}x{grid.cols}  pitch {grid.pitch.x}x{grid.pitch.y}"
        f"  search box {grid.cell.x}x{grid.cell.y}"
        f"  ({grid.cell.x / max(1, grid.pitch.x):.0%} x {grid.cell.y / max(1, grid.pitch.y):.0%}"
        " of pitch)",
        f"strategy {cfg.detection.strategy}",
        f"pixels examined per frame: {footprint:,} of {total:,} ({footprint / total * 100:.1f}%)",
        "GREEN TINT = good-potato colour   RED TINT = bad-potato colour",
    ]
    if scan:
        bad = sum(1 for c in scan.cells if c.label == BAD)
        summary.append(f"cells reading good: {len(scan.hits)}    cells reading bad: {bad}")
    for i, line in enumerate(summary):
        _label(img, line, 24, 34 + i * 24, COLORS["text"])
    return img


def run(cfg: Config | None = None, delay: float = 3.0, out: Path | None = None) -> Path:
    enable_dpi_awareness()
    ensure_dirs()
    cfg = cfg if cfg is not None else load()

    raised = focus_game(cfg.window_title)
    if delay > 0 and not raised:
        print(f"Screenshot in {delay:.0f}s - bring the game to the front.")
        for remaining in range(int(delay), 0, -1):
            print(f"  {remaining}...", end="\r", flush=True)
            time.sleep(1)
        print(" " * 20, end="\r")

    vx, vy, vw, vh = virtual_screen()
    with ScreenCapture() as capture:
        screen = capture.grab(Region(vx, vy, vw or 1920, vh or 1080))
        offscreen = [f"{r},{c}" for _, r, c, region in cfg.grid.cells()
                     if capture.is_offscreen(region)]
        scan = GridDetector(cfg).scan(capture.grab(cfg.play_area))

    img = annotate(cfg, screen, (vx, vy), scan)
    out = Path(out) if out else CAPTURES_DIR / "verify.png"
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise RuntimeError("could not encode the verification image")
    buf.tofile(str(out))

    area = cfg.play_area
    print(f"Wrote {out}")
    print(f"  capture area  {area.w}x{area.h} at ({area.x}, {area.y})")
    if offscreen:
        print(f"  WARNING: cells {', '.join(offscreen)} fall outside the desktop - re-run setup")

    print("\n  good-colour blob size per cell (* = would be clicked):")
    for row in range(cfg.grid.rows):
        cells = [c for c in scan.cells if c.row == row]
        print("    " + "  ".join(
            f"{c.col}:{c.good_area:>5}{'*' if c.hit else ' '}" for c in cells))
    print(f"  a blob needs {cfg.detection.min_pixels} px to count")
    if scan.hits:
        print("  If the board was empty, those are false hits - check the green tint in "
              "captures/verify.png.")
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    run()
