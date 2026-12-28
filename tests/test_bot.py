"""The round loop, driven by a scripted screen, banner and mouse."""

import threading
import time

import numpy as np

from fapiwhack.bot import Bot
from fapiwhack.config import Config, Point
from fapiwhack.detect import GridDetector
from fapiwhack.templates import TemplatePack
from test_detection import build_frame


class ScriptedScreen:
    """Serves fixed frames, repeating the last; with none, an empty dark board."""

    backend = "scripted"

    def __init__(self, frames):
        self.frames = list(frames)
        self.index = 0

    def grab(self, region):
        if not self.frames:
            return np.zeros((region.h, region.w, 3), np.uint8)
        frame = self.frames[min(self.index, len(self.frames) - 1)]
        self.index += 1
        return frame

    def close(self):
        pass


class ScriptedUi:
    covered = False

    def __init__(self, ready_after=0, over_after=10_000):
        self.calls_ready = 0
        self.calls_over = 0
        self.ready_after = ready_after
        self.over_after = over_after
        self.last_ready_ink = 0.0

    def has_ready_landmark(self):
        return True

    def game_visible(self):
        return not self.covered

    def ready(self):
        self.calls_ready += 1
        return self.calls_ready > self.ready_after

    def game_over(self):
        self.calls_over += 1
        return self.calls_over > self.over_after


class RecordingMouse:
    def __init__(self):
        self.clicks = []
        self.releases = 0
        self.rejected = 0

    def click(self, x, y):
        self.clicks.append((x, y))
        return True

    def release(self):
        self.releases += 1


def make_bot(frames, ui=None, **timing) -> Bot:
    cfg = Config()
    cfg.grid.origin = Point(400, 300)
    cfg.grid.pitch = Point(120, 150)
    cfg.grid.cell = Point(72, 58)
    cfg.start_button = Point(500, 900)
    cfg.detection.strategy = "color"
    cfg.detection.verify_window = False
    cfg.detection.require_playfield = False
    cfg.timing.scan_fps = 1000
    cfg.timing.post_start_delay = 0.0
    cfg.timing.ui_check_interval = 0.0
    cfg.timing.cooldown_seconds = 0
    cfg.timing.idle_end_seconds = 100.0
    cfg.timing.max_game_seconds = 100
    for key, value in timing.items():
        setattr(cfg.timing, key, value)

    bot = Bot(cfg)
    bot.detector = GridDetector(cfg, TemplatePack())
    bot.detector.reference_path = None
    bot.capture = ScriptedScreen(frames)
    bot.ui = ui if ui is not None else ScriptedUi()
    bot.mouse = RecordingMouse()
    bot.locate_window = lambda: None  # never look for the real game window
    return bot


# --------------------------------------------------------------------------- #

def test_round_ends_on_the_banner_and_records_stats():
    bot = make_bot([], ui=ScriptedUi(over_after=4), min_round_seconds=0)
    bot.capture = ScriptedScreen([build_frame(bot.cfg, {(0, 0), (2, 3)}, set())])
    assert bot.play_round() == "banner"
    assert bot.stats.games_played == 1
    assert bot.stats.games[0].clicks == len(bot.mouse.clicks)
    assert bot.stats.frames > 0


def test_clicks_land_on_the_potatoes():
    bot = make_bot([], ui=ScriptedUi(over_after=1), min_round_seconds=0)
    good = {(0, 0), (1, 4)}
    bot.capture = ScriptedScreen([build_frame(bot.cfg, good, set())])
    bot.play_round()

    expected = {bot.cfg.grid.cell_center(r, c) for r, c in good}
    assert len(bot.mouse.clicks) == len(good)
    for x, y in bot.mouse.clicks:
        assert any(abs(x - ex) <= 4 and abs(y - ey) <= 12 for ex, ey in expected), (x, y)


def test_cell_cooldown_stops_one_potato_eating_many_clicks():
    bot = make_bot([], ui=ScriptedUi(over_after=40), cell_cooldown_ms=5000, min_round_seconds=0)
    bot.capture = ScriptedScreen([build_frame(bot.cfg, {(1, 1)}, set())])
    bot.play_round()
    assert len(bot.mouse.clicks) == 1


def test_round_ends_on_inactivity():
    bot = make_bot([], idle_end_seconds=0.15)
    bot.capture = ScriptedScreen([build_frame(bot.cfg, set(), set())])
    assert bot.play_round() == "idle"


def test_round_ends_at_the_safety_timeout():
    bot = make_bot([], max_game_seconds=0)
    bot.capture = ScriptedScreen([build_frame(bot.cfg, set(), set())])
    assert bot.play_round() == "timeout"


def test_dry_run_detects_but_never_clicks():
    bot = make_bot([], ui=ScriptedUi(over_after=2), min_round_seconds=0)
    bot.dry_run = True
    bot.capture = ScriptedScreen([build_frame(bot.cfg, {(0, 0), (2, 2)}, set())])
    bot.play_round()
    assert bot.mouse.clicks == []
    assert bot.stats.games[0].clicks > 0


def test_start_is_clicked_once_the_banner_reports_ready():
    bot = make_bot([], ui=ScriptedUi(ready_after=2), idle_poll_interval=0.01)
    assert bot.wait_for_round() is True
    bot.start_round()
    assert bot.mouse.clicks == [bot.cfg.start_button.as_tuple()]
    assert bot.mouse.releases == 0, "the cursor stays put until the round ends"


def test_stop_flag_breaks_out_of_waiting():
    bot = make_bot([], ui=ScriptedUi(ready_after=10_000))
    bot.stop()
    assert bot.wait_for_round() is False


def test_cursor_is_returned_once_the_round_is_over():
    bot = make_bot([], ui=ScriptedUi(over_after=2), min_round_seconds=0)
    bot.capture = ScriptedScreen([build_frame(bot.cfg, {(0, 0)}, set())])
    bot.play_round()
    assert bot.mouse.releases == 1


def test_cooldown_is_a_short_settle_with_a_banner():
    bot = make_bot([], cooldown_seconds=300, post_round_settle=0.05)
    started = time.monotonic()
    assert bot.cooldown() is True
    assert time.monotonic() - started < 1.0


def test_cooldown_falls_back_to_the_fixed_timer_without_a_banner():
    ui = ScriptedUi()
    ui.has_ready_landmark = lambda: False
    bot = make_bot([], ui=ui, cooldown_seconds=1, post_round_settle=0.05)
    started = time.monotonic()
    assert bot.cooldown() is True
    assert time.monotonic() - started >= 0.9


def test_stop_during_the_settle_is_honoured():
    bot = make_bot([], post_round_settle=30)
    bot.stop()
    assert bot.cooldown() is False


def test_preflight_refuses_a_board_reading_config():
    bot = make_bot([])
    bot.cfg.grid.cell = Point(200, 200)
    bot.detector = GridDetector(bot.cfg, TemplatePack())
    board = build_frame(bot.cfg, set(), set())
    board[:] = (74, 149, 208)  # entirely potato-coloured
    bot.capture = ScriptedScreen([board])
    assert bot.preflight() is False
    assert bot.preflight(force=True) is True


def test_preflight_passes_a_sane_config():
    bot = make_bot([])
    bot.capture = ScriptedScreen([build_frame(bot.cfg, {(0, 0)}, set())])
    assert bot.preflight() is True


def test_a_covered_game_stops_the_clicking_without_ending_the_round():
    ui = ScriptedUi()
    ui.covered = True
    bot = make_bot([], ui=ui, idle_end_seconds=1.5, max_game_seconds=0.6)
    bot.capture = ScriptedScreen([build_frame(bot.cfg, {(0, 0), (1, 2)}, set())])
    assert bot.play_round() == "timeout"
    assert bot.mouse.clicks == []


def test_a_round_cannot_end_during_its_opening_animation():
    ui = ScriptedUi(over_after=0)  # claims "over" from the first frame
    bot = make_bot([], ui=ui, min_round_seconds=0.4)
    bot.capture = ScriptedScreen([build_frame(bot.cfg, {(0, 0)}, set())])
    started = time.monotonic()
    assert bot.play_round() == "banner"
    assert time.monotonic() - started >= 0.4
    assert bot.mouse.clicks


def test_one_stray_reading_does_not_end_a_round():
    class Blip(ScriptedUi):
        def game_over(self):
            self.calls_over += 1
            return self.calls_over == 3

    bot = make_bot([], ui=Blip(), min_round_seconds=0, idle_end_seconds=0.8)
    bot.capture = ScriptedScreen([build_frame(bot.cfg, set(), set())])
    assert bot.play_round() == "idle"


def test_one_stray_reading_does_not_start_a_round():
    class Blip(ScriptedUi):
        def ready(self):
            self.calls_ready += 1
            return self.calls_ready % 2 == 1  # never twice in a row

    bot = make_bot([], ui=Blip(), idle_poll_interval=0.01)
    threading.Timer(1.0, bot.stop).start()
    assert bot.wait_for_round() is False


def test_session_report_survives_an_empty_session():
    text = make_bot([]).stats.report()
    assert "SESSION REPORT" in text and "Games played .......... 0" in text
