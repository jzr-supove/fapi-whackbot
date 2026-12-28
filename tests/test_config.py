"""Config geometry, persistence, migration and the capture contract."""

import json
import tempfile
from pathlib import Path

import pytest

from fapiwhack import winapi
from fapiwhack.capture import Region, ScreenCapture
from fapiwhack.config import Config, Point, load, migrate_legacy

LEGACY = {
    "sceneScreenshotCornerX": 1000,
    "sceneScreenshotCornerY": 200,
    "sceneScreenshotWidth": 900,
    "sceneScreenshotHeight": 800,
    "leftBorderToToilet": 80,
    "topBorderToToilet": 150,
    "toiletToToiletX": 170,
    "toiletToToiletY": 260,
    "gameAvailableDetectionX": 1500,
    "gameAvailableDetectionY": 120,
    "gameOverDetectionX": 1600,
    "gameOverDetectionY": 90,
    "startButtonX": 1450,
    "startButtonY": 1100,
}


def test_region_geometry():
    r = Region.from_points(30, 10, 10, 40)  # reversed corners
    assert (r.x, r.y, r.w, r.h) == (10, 10, 20, 30)
    assert r.center == (20, 25)
    assert r.contains(10, 10) and not r.contains(30, 40)

    union = Region(0, 0, 10, 10).union(Region(20, 5, 10, 10))
    assert (union.w, union.h) == (30, 15)
    assert Region.centered(100, 100, 40, 20).x == 80


def test_grid_geometry_and_bounds():
    cfg = Config()
    cfg.grid.origin = Point(500, 400)
    cfg.grid.pitch = Point(100, 150)
    cfg.grid.cell = Point(60, 50)

    assert cfg.grid.cell_center(0, 0) == (500, 400)
    assert cfg.grid.cell_center(2, 4) == (900, 700)
    assert len(list(cfg.grid.cells())) == 15

    bounds = cfg.grid.bounds(pad=0)
    assert (bounds.x, bounds.y, bounds.right, bounds.bottom) == (470, 375, 930, 725)
    assert cfg.play_area.to_dict() == cfg.grid.bounds().to_dict()


def test_clamp_cell_keeps_search_boxes_from_overlapping():
    cfg = Config()
    cfg.grid.pitch = Point(343, 285)
    cfg.grid.cell = Point(171, 114)
    cfg.grid.clamp_cell()
    assert (cfg.grid.cell.x, cfg.grid.cell.y) == (171, 114), "a box inside the pitch is kept"

    cfg.grid.pitch = Point(86, 142)
    cfg.grid.clamp_cell()
    assert (cfg.grid.cell.x, cfg.grid.cell.y) == (86, 114)


def test_clamp_cell_respects_a_floor():
    cfg = Config()
    cfg.grid.pitch = Point(4, 4)
    cfg.grid.cell = Point(100, 100)
    cfg.grid.clamp_cell(minimum=12)
    assert (cfg.grid.cell.x, cfg.grid.cell.y) == (12, 12)


def test_config_round_trips_through_json():
    cfg = migrate_legacy(LEGACY)
    cfg.detection.color_bad = [[40, 90, 90], [80, 255, 255]]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "config.json"
        cfg.save(path)
        again = load(path)
    assert again.to_dict() == cfg.to_dict()


def test_legacy_migration_places_the_grid_correctly():
    cfg = migrate_legacy(LEGACY)
    assert cfg.grid.cell_center(0, 0) == (1080, 350)
    assert cfg.grid.cell_center(1, 1) == (1080 + 170, 350 + 260)
    assert cfg.start_button.as_tuple() == (1450, 1100)
    assert cfg.region("ready").contains(1500, 120)
    assert cfg.grid.cell.x < cfg.grid.pitch.x and cfg.grid.cell.y < cfg.grid.pitch.y


def test_legacy_file_is_detected_by_shape_not_by_name():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "anything.json"
        path.write_text(json.dumps(LEGACY), encoding="utf-8")
        cfg = load(path)
    assert cfg.grid.cell_center(0, 0) == (1080, 350)


def test_unknown_keys_and_broken_json_fall_back_cleanly():
    with tempfile.TemporaryDirectory() as tmp:
        broken = Path(tmp) / "broken.json"
        broken.write_text("{not json", encoding="utf-8")
        assert load(broken).to_dict() == Config().to_dict()

        future = Path(tmp) / "future.json"
        future.write_text(json.dumps({
            "detection": {"strategy": "color", "brand_new": 1},
            "regions": {"ready": {"x": 1, "y": 2, "w": 3, "h": 4},
                        "game_over": {"x": 5, "y": 6, "w": 7, "h": 8}},
        }), encoding="utf-8")
        cfg = load(future)
    assert cfg.detection.strategy == "color"
    assert not hasattr(cfg.detection, "brand_new")
    assert list(cfg.regions) == ["ready"], "unused regions are dropped"


def test_stored_nulls_do_not_override_newer_defaults():
    """Old configs saved null for fields that now have real defaults."""
    old = {
        "grid": {"origin": {"x": 100, "y": 100}},
        "detection": {"game_over_ink_max": None, "color_bad": None, "ready_ink_min": 0.05},
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "old.json"
        path.write_text(json.dumps(old), encoding="utf-8")
        cfg = load(path)

    fresh = Config().detection
    assert cfg.detection.game_over_ink_max == fresh.game_over_ink_max
    assert cfg.detection.color_bad == fresh.color_bad
    assert cfg.detection.ready_ink_min == 0.05, "real stored values still win"


def _desktop_corner() -> tuple[int, int]:
    """Top-left of the virtual desktop; monitors can sit at negative coordinates."""
    vx, vy, vw, vh = winapi.virtual_screen()
    if vw <= 0 or vh <= 0:
        pytest.skip("needs a Windows desktop")
    return vx, vy


def test_grab_returns_the_requested_size_even_off_screen():
    """Off-desktop parts are padded, not cropped, so offsets stay valid."""
    vx, vy = _desktop_corner()
    with ScreenCapture() as capture:
        frame = capture.grab(Region(vx - 200, vy - 150, 400, 300))
    assert frame.shape == (300, 400, 3)
    assert frame[:150, :200].max() == 0


def test_is_offscreen_flags_a_bad_setup():
    vx, vy = _desktop_corner()
    with ScreenCapture() as capture:
        assert capture.is_offscreen(Region(vx - 50, vy - 50, 100, 100))
        assert not capture.is_offscreen(Region(vx + 10, vy + 10, 100, 100))
