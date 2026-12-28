"""Following the game window when it moves after setup."""

import copy
import json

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


def test_a_resized_window_holds_fire():
    bot = make_bot([], idle_end_seconds=1.5, max_game_seconds=0.6)
    bot.cfg.window = Region(0, 0, 1600, 1200)
    bot.locate_window = lambda: Region(0, 0, 1280, 960)
    bot.capture = ScriptedScreen([build_frame(bot.cfg, {(0, 0), (1, 2)}, set())])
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
