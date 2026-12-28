"""Detection: what is in each toilet, and what state the game is in."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from . import winapi
from .capture import Region, ScreenCapture
from .config import Config
from .paths import PLAYFIELD_REFERENCE
from .templates import TemplatePack, match_best, match_template

log = logging.getLogger(__name__)

EMPTY = "empty"
GOOD = "good"
BAD = "bad"

# An empty bowl is near-black (V < 70) and fills most of its search box.
BOWL_VALUE_MAX = 70
BOWL_CELL_FRACTION = 0.25

# A "good potato" colour range matching more of the playfield than this is
# matching the board, not potatoes.
MAX_SENSIBLE_COVERAGE = 0.35

# Edges trimmed off the playfield reference so it can still be found if the
# window shifts a few pixels.
REFERENCE_INSET = 0.15


# --------------------------------------------------------------------------- #
# Colour helpers
# --------------------------------------------------------------------------- #

def hsv_mask(hsv: np.ndarray, lo: list[int], hi: list[int]) -> np.ndarray:
    """Binary mask for an HSV range; hue ranges may wrap past 179 (e.g. red)."""
    lo = [int(v) for v in lo]
    hi = [int(v) for v in hi]
    if lo[0] <= hi[0]:
        return cv2.inRange(hsv, np.array(lo, np.uint8), np.array(hi, np.uint8))
    lower = cv2.inRange(hsv, np.array(lo, np.uint8), np.array([179, hi[1], hi[2]], np.uint8))
    upper = cv2.inRange(hsv, np.array([0, lo[1], lo[2]], np.uint8), np.array(hi, np.uint8))
    return cv2.bitwise_or(lower, upper)


def ink_coverage(bgr: np.ndarray, lo: list[int], hi: list[int]) -> float:
    """Fraction of the image whose colour falls in the HSV range."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    return float(hsv_mask(hsv, lo, hi).mean()) / 255.0


def text_ink_coverage(bgr: np.ndarray, lo: list[int], hi: list[int],
                      solid: float = 0.9) -> float:
    """Ink coverage with near-solid rows and columns discarded.

    Text never fills a whole row, but a border line caught by a box placed a
    pixel off does - and would otherwise swamp the reading. A uniform image
    (e.g. a white window) therefore reads as 0.
    """
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    mask = hsv_mask(hsv, lo, hi) > 0
    if mask.size == 0:
        return 0.0
    keep_rows = mask.mean(axis=1) < solid
    keep_cols = mask.mean(axis=0) < solid
    if not keep_rows.any() or not keep_cols.any():
        return 0.0
    return float(mask[keep_rows][:, keep_cols].mean())


def range_from_samples(samples: list[np.ndarray],
                       fallback: list[list[int]]) -> list[list[int]]:
    """HSV range spanning the sampled pixels plus some slack.

    Callers should check the result with :func:`ink_coverage` - a single
    sample from a dark bowl widens the range to cover the whole board.
    """
    if not samples:
        return [list(v) for v in fallback]
    stacked = np.concatenate(samples)
    margin = np.array([4, 40, 40])
    lo = np.clip(np.percentile(stacked, 5, axis=0) - margin, 0, [179, 255, 255]).astype(int)
    hi = np.clip(np.percentile(stacked, 95, axis=0) + margin, 0, [179, 255, 255]).astype(int)
    return [lo.tolist(), hi.tolist()]


def largest_blob(mask: np.ndarray) -> tuple[int, tuple[float, float]]:
    """Area and centroid of the largest connected blob - ignores speckle."""
    count, _, stats, centroids = cv2.connectedComponentsWithStats(
        np.ascontiguousarray(mask), connectivity=8
    )
    if count <= 1:
        return 0, (0.0, 0.0)
    best = int(np.argmax(stats[1:, cv2.CC_STAT_AREA])) + 1
    cx, cy = centroids[best]
    return int(stats[best, cv2.CC_STAT_AREA]), (float(cx), float(cy))


def save_playfield_reference(frame: np.ndarray, path: Path | None = None) -> Path:
    """Save an inset crop of the empty playfield, used to recognise the minigame screen."""
    path = Path(path or PLAYFIELD_REFERENCE)
    path.parent.mkdir(parents=True, exist_ok=True)
    h, w = frame.shape[:2]
    dy, dx = int(h * REFERENCE_INSET), int(w * REFERENCE_INSET)
    crop = frame[dy:h - dy, dx:w - dx]
    ok, buf = cv2.imencode(".png", crop)
    if not ok:
        raise RuntimeError("could not encode the playfield reference")
    buf.tofile(str(path))
    log.info("Saved playfield reference %dx%d to %s", crop.shape[1], crop.shape[0], path)
    return path


def find_grid(frame: np.ndarray, rows: int, cols: int
              ) -> tuple[tuple[float, float], tuple[float, float]] | None:
    """Find the toilet grid by its empty bowls, at whatever size the game draws it.

    Returns the centre of the top-left bowl and the spacing, in frame pixels,
    or None unless all rows x cols bowls are visible in a regular lattice.
    A bowl with a potato in it no longer looks like a solid dark oval, so this
    only succeeds on an empty board.
    """
    value = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)[:, :, 2]
    dark = (value < BOWL_VALUE_MAX).astype(np.uint8)
    count, _, stats, centroids = cv2.connectedComponentsWithStats(dark, connectivity=8)
    bowls, sizes = [], []
    for i in range(1, count):
        _, _, w, h, area = stats[i]
        # A filled oval: solid (an ellipse fills ~78% of its box) and not a sliver.
        if area >= 80 and 0.5 <= w / h <= 2.0 and area / (w * h) >= 0.55:
            bowls.append(centroids[i])
            sizes.append((w, h))
    if len(bowls) < rows * cols:
        return None
    pts = np.array(bowls, dtype=float)

    for i in sorted(range(len(pts)), key=lambda k: (pts[k][1], pts[k][0])):
        x, y = pts[i]
        w, h = sizes[i]
        right = [p[0] - x for p in pts if p[0] - x > w * 0.8 and abs(p[1] - y) < h * 0.3]
        below = [p[1] - y for p in pts if p[1] - y > h * 0.8 and abs(p[0] - x) < w * 0.3]
        if (cols > 1 and not right) or (rows > 1 and not below):
            continue
        px = min(right) if right else float(w)
        py = min(below) if below else float(h)
        tolerance = 0.25 * min(px, py)

        cells = []
        for r in range(rows):
            for c in range(cols):
                dist = np.hypot(pts[:, 0] - (x + c * px), pts[:, 1] - (y + r * py))
                k = int(dist.argmin())
                if dist[k] > tolerance:
                    break
                cells.append((r, c, pts[k]))
            else:
                continue
            break
        if len(cells) != rows * cols:
            continue

        # Least-squares lattice through every bowl, not just the first two.
        rs = np.array([r for r, _, _ in cells], float)
        cs = np.array([c for _, c, _ in cells], float)
        xs = np.array([p[0] for _, _, p in cells])
        ys = np.array([p[1] for _, _, p in cells])
        if cols > 1:
            px, ox = np.polyfit(cs, xs, 1)
        else:
            ox = xs.mean()
        if rows > 1:
            py, oy = np.polyfit(rs, ys, 1)
        else:
            oy = ys.mean()
        return (float(ox), float(oy)), (float(px), float(py))
    return None


# --------------------------------------------------------------------------- #
# Results
# --------------------------------------------------------------------------- #

@dataclass
class CellResult:
    index: int
    row: int
    col: int
    label: str = EMPTY
    good_area: int = 0
    bad_area: int = 0
    good_score: float = 0.0
    bad_score: float = 0.0
    point: tuple[int, int] = (0, 0)  # screen coordinates to click

    @property
    def hit(self) -> bool:
        return self.label == GOOD


@dataclass
class ScanResult:
    cells: list[CellResult] = field(default_factory=list)
    hits: list[CellResult] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Grid detector
# --------------------------------------------------------------------------- #

class GridDetector:
    """Judges every cell of the grid from a single playfield frame."""

    def __init__(self, cfg: Config, pack: TemplatePack | None = None) -> None:
        self.cfg = cfg
        self.pack = pack if pack is not None else TemplatePack.load(cfg.detection.template_pack)
        self.reference_path: Path | None = PLAYFIELD_REFERENCE
        self._reference: np.ndarray | None = None
        self._reference_missing = False
        self._warned_reference = False
        self._scaled_reference: tuple[tuple[int, int], np.ndarray] | None = None
        self._layout()

    def _layout(self) -> None:
        """Cut the play area into cell slices; redone when the grid moves."""
        self.area = self.cfg.play_area
        self.slices = []
        for index, row, col, region in self.cfg.grid.cells():
            x0, y0 = region.x - self.area.x, region.y - self.area.y
            sl = (slice(y0, y0 + region.h), slice(x0, x0 + region.w))
            self.slices.append((index, row, col, region, sl))

    def _follow_grid(self) -> None:
        area = self.cfg.play_area
        if (area.x, area.y, area.w, area.h) != (
            self.area.x, self.area.y, self.area.w, self.area.h
        ):
            self._layout()

    # -- screen identity ---------------------------------------------------- #

    def reference(self) -> np.ndarray | None:
        """The recorded picture of the empty playfield, if there is one."""
        if self._reference is not None or self._reference_missing:
            return self._reference
        path = self.reference_path
        if path is not None and path.exists():
            self._reference = cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)
        if self._reference is None:
            self._reference_missing = True
        return self._reference

    def playfield_match(self, frame: np.ndarray) -> float | None:
        """Similarity of the frame to the recorded playfield, or None without one."""
        ref = self._reference_for(frame)
        if ref is None:
            return None
        if ref.shape[0] > frame.shape[0] or ref.shape[1] > frame.shape[1]:
            log.warning("Playfield reference is larger than the capture area - "
                        "re-run 'python run.py reference'")
            self._reference, self._reference_missing = None, True
            return None
        return float(cv2.matchTemplate(frame, ref, cv2.TM_CCOEFF_NORMED).max())

    def _reference_for(self, frame: np.ndarray) -> np.ndarray | None:
        """The reference, rescaled if it was recorded with the game at another size."""
        ref = self.reference()
        if ref is None:
            return None
        h, w = frame.shape[:2]
        want_h = h - 2 * int(h * REFERENCE_INSET)
        want_w = w - 2 * int(w * REFERENCE_INSET)
        sy, sx = want_h / ref.shape[0], want_w / ref.shape[1]
        same_size = abs(sx - 1) <= 0.03 and abs(sy - 1) <= 0.03
        # Only a plausible, even rescale; anything else is a reference from
        # another setup, which falls back to the bowl check.
        if same_size or not (0.5 <= sx <= 2 and 0.5 <= sy <= 2 and abs(sx / sy - 1) <= 0.05):
            return ref
        if self._scaled_reference is None or self._scaled_reference[0] != (want_w, want_h):
            interpolation = cv2.INTER_AREA if sx < 1 else cv2.INTER_LINEAR
            self._scaled_reference = ((want_w, want_h),
                                      cv2.resize(ref, (want_w, want_h), interpolation=interpolation))
        return self._scaled_reference[1]

    def bowl_score(self, frame: np.ndarray) -> float:
        """Fraction of cells holding a dark bowl - the fallback without a reference."""
        self._follow_grid()
        value = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)[:, :, 2]
        dark = value < BOWL_VALUE_MAX
        qualifying = sum(1 for *_, sl in self.slices if dark[sl].mean() > BOWL_CELL_FRACTION)
        return qualifying / max(1, len(self.slices))

    def playfield_score(self, frame: np.ndarray) -> float:
        match = self.playfield_match(frame)
        return match if match is not None else self.bowl_score(frame)

    def playfield_method(self) -> str:
        return "reference" if self.reference() is not None else "bowls"

    def on_playfield(self, frame: np.ndarray) -> bool:
        """Whether the frame shows the Whack-A-Potato board."""
        det = self.cfg.detection
        if not det.require_playfield:
            return True
        match = self.playfield_match(frame)
        if match is not None:
            return match >= det.playfield_match_min
        if not self._warned_reference:
            self._warned_reference = True
            log.warning("No playfield reference recorded - falling back to counting dark "
                        "cells, which other screens can pass. Run 'python run.py reference' "
                        "with the minigame open.")
        return self.bowl_score(frame) >= det.playfield_min_bowls

    # -- scanning ----------------------------------------------------------- #

    def scan(self, frame: np.ndarray) -> ScanResult:
        """Classify every cell in one playfield frame (BGR, sized to play_area)."""
        self._follow_grid()
        det = self.cfg.detection
        good_mask = bad_mask = None
        if det.strategy in ("color", "hybrid"):
            hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
            good_mask = hsv_mask(hsv, *det.color_good)
            if det.color_bad:
                bad_mask = hsv_mask(hsv, *det.color_bad)

        result = ScanResult()
        for index, row, col, region, sl in self.slices:
            cell = CellResult(index=index, row=row, col=col, point=region.center)
            self._score_cell(cell, frame, good_mask, bad_mask, sl)
            result.cells.append(cell)
            if cell.hit:
                result.hits.append(cell)
        return result

    def _score_cell(self, cell, frame, good_mask, bad_mask, sl) -> None:
        det = self.cfg.detection
        strategy = det.strategy

        blob_center: tuple[float, float] | None = None
        if good_mask is not None:
            cell.good_area, centroid = largest_blob(good_mask[sl])
            if cell.good_area >= det.min_pixels:
                blob_center = centroid
            if bad_mask is not None:
                cell.bad_area = largest_blob(bad_mask[sl])[0]

        if strategy == "color" or (strategy == "hybrid" and blob_center is None):
            if blob_center is not None and cell.good_area > cell.bad_area:
                cell.label = GOOD
                cell.point = self._to_screen(sl, blob_center)
            elif cell.bad_area >= det.min_pixels:
                cell.label = BAD
            return

        # Templates only run on cells that colour already flagged (hybrid) or
        # on every cell (template strategy).
        roi = frame[sl]
        best_good = match_best(roi, self.pack.good)
        cell.good_score = best_good.score
        if self.pack.bad:
            cell.bad_score = match_best(roi, self.pack.bad).score

        if cell.bad_score > cell.good_score and cell.bad_score >= det.bad_threshold:
            cell.label = BAD
        elif strategy == "template":
            if cell.good_score >= det.good_threshold:
                cell.label = GOOD
                cell.point = self._to_screen(sl, best_good.center)
        elif not (det.require_template and cell.good_score < det.good_threshold):
            cell.label = GOOD
            cell.point = self._to_screen(sl, blob_center)

    def _to_screen(self, sl, local: tuple[float, float]) -> tuple[int, int]:
        ys, xs = sl
        return (int(self.area.x + xs.start + round(local[0])),
                int(self.area.y + ys.start + round(local[1])))


# --------------------------------------------------------------------------- #
# Interface state
# --------------------------------------------------------------------------- #

class UiDetector:
    """Reads the banner to tell whether a round can start or has finished.

    The START button looks the same during cooldown, so it can't be used; the
    banner shows "Potatoes are ready..." when a round is available and a MM:SS
    countdown when it isn't. Its white-text coverage separates the states.
    """

    def __init__(self, cfg: Config, pack: TemplatePack, capture: ScreenCapture) -> None:
        self.cfg = cfg
        self.pack = pack
        self.capture = capture
        self.last_ready_score = 0.0
        self.last_ready_ink = 0.0
        self.last_game_over_ink = 0.0
        self._warned: set[str] = set()

    def _warn_once(self, key: str, message: str, *args) -> None:
        if key not in self._warned:
            self._warned.add(key)
            log.warning(message, *args)

    def has_ready_landmark(self) -> bool:
        return self.cfg.region("ready") is not None

    def game_visible(self) -> bool:
        """Whether the game's own window owns the playfield corners and the banner."""
        if not self.cfg.detection.verify_window or not winapi.IS_WINDOWS:
            return True
        title = self.cfg.window_title
        if not title:
            return True

        hwnd = winapi.find_window(title)
        if not hwnd:
            self._warn_once("window", "No window titled %r on screen - is the game running?",
                            title)
            return False

        area = self.cfg.play_area
        points = [area.center,
                  (area.x + 2, area.y + 2), (area.right - 2, area.y + 2),
                  (area.x + 2, area.bottom - 2), (area.right - 2, area.bottom - 2)]
        region = self.cfg.region("ready")
        if region is not None:
            points.append(region.center)
        return all(winapi.window_at(x, y) == hwnd for x, y in points)

    def _banner_ink(self) -> float | None:
        region = self.cfg.region("ready")
        if region is None:
            return None
        return text_ink_coverage(self.capture.grab(region), *self.cfg.detection.ink_hsv)

    def _banner_template_score(self) -> float | None:
        region = self.cfg.region("ready")
        template = self.pack.ui.get("ready")
        if region is None or template is None:
            return None
        th, tw = template.image.shape[:2]
        if th > region.h or tw > region.w:
            region = Region.centered(*region.center, max(region.w, int(tw * 1.4)),
                                     max(region.h, int(th * 1.4)))
            log.info("Widened the ready region to %dx%d so the template fits",
                     region.w, region.h)
            self.cfg.set_region("ready", region)
        return match_template(self.capture.grab(region), template).score

    def ready(self) -> bool:
        """True when a round can be started."""
        det = self.cfg.detection
        if not self.game_visible():
            self._warn_once("covered", "Something is covering the game - standing down until "
                                       "it is back in front.")
            return False

        if self.cfg.region("ready") is None:
            self._warn_once("ready", "No banner region configured - starting rounds blind. "
                                     "Run 'python run.py setup'.")
            return True

        use_template = det.ready_method == "template" or (
            det.ready_method == "auto" and "ready" in self.pack.ui
        )
        if use_template:
            score = self._banner_template_score()
            if score is not None:
                self.last_ready_score = score
                return score >= det.ready_threshold

        ink = self._banner_ink()
        self.last_ready_ink = ink
        if ink > det.ready_ink_max:
            self._warn_once("too_bright", "The banner region is %.0f%% ink, past the %.0f%% "
                                          "limit - that is not the banner.",
                            ink * 100, det.ready_ink_max * 100)
            return False
        return ink >= det.ready_ink_min

    def game_over(self) -> bool:
        """True when the banner has gone quiet - the round is over."""
        ink = self._banner_ink()
        if ink is None:
            return False
        self.last_game_over_ink = ink
        return ink <= self.cfg.detection.game_over_ink_max
