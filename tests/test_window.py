"""Following the game window when it moves after setup."""

import copy
import json
import tempfile
from pathlib import Path

import cv2
import numpy as np

from fapiwhack.capture import Region
from fapiwhack.config import Config, Point, load
from test_bot import ScriptedScreen, ScriptedUi, make_bot
from test_detection import build_frame

SET_UP_AT = Region(300, 50, 1280, 960)


def placed_config() -> Config:
    cfg = Config()
    cfg.grid.origin = Point(400, 300)
    cfg.start_button = Point(500, 900)
    cfg.set_region("ready", Region(380, 100, 400, 36))
    cfg.window = Region(SET_UP_AT.x, SET_UP_AT.y, SET_UP_AT.w, SET_UP_AT.h)
    return cfg


def box(region: Region) -> tuple[int, int, int, int]:
    return (region.x, region.y, region.w, region.h)


def test_a_moved_window_shifts_every_coordinate():
    cfg = placed_config()
    assert cfg.follow_window(Region(330, 40, 1280, 960)) is None
    assert cfg.grid.origin == Point(430, 290)
    assert cfg.start_button == Point(530, 890)
    assert box(cfg.region("ready")) == (410, 90, 400, 36)
    assert box(cfg.window) == (330, 40, 1280, 960)


def test_a_resized_window_is_reported_and_nothing_moves():
    cfg = placed_config()
    problem = cfg.follow_window(Region(330, 40, 1024, 768))
    assert problem and "1024x768" in problem and "1280x960" in problem
    assert cfg.grid.origin == Point(400, 300)
    assert box(cfg.window) == box(SET_UP_AT)


def test_without_a_recorded_window_nothing_moves():
    cfg = placed_config()
    cfg.window = None
    assert cfg.follow_window(Region(330, 40, 1280, 960)) is None
    assert cfg.grid.origin == Point(400, 300)
    assert cfg.window is None


def test_the_window_survives_a_save_and_old_configs_load_without_one(tmp_path):
    path = placed_config().save(tmp_path / "config.json")
    assert box(load(path).window) == box(SET_UP_AT)

    old = json.loads(path.read_text(encoding="utf-8"))
    del old["window"]
    path.write_text(json.dumps(old), encoding="utf-8")
    assert load(path).window is None


def test_the_bot_clicks_where_the_window_moved_to():
    bot = make_bot([], ui=ScriptedUi(over_after=1), min_round_seconds=0)
    bot.cfg.window = Region(0, 0, 1600, 1200)
    moved = Region(25, -15, 1600, 1200)
    bot.locate_window = lambda: moved

    expected_cfg = copy.deepcopy(bot.cfg)
    expected_cfg.follow_window(moved)
    good = {(0, 0), (1, 4)}
    bot.capture = ScriptedScreen([build_frame(expected_cfg, good, set())])
    bot.play_round()

    expected = {expected_cfg.grid.cell_center(r, c) for r, c in good}
    assert len(bot.mouse.clicks) == len(good)
    for x, y in bot.mouse.clicks:
        assert any(abs(x - ex) <= 4 and abs(y - ey) <= 12 for ex, ey in expected), (x, y)


def test_a_resized_window_holds_fire_until_the_board_is_found():
    bot = make_bot([], idle_end_seconds=1.5, max_game_seconds=0.6)
    bot.cfg.window = Region(0, 0, 1600, 1200)
    bot.locate_window = lambda: Region(0, 0, 1280, 960)
    bot.capture = ScriptedScreen([])  # no board anywhere on screen
    assert bot.play_round() == "timeout"
    assert bot.mouse.clicks == []
    assert "1280x960" in bot.blocked_reason()


def test_preflight_records_the_window_for_an_old_config():
    bot = make_bot([])
    bot.capture = ScriptedScreen([build_frame(bot.cfg, {(0, 0)}, set())])
    found = Region(10, 20, 1600, 1200)
    bot.locate_window = lambda: found
    assert bot.cfg.window is None
    assert bot.preflight() is True
    assert box(bot.cfg.window) == box(found)


# --------------------------------------------------------------------------- #
# Resizing: the game redraws the board at a new scale.

from test_real_gameplay import ORIGIN as REAL_ORIGIN  # noqa: E402
from test_real_gameplay import PITCH as REAL_PITCH  # noqa: E402
from test_real_gameplay import detector_for, frame_of, make_cfg  # noqa: E402
from test_real_gameplay import load as load_fixture  # noqa: E402

from fapiwhack.detect import find_grid, save_playfield_reference  # noqa: E402


def near(found, expected, tolerance):
    return all(abs(f - e) <= tolerance for f, e in zip(found, expected))


def test_find_grid_locates_the_real_board():
    origin, pitch = find_grid(load_fixture("board_cooldown_screen"), 3, 5)
    assert near(origin, (REAL_ORIGIN.x, REAL_ORIGIN.y), 8), origin
    assert near(pitch, (REAL_PITCH.x, REAL_PITCH.y), 2), pitch


def test_find_grid_locates_the_real_board_drawn_bigger():
    bigger = cv2.resize(load_fixture("board_cooldown_screen"), None, fx=1.21, fy=1.21,
                        interpolation=cv2.INTER_LINEAR)
    origin, pitch = find_grid(bigger, 3, 5)
    assert near(origin, (REAL_ORIGIN.x * 1.21, REAL_ORIGIN.y * 1.21), 10), origin
    assert near(pitch, (REAL_PITCH.x * 1.21, REAL_PITCH.y * 1.21), 2), pitch


def test_find_grid_finds_nothing_off_the_minigame():
    assert find_grid(load_fixture("board_main_screen"), 3, 5) is None
    assert find_grid(np.zeros((400, 500, 3), np.uint8), 3, 5) is None


def test_fit_grid_scales_the_setup_around_the_first_bowl():
    cfg = placed_config()
    cfg.grid.pitch = Point(100, 150)
    cfg.grid.cell = Point(50, 40)
    resized = Region(300, 50, 1600, 1200)
    cfg.fit_grid(resized, (500.0, 400.0), (120.0, 180.0))  # scale 1.2

    assert cfg.grid.origin == Point(500, 400)
    assert cfg.grid.pitch == Point(120, 180)
    assert cfg.grid.cell == Point(60, 48)
    assert cfg.start_button == Point(500 + 120, 400 + 720)       # (100, 600) * 1.2
    assert box(cfg.region("ready")) == (500 - 24, 400 - 240, 480, 43)
    assert box(cfg.window) == box(resized)


class FakeDesktop:
    """A desktop picture; each grab crops it. Moves to the next picture per grab."""

    backend = "fake"

    def __init__(self, *pictures):
        self.pictures = list(pictures)
        self.grabs = 0

    def grab(self, region):
        picture = self.pictures[min(self.grabs, len(self.pictures) - 1)]
        self.grabs += 1
        out = np.zeros((region.h, region.w, 3), np.uint8)
        h, w = picture.shape[:2]
        x0, y0 = max(region.x, 0), max(region.y, 0)
        x1, y1 = min(region.right, w), min(region.bottom, h)
        if x1 > x0 and y1 > y0:
            out[y0 - region.y: y1 - region.y, x0 - region.x: x1 - region.x] = \
                picture[y0:y1, x0:x1]
        return out

    def close(self):
        pass


def desktop_with(cfg, good):
    picture = np.zeros((1500, 2000, 3), np.uint8)
    area = cfg.play_area
    picture[area.y: area.bottom, area.x: area.right] = build_frame(cfg, good, set())
    return picture


def test_the_bot_realigns_after_a_resize_and_clicks_the_potatoes():
    bot = make_bot([], ui=ScriptedUi(over_after=2), min_round_seconds=0)
    bot.cfg.window = Region(0, 0, 1600, 1200)
    resized = Region(0, 0, 1920, 1440)
    bot.locate_window = lambda: resized

    drawn = copy.deepcopy(bot.cfg)  # the board as the game draws it after the resize
    drawn.grid.origin = Point(460, 350)
    drawn.grid.pitch = Point(144, 180)
    good = {(0, 0), (2, 3)}
    bot.capture = FakeDesktop(desktop_with(drawn, set()), desktop_with(drawn, good))
    bot.play_round()

    expected = {drawn.grid.cell_center(r, c) for r, c in good}
    assert len(bot.mouse.clicks) == len(good), bot.mouse.clicks
    for x, y in bot.mouse.clicks:
        assert any(abs(x - ex) <= 6 and abs(y - ey) <= 14 for ex, ey in expected), (x, y)
    assert box(bot.cfg.window) == box(resized)


def test_a_reference_recorded_at_another_size_still_identifies_the_screen():
    cfg = make_cfg()
    bigger = make_cfg()
    bigger.grid.origin = Point(round(REAL_ORIGIN.x * 1.21), round(REAL_ORIGIN.y * 1.21))
    bigger.grid.pitch = Point(round(REAL_PITCH.x * 1.21), round(REAL_PITCH.y * 1.21))
    bigger.grid.cell = Point(round(cfg.grid.cell.x * 1.21), round(cfg.grid.cell.y * 1.21))

    def resized_frame(name):
        picture = cv2.resize(load_fixture(name), None, fx=1.21, fy=1.21)
        area = bigger.play_area
        return picture[area.y: area.bottom, area.x: area.right]

    with tempfile.TemporaryDirectory() as tmp:
        ref = save_playfield_reference(frame_of("board_good_tan", cfg), Path(tmp) / "ref.png")
        detector = detector_for(bigger)
        detector.reference_path = ref
        assert detector.playfield_match(resized_frame("board_cooldown_screen")) >= 0.7
        assert detector.playfield_match(resized_frame("board_main_screen")) < 0.3
