"""Keeping the setup lined up with the game window as it moves or resizes."""

from __future__ import annotations

import logging
from typing import Callable

import numpy as np

from .capture import Region
from .config import Config
from .detect import find_grid

log = logging.getLogger(__name__)

# The game scales the board evenly; a bigger gap between the horizontal and
# vertical scale means the bowls found aren't this setup's grid.
MAX_STRETCH = 0.10


def follow_game_window(cfg: Config, area: Region | None,
                       grab: Callable[[Region], np.ndarray]) -> str | None:
    """Line the setup up with the game window's client area.

    A move shifts every coordinate. After a resize the game draws the board at
    a new scale, so the grid is found again by its bowls and the whole setup
    rescaled around it. Returns why it can't line up yet, or None. Nothing
    happens without a window, or with a setup that never recorded one.
    """
    if area is None or cfg.window is None:
        return None
    old = cfg.window
    if (area.w, area.h) == (old.w, old.h):
        cfg.follow_window(area)
        return None

    resized = f"the game window is {area.w}x{area.h} but was set up at {old.w}x{old.h}"
    found = find_grid(grab(area), cfg.grid.rows, cfg.grid.cols)
    if found is None:
        return resized + " - waiting to see the empty Whack-A-Potato board to line up again"
    (ox, oy), (px, py) = found
    sx, sy = px / max(1, cfg.grid.pitch.x), py / max(1, cfg.grid.pitch.y)
    if abs(sx / sy - 1) > MAX_STRETCH:
        return resized + " - the board there doesn't match the setup, re-run setup"
    cfg.fit_grid(area, (area.x + ox, area.y + oy), (px, py))
    log.info("Game window resized to %dx%d - lined the setup up again (scale %.2f)",
             area.w, area.h, (sx + sy) / 2)
    return None
