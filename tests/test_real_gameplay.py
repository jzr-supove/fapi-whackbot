"""Detection against the toilet grid cut from real gameplay screenshots.

The boards contain a tan potato (whack), a golden one (whack) and a
green-masked one (skip). The wooden board matches the good-potato colour
range, so only a search box kept inside the bowl excludes it.
"""

import tempfile
from pathlib import Path

import cv2
import numpy as np

from fapiwhack.config import Config, Point
from fapiwhack.detect import (BAD, GOOD, MAX_SENSIBLE_COVERAGE, GridDetector, ink_coverage,
                              range_from_samples, save_playfield_reference)
from fapiwhack.templates import TemplatePack

FIXTURES = Path(__file__).resolve().parent / "fixtures"

# Grid geometry inside the cropped fixtures.
ORIGIN = Point(80, 90)
PITCH = Point(86, 142)
SAFE_CELL = Point(56, 60)

BOARDS = {
    "board_good_tan": (GOOD, (0, 2)),
    "board_good_gold": (GOOD, (2, 2)),
    "board_bad_green": (BAD, (0, 1)),
}


def load(name: str) -> np.ndarray:
    img = cv2.imdecode(np.fromfile(str(FIXTURES / f"{name}.png"), np.uint8), cv2.IMREAD_COLOR)
    assert img is not None, f"missing fixture {name}"
    return img


def make_cfg(cell: Point = SAFE_CELL, **detection) -> Config:
    cfg = Config()
    cfg.grid.origin = ORIGIN
    cfg.grid.pitch = PITCH
    cfg.grid.cell = cell
    cfg.detection.strategy = "color"
    for key, value in detection.items():
        setattr(cfg.detection, key, value)
    return cfg


def detector_for(cfg: Config) -> GridDetector:
    """A detector that ignores any reference the user has recorded."""
    detector = GridDetector(cfg, TemplatePack())
    detector.reference_path = None
    return detector


def frame_of(name: str, cfg: Config) -> np.ndarray:
    area = cfg.play_area
    return load(name)[area.y: area.bottom, area.x: area.right]


def scan(name: str, cfg: Config):
    return detector_for(cfg).scan(frame_of(name, cfg))


def labelled(result, label):
    return sorted((c.row, c.col) for c in result.cells if c.label == label)


# --------------------------------------------------------------------------- #

def test_each_potato_is_found_in_the_cell_it_popped_up_in():
    for name, (want, cell) in BOARDS.items():
        assert labelled(scan(name, make_cfg()), want) == [cell], name


def test_the_green_potato_is_skipped_not_whacked():
    result = scan("board_bad_green", make_cfg())
    assert result.hits == []
    assert labelled(result, BAD) == [(0, 1)]


def test_every_other_cell_stays_empty():
    for name, (_, cell) in BOARDS.items():
        empty = [(c.row, c.col) for c in scan(name, make_cfg()).cells if c.label == "empty"]
        assert len(empty) == 14 and cell not in empty, name


def test_an_oversized_search_box_makes_every_cell_fire():
    """Past ~74% x 48% of the pitch the box reaches the potato-coloured board."""
    assert len(scan("board_good_tan", make_cfg(cell=Point(70, 92))).hits) == 15
    assert len(scan("board_good_tan", make_cfg(cell=Point(64, 68))).hits) == 1


def test_the_board_really_does_match_the_good_potato_range():
    lo, hi = (np.array(v, np.uint8) for v in Config().detection.color_good)
    wood = load("board_good_tan")[420:450, 470:500]
    assert cv2.inRange(cv2.cvtColor(wood, cv2.COLOR_BGR2HSV), lo, hi).mean() / 255 > 0.9


def test_shipped_defaults_are_the_ones_that_work():
    cfg = Config()
    cfg.grid.origin, cfg.grid.pitch, cfg.grid.cell = ORIGIN, PITCH, SAFE_CELL
    for name, (want, cell) in BOARDS.items():
        assert labelled(scan(name, cfg), want) == [cell], name


def test_default_bad_range_does_not_swallow_the_good_potatoes():
    for name in ("board_good_tan", "board_good_gold"):
        assert labelled(scan(name, make_cfg()), BAD) == [], name


def test_click_point_lands_on_the_potato_face():
    for name, (label, cell) in BOARDS.items():
        if label != GOOD:
            continue
        hit = scan(name, make_cfg()).hits[0]
        cx, cy = make_cfg().grid.cell_center(*cell)
        assert abs(hit.point[0] - cx) <= 20 and abs(hit.point[1] - cy) <= 24, name


def test_a_colour_range_learned_from_a_dark_pixel_is_rejected():
    """One bright and one dark sample widen the range past the tuner's guard."""
    cfg = make_cfg()
    frame = frame_of("board_good_tan", cfg)
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    area = cfg.play_area

    def sample(point):
        x, y = point[0] - area.x, point[1] - area.y
        return hsv[y - 2: y + 3, x - 2: x + 3].reshape(-1, 3)

    potato, bowl = sample(cfg.grid.cell_center(0, 2)), sample(cfg.grid.cell_center(1, 0))
    stock = Config().detection.color_good
    assert ink_coverage(frame, *range_from_samples([potato], stock)) < MAX_SENSIBLE_COVERAGE
    assert ink_coverage(frame, *range_from_samples([potato, bowl], stock)) > MAX_SENSIBLE_COVERAGE


def test_an_over_wide_colour_range_makes_every_cell_fire():
    cfg = make_cfg()
    frame = frame_of("board_good_tan", cfg)
    broken = [[0, 0, 0], [18, 255, 238]]
    assert ink_coverage(frame, *broken) > 0.9
    assert len(detector_for(make_cfg(color_good=broken)).scan(frame).hits) == 15
    assert len(detector_for(cfg).scan(frame).hits) == 1


def test_a_reference_picture_identifies_the_screen():
    """The cooldown frame is from a different session than the reference."""
    cfg = make_cfg()
    with tempfile.TemporaryDirectory() as tmp:
        ref_path = save_playfield_reference(frame_of("board_good_tan", cfg),
                                            Path(tmp) / "playfield.png")
        detector = detector_for(cfg)
        detector.reference_path = ref_path
        scores = {n: detector.playfield_match(frame_of(n, cfg))
                  for n in (*BOARDS, "board_cooldown_screen", "board_main_screen")}

    minigame = [scores[n] for n in (*BOARDS, "board_cooldown_screen")]
    assert min(minigame) >= 0.7, scores
    assert scores["board_main_screen"] < 0.3, scores
    assert detector.playfield_method() == "reference"


def test_a_reference_bigger_than_the_capture_area_falls_back_to_bowls():
    cfg = make_cfg()
    detector = detector_for(cfg)
    detector._reference = np.zeros((5000, 5000, 3), np.uint8)
    frame = frame_of("board_good_tan", cfg)
    assert detector.playfield_match(frame) is None
    assert detector.on_playfield(frame) is True


def test_the_main_game_screen_is_not_mistaken_for_the_playfield():
    cfg = make_cfg()
    detector = detector_for(cfg)
    for name in BOARDS:
        assert detector.on_playfield(frame_of(name, cfg)), name
    assert detector.playfield_score(frame_of("board_main_screen", cfg)) <= 0.3
    assert detector.on_playfield(frame_of("board_main_screen", cfg)) is False


def test_the_main_screen_would_otherwise_have_produced_clicks():
    """Why the screen check matters: colour alone finds 'potatoes' on the farm."""
    assert scan("board_main_screen", make_cfg()).hits


def test_the_playfield_check_can_be_turned_off():
    cfg = make_cfg(require_playfield=False)
    assert detector_for(cfg).on_playfield(frame_of("board_main_screen", cfg)) is True
