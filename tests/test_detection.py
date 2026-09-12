"""Cell detection against a synthetic 3x5 board with potatoes in known cells."""

import cv2
import numpy as np

from fapiwhack.config import Config, Point
from fapiwhack.detect import BAD, GOOD, GridDetector, hsv_mask, largest_blob
from fapiwhack.templates import BAD as BAD_KIND
from fapiwhack.templates import GOOD as GOOD_KIND
from fapiwhack.templates import Template, TemplatePack, match_template

BOWL = (15, 20, 33)       # BGR, the dark toilet interior as measured in-game
BOARD = (30, 60, 120)     # orange wood - potato-coloured on purpose
POTATO_BROWN = (74, 149, 208)
POTATO_GOLDEN = (16, 189, 254)
POTATO_BAD = (60, 200, 60)

ORIGIN = (400, 300)
PITCH = (120, 150)
CELL = (72, 58)
BOWL_AXES = (34, 26)


def build_config() -> Config:
    cfg = Config()
    cfg.grid.origin = Point(*ORIGIN)
    cfg.grid.pitch = Point(*PITCH)
    cfg.grid.cell = Point(*CELL)
    cfg.detection.strategy = "color"
    return cfg


def build_frame(cfg: Config, good_cells, bad_cells) -> np.ndarray:
    """Render a fake playfield sized to the config's capture area."""
    area = cfg.play_area
    frame = np.full((area.h, area.w, 3), BOARD, np.uint8)
    for _, row, col, region in cfg.grid.cells():
        cx, cy = region.center[0] - area.x, region.center[1] - area.y
        cv2.ellipse(frame, (cx, cy), BOWL_AXES, 0, 0, 360, BOWL, -1)
        if (row, col) in good_cells:
            colour = POTATO_GOLDEN if (row + col) % 2 else POTATO_BROWN
            cv2.ellipse(frame, (cx, cy - 8), (22, 9), 0, 0, 360, colour, -1)
        elif (row, col) in bad_cells:
            cv2.ellipse(frame, (cx, cy - 8), (22, 9), 0, 0, 360, POTATO_BAD, -1)
    return frame


def detector(cfg: Config, pack: TemplatePack | None = None) -> GridDetector:
    d = GridDetector(cfg, pack or TemplatePack())
    d.reference_path = None
    return d


def cut(frame, cfg, cell) -> np.ndarray:
    """Crop the top of a cell, the way the grab tool would."""
    region = cfg.grid.cell_region(*cell)
    area = cfg.play_area
    x0, y0 = region.x - area.x, region.y - area.y
    return np.ascontiguousarray(frame[y0 + 6: y0 + 28, x0 + 10: x0 + 62])


def stamp_decoy(frame, cfg, cell) -> None:
    """A potato-coloured impostor that colour alone cannot tell apart."""
    area = cfg.play_area
    cx, cy = cfg.grid.cell_center(*cell)
    cx, cy = cx - area.x, cy - area.y
    cv2.ellipse(frame, (cx, cy - 8), (22, 9), 0, 0, 360, POTATO_GOLDEN, -1)
    for dx in (-11, 0, 11):
        cv2.circle(frame, (cx + dx, cy - 8), 3, (20, 20, 20), -1)


def labels(cfg, frame, pack=None) -> dict:
    return {(c.row, c.col): c.label for c in detector(cfg, pack).scan(frame).cells}


# --------------------------------------------------------------------------- #

def test_finds_exactly_the_good_cells():
    cfg = build_config()
    good = {(0, 2), (2, 4), (1, 0)}
    frame = build_frame(cfg, good, {(1, 1), (0, 4)})
    hits = {(c.row, c.col) for c in detector(cfg).scan(frame).hits}
    assert hits == good


def test_click_point_tracks_the_potato_not_the_cell_centre():
    cfg = build_config()
    hit = detector(cfg).scan(build_frame(cfg, {(0, 0)}, set())).hits[0]
    cx, cy = cfg.grid.cell_center(0, 0)
    assert abs(hit.point[0] - cx) <= 3
    assert -12 <= hit.point[1] - cy <= -4, "the potato was drawn 8px above centre"


def test_bad_colour_range_marks_a_cell_bad():
    cfg = build_config()
    cfg.detection.color_bad = [[40, 90, 90], [80, 255, 255]]
    result = labels(cfg, build_frame(cfg, {(0, 1)}, {(0, 3)}))
    assert result[(0, 1)] == GOOD
    assert result[(0, 3)] == BAD


def test_empty_board_produces_no_hits():
    cfg = build_config()
    assert detector(cfg).scan(build_frame(cfg, set(), set())).hits == []


def test_hue_range_wraps_around_red():
    hsv = np.zeros((10, 10, 3), np.uint8)
    hsv[:, :5] = (176, 255, 255)
    hsv[:, 5:] = (4, 255, 255)
    assert hsv_mask(hsv, [170, 100, 100], [10, 255, 255]).mean() == 255


def test_largest_blob_ignores_speckle():
    mask = np.zeros((60, 60), np.uint8)
    mask[10:30, 10:40] = 255
    mask[50, 5] = mask[55, 58] = 255
    area, (cx, cy) = largest_blob(mask)
    assert area == 20 * 30
    assert 24 <= cx <= 25 and 19 <= cy <= 20


def test_masked_template_matching_is_finite():
    """Masked matching can emit NaN over flat patches; scores must stay usable."""
    image = np.random.default_rng(0).integers(0, 255, (20, 30, 3), dtype=np.uint8)
    mask = np.zeros((20, 30), np.uint8)
    mask[5:15, 5:25] = 255
    flat = np.full((40, 50, 3), 128, np.uint8)
    score = match_template(flat, Template("t", GOOD_KIND, image, mask)).score
    assert np.isfinite(score) and -1.0 <= score <= 1.0


def test_hybrid_matches_color_when_no_templates_exist():
    cfg = build_config()
    good = {(0, 0), (1, 3), (2, 2)}
    frame = build_frame(cfg, good, set())
    by_color = {(c.row, c.col) for c in detector(cfg).scan(frame).hits}
    cfg.detection.strategy = "hybrid"
    by_hybrid = {(c.row, c.col) for c in detector(cfg).scan(frame).hits}
    assert by_color == by_hybrid == good


def test_a_bad_template_vetoes_a_colour_hit():
    cfg = build_config()
    cfg.detection.strategy = "hybrid"
    cfg.detection.bad_threshold = 0.6
    frame = build_frame(cfg, {(0, 1)}, set())
    stamp_decoy(frame, cfg, (1, 2))

    pack = TemplatePack()
    pack.good.append(Template("potato", GOOD_KIND, cut(frame, cfg, (0, 1)), None))
    pack.bad.append(Template("decoy", BAD_KIND, cut(frame, cfg, (1, 2)), None))

    result = labels(cfg, frame, pack)
    assert result[(0, 1)] == GOOD
    assert result[(1, 2)] == BAD


def test_bad_templates_alone_do_not_veto_everything():
    """With no good templates, only a confident bad match may veto."""
    cfg = build_config()
    cfg.detection.strategy = "hybrid"
    cfg.detection.bad_threshold = 0.9
    frame = build_frame(cfg, {(0, 1)}, set())
    stamp_decoy(frame, cfg, (1, 2))

    pack = TemplatePack()
    pack.bad.append(Template("decoy", BAD_KIND, cut(frame, cfg, (1, 2)), None))

    result = labels(cfg, frame, pack)
    assert result[(0, 1)] == GOOD
    assert result[(1, 2)] == BAD


def test_require_template_rejects_colour_only_hits():
    cfg = build_config()
    cfg.detection.strategy = "hybrid"
    cfg.detection.require_template = True
    cfg.detection.good_threshold = 0.99
    frame = build_frame(cfg, {(0, 0)}, set())

    noise = np.random.default_rng(1).integers(0, 255, (12, 30, 3), dtype=np.uint8)
    pack = TemplatePack()
    pack.good.append(Template("noise", GOOD_KIND, noise, None))
    assert detector(cfg, pack).scan(frame).hits == []
