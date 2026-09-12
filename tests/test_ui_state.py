"""Ready / playing / cooldown detection against the real game banner."""

from pathlib import Path

import cv2
import numpy as np

import fapiwhack.detect as detect
from fapiwhack.capture import Region
from fapiwhack.config import Config, Point
from fapiwhack.detect import UiDetector, ink_coverage, text_ink_coverage
from fapiwhack.templates import UI, Template, TemplatePack

FIXTURES = Path(__file__).resolve().parent / "fixtures"
BANNER = Region(0, 0, 682, 32)
INK = Config().detection.ink_hsv


def load(name: str) -> np.ndarray:
    img = cv2.imdecode(np.fromfile(str(FIXTURES / f"{name}.png"), np.uint8), cv2.IMREAD_COLOR)
    assert img is not None, f"missing fixture {name}"
    return img


def white(width: int = 682, height: int = 32) -> np.ndarray:
    return np.full((height, width, 3), 255, np.uint8)


class BannerScreen:
    """A screen that returns one banner image for any grab."""

    backend = "fixture"

    def __init__(self, banner: np.ndarray) -> None:
        self.banner = banner

    def grab(self, region):
        h, w = min(region.h, self.banner.shape[0]), min(region.w, self.banner.shape[1])
        frame = np.zeros((region.h, region.w, 3), np.uint8)
        frame[:h, :w] = self.banner[:h, :w]
        return frame

    def close(self):
        pass


def make_detector(banner: np.ndarray, pack: TemplatePack | None = None, **detection) -> UiDetector:
    cfg = Config()
    cfg.grid.origin = Point(300, 300)
    cfg.set_region("ready", BANNER)
    cfg.detection.verify_window = False  # the window check has its own tests
    for key, value in detection.items():
        setattr(cfg.detection, key, value)
    return UiDetector(cfg, pack or TemplatePack(), BannerScreen(banner))


# --------------------------------------------------------------------------- #

def test_banner_ink_separates_the_three_states():
    det = Config().detection
    ready = ink_coverage(load("banner_ready"), *INK)
    playing = ink_coverage(load("banner_playing"), *INK)
    cooldown = ink_coverage(load("banner_cooldown"), *INK)
    assert cooldown < det.game_over_ink_max < det.ready_ink_min < playing < ready


def test_ready_banner_reads_as_ready():
    assert make_detector(load("banner_ready")).ready() is True


def test_cooldown_banner_does_not_read_as_ready():
    assert make_detector(load("banner_cooldown")).ready() is False


def test_the_banner_also_tells_when_the_round_is_over():
    for state, over in (("banner_playing", False), ("banner_ready", False),
                        ("banner_cooldown", True)):
        assert make_detector(load(state)).game_over() is over, state


def test_a_border_line_in_the_box_does_not_fake_a_ready_round():
    """A box placed a pixel too high catches the banner's separator line."""
    banner = load("banner_cooldown_border_line")
    assert ink_coverage(banner, *INK) > 0.03, "the fixture must contain the line"
    assert abs(text_ink_coverage(banner, *INK)
               - text_ink_coverage(load("banner_cooldown"), *INK)) < 0.002

    detector = make_detector(banner)
    assert detector.ready() is False
    assert detector.game_over() is True


def test_solid_row_trimming_leaves_real_text_alone():
    for state in ("banner_ready", "banner_playing", "banner_cooldown"):
        banner = load(state)
        assert abs(ink_coverage(banner, *INK) - text_ink_coverage(banner, *INK)) < 1e-9, state


def test_ink_reading_survives_the_countdown_changing():
    banner = load("banner_cooldown")
    base = ink_coverage(banner, *INK)
    for shift in (-40, 25, 60):
        altered = banner.copy()
        altered[:, 300:390] = np.roll(altered[:, 300:390], shift, axis=1)
        assert abs(ink_coverage(altered, *INK) - base) < 0.01


def test_a_white_screen_does_not_read_as_ready():
    assert text_ink_coverage(white(), *INK) == 0.0
    assert make_detector(white()).ready() is False


def test_a_bright_region_over_the_band_is_rejected():
    banner = white()
    banner[::7, :] = 0  # textured, so nothing is trimmed as a solid line
    banner[:, ::7] = 0
    assert text_ink_coverage(banner, *INK) > Config().detection.ready_ink_max
    assert make_detector(banner).ready() is False
    assert make_detector(banner, ready_ink_max=1.0).ready() is True


def test_the_ready_band_admits_the_real_banner():
    det = Config().detection
    assert det.ready_ink_min < text_ink_coverage(load("banner_ready"), *INK) < det.ready_ink_max


def test_a_captured_ready_template_is_used_when_present():
    ready = load("banner_ready")
    pack = TemplatePack()
    pack.ui["ready"] = Template("ready", UI, np.ascontiguousarray(ready[4:28, 60:400]), None)

    assert make_detector(ready, pack).ready() is True
    cooling = make_detector(load("banner_cooldown"), pack)
    assert cooling.ready() is False
    assert cooling.last_ready_score < Config().detection.ready_threshold


def test_no_banner_region_starts_rounds_blind():
    cfg = Config()
    cfg.detection.verify_window = False
    detector = UiDetector(cfg, TemplatePack(), BannerScreen(load("banner_ready")))
    assert detector.has_ready_landmark() is False
    assert detector.ready() is True
    assert detector.game_over() is False


def test_a_covered_game_is_never_ready(monkeypatch):
    class FakeWin:
        IS_WINDOWS = True
        found = 4321
        owner = 4321

        @staticmethod
        def find_window(title):
            return FakeWin.found

        @staticmethod
        def window_at(x, y):
            return FakeWin.owner

    monkeypatch.setattr(detect, "winapi", FakeWin)
    detector = make_detector(load("banner_ready"), verify_window=True)

    assert detector.game_visible() and detector.ready()

    FakeWin.owner = 9999  # another window is in front
    assert not detector.game_visible() and not detector.ready()

    FakeWin.owner, FakeWin.found = 4321, 0  # the game is not running
    assert not detector.game_visible() and not detector.ready()


def test_the_window_check_can_be_turned_off():
    detector = make_detector(load("banner_ready"), verify_window=False)
    detector.cfg.window_title = "no such window anywhere"
    assert detector.game_visible() is True
