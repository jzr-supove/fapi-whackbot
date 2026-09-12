"""User-captured template images and OpenCV matching.

A pack is a directory under ``templates/`` (``run.py grab`` writes to
``templates/user/``). Files are named by role:

* ``good_*.png`` - something to whack
* ``bad_*.png``  - something to leave alone
* ``ui_*.png``   - an interface landmark, keyed by the part after ``ui_``
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .paths import TEMPLATE_ROOT

log = logging.getLogger(__name__)

GOOD = "good"
BAD = "bad"
UI = "ui"


@dataclass
class Template:
    name: str
    kind: str
    image: np.ndarray        # BGR uint8
    mask: np.ndarray | None  # 0/255, or None when fully opaque
    path: Path | None = None


def load_image(path: Path) -> tuple[np.ndarray, np.ndarray | None]:
    """Read a PNG as (BGR, mask). The mask is None when there is no transparency."""
    raw = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if raw is None:
        raise ValueError(f"could not decode {path}")
    if raw.ndim == 2:
        return cv2.cvtColor(raw, cv2.COLOR_GRAY2BGR), None
    if raw.shape[2] == 4:
        bgr = raw[:, :, :3].copy()
        alpha = raw[:, :, 3]
        if alpha.min() == 255:
            return bgr, None
        mask = (alpha > 127).astype(np.uint8) * 255
        bgr[mask == 0] = np.array(cv2.mean(bgr, mask=mask)[:3], dtype=np.uint8)
        return bgr, mask
    return raw[:, :, :3].copy(), None


class TemplatePack:
    def __init__(self, name: str = "user") -> None:
        self.name = name
        self.good: list[Template] = []
        self.bad: list[Template] = []
        self.ui: dict[str, Template] = {}

    @classmethod
    def load(cls, spec: str = "user", root: Path | None = None) -> "TemplatePack":
        """Load one or more comma-separated pack directories; missing ones are skipped."""
        root = Path(root or TEMPLATE_ROOT)
        pack = cls(spec)
        for part in (s.strip() for s in spec.split(",")):
            directory = root / part
            if part and directory.is_dir():
                pack._load_dir(directory)
        if pack.good or pack.bad or pack.ui:
            log.info("Templates [%s]: %d good, %d bad, ui=%s",
                     spec, len(pack.good), len(pack.bad), sorted(pack.ui))
        return pack

    def _load_dir(self, directory: Path) -> None:
        for path in sorted(directory.glob("*.png")):
            stem = path.stem
            try:
                image, mask = load_image(path)
            except Exception as exc:
                log.warning("Skipping template %s: %s", path.name, exc)
                continue
            if stem.startswith("good_"):
                self.good.append(Template(stem[5:], GOOD, image, mask, path))
            elif stem.startswith("bad_"):
                self.bad.append(Template(stem[4:], BAD, image, mask, path))
            elif stem.startswith("ui_"):
                key = stem[3:]
                self.ui.setdefault(key, Template(key, UI, image, mask, path))


@dataclass
class Match:
    score: float
    name: str
    x: int  # top-left, relative to the searched image
    y: int
    w: int
    h: int

    @property
    def center(self) -> tuple[int, int]:
        return (self.x + self.w // 2, self.y + self.h // 2)


NO_MATCH = Match(0.0, "", 0, 0, 0, 0)


def match_template(haystack: np.ndarray, template: Template) -> Match:
    """Best placement of ``template`` inside ``haystack`` (TM_CCOEFF_NORMED)."""
    th, tw = template.image.shape[:2]
    hh, hw = haystack.shape[:2]
    if th > hh or tw > hw or th == 0 or tw == 0:
        return NO_MATCH

    if template.mask is not None:
        result = cv2.matchTemplate(
            haystack, template.image, cv2.TM_CCOEFF_NORMED, mask=template.mask
        )
        # Masked matching can emit inf/NaN over flat patches.
        np.nan_to_num(result, copy=False, nan=0.0, posinf=0.0, neginf=0.0)
    else:
        result = cv2.matchTemplate(haystack, template.image, cv2.TM_CCOEFF_NORMED)

    _, max_val, _, max_loc = cv2.minMaxLoc(result)
    return Match(float(max_val), template.name, int(max_loc[0]), int(max_loc[1]), tw, th)


def match_best(haystack: np.ndarray, templates: list[Template]) -> Match:
    """Highest-scoring match across several templates."""
    best = NO_MATCH
    for template in templates:
        m = match_template(haystack, template)
        if m.score > best.score:
            best = m
    return best
