"""Configuration schema, persistence, and import of whack-a-potato-bot setups."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from .capture import Region
from .paths import CONFIG_FILE

log = logging.getLogger(__name__)

CONFIG_VERSION = 1

# Region names the bot reads. Anything else in a saved file is dropped on load.
KNOWN_REGIONS = ("ready",)


@dataclass
class Point:
    x: int = 0
    y: int = 0

    def as_tuple(self) -> tuple[int, int]:
        return (int(self.x), int(self.y))


@dataclass
class Grid:
    """The toilet grid: the first cell's centre, the spacing, and the search box size."""

    rows: int = 3
    cols: int = 5
    origin: Point = field(default_factory=Point)
    pitch: Point = field(default_factory=lambda: Point(178, 290))
    cell: Point = field(default_factory=lambda: Point(120, 150))

    def clamp_cell(self, minimum: int = 12) -> None:
        """Keep the search box no larger than the toilet spacing."""
        self.cell = Point(
            max(minimum, min(self.cell.x, self.pitch.x)),
            max(minimum, min(self.cell.y, self.pitch.y)),
        )

    def cell_center(self, row: int, col: int) -> tuple[int, int]:
        return (
            int(self.origin.x + col * self.pitch.x),
            int(self.origin.y + row * self.pitch.y),
        )

    def cell_region(self, row: int, col: int) -> Region:
        cx, cy = self.cell_center(row, col)
        return Region.centered(cx, cy, self.cell.x, self.cell.y)

    def cells(self):
        """Yield (index, row, col, Region) for every cell in reading order."""
        i = 0
        for row in range(self.rows):
            for col in range(self.cols):
                yield i, row, col, self.cell_region(row, col)
                i += 1

    def bounds(self, pad: int = 4) -> Region:
        """Smallest rectangle covering every search box - the per-frame grab."""
        regions = [r for _, _, _, r in self.cells()]
        box = regions[0]
        for r in regions[1:]:
            box = box.union(r)
        return box.expanded(pad)


@dataclass
class Detection:
    # How a cell is judged:
    #   color    - HSV masks only
    #   template - template matching only (needs templates from 'run.py grab')
    #   hybrid   - colour decides; captured templates can veto (bad) or also be
    #              required (require_template)
    strategy: str = "hybrid"
    template_pack: str = "user"
    require_template: bool = False
    good_threshold: float = 0.75
    bad_threshold: float = 0.70

    # HSV ranges (OpenCV scale: H 0-179, S/V 0-255), measured on real frames.
    # The wooden board also falls inside color_good, so the search box must stay
    # inside the dark bowl - roughly 74% of the column and 48% of the row pitch.
    color_good: list[list[int]] = field(
        default_factory=lambda: [[10, 110, 150], [32, 255, 255]]
    )
    color_bad: list[list[int]] | None = field(
        default_factory=lambda: [[33, 120, 90], [55, 255, 255]]
    )
    min_pixels: int = 20

    # The banner above the playfield tells the game state. Measured white-text
    # coverage: ~6.3% ready, ~4.8-5.5% playing, ~0.9% on cooldown.
    #   ready_method: "auto" (template if templates/user has ui_ready.png, else ink),
    #                 "ink" or "template"
    ready_method: str = "auto"
    ink_hsv: list[list[int]] = field(
        default_factory=lambda: [[0, 0, 190], [179, 60, 255]]
    )
    ready_ink_min: float = 0.03
    ready_ink_max: float = 0.20  # far above the banner's own ink - not the banner
    ready_threshold: float = 0.72
    game_over_ink_max: float = 0.029

    # Guards against acting on the wrong thing.
    verify_window: bool = True       # the game's window must own the pixels
    require_playfield: bool = True   # and must be showing the minigame
    playfield_match_min: float = 0.50
    playfield_min_bowls: float = 0.5


@dataclass
class Timing:
    scan_fps: int = 120
    cell_cooldown_ms: int = 220
    ui_check_interval: float = 0.35
    max_game_seconds: int = 120
    idle_end_seconds: float = 15.0
    min_round_seconds: float = 5.0   # ignore "round over" during the opening animation
    confirm_readings: int = 2        # landmark readings must agree this many times
    cooldown_seconds: int = 300      # fixed wait, only used without a banner region
    post_round_settle: float = 10.0
    post_start_delay: float = 2.0
    idle_poll_interval: float = 1.0


@dataclass
class Click:
    move_delay_ms: int = 8    # pointer settles before the button goes down
    hold_ms: int = 30         # how long the button stays down
    restore_cursor: bool = True
    move_only: bool = False   # dry run: detect but never press


@dataclass
class Config:
    version: int = CONFIG_VERSION
    window_title: str = "Farmer Against Potatoes"
    # The game window's client area when the coordinates below were placed.
    # When the window moves, every coordinate moves with it.
    window: Region | None = None
    grid: Grid = field(default_factory=Grid)
    regions: dict[str, Region] = field(default_factory=dict)
    start_button: Point = field(default_factory=Point)
    detection: Detection = field(default_factory=Detection)
    timing: Timing = field(default_factory=Timing)
    click: Click = field(default_factory=Click)

    def region(self, name: str) -> Region | None:
        return self.regions.get(name)

    def set_region(self, name: str, region: Region) -> None:
        self.regions[name] = region

    @property
    def play_area(self) -> Region:
        """The rectangle grabbed once per frame during play."""
        return self.grid.bounds()

    def translate(self, dx: int, dy: int) -> None:
        """Move every screen coordinate by (dx, dy)."""
        self.grid.origin = Point(self.grid.origin.x + dx, self.grid.origin.y + dy)
        self.start_button = Point(self.start_button.x + dx, self.start_button.y + dy)
        self.regions = {
            name: Region(r.x + dx, r.y + dy, r.w, r.h) for name, r in self.regions.items()
        }
        if self.window is not None:
            w = self.window
            self.window = Region(w.x + dx, w.y + dy, w.w, w.h)

    def follow_window(self, area: Region) -> str | None:
        """Move the coordinates to where the game window is now.

        Returns why they can't follow (the window changed size, so the game
        has likely rescaled), or None. Without a recorded window, nothing moves.
        """
        if self.window is None:
            return None
        old = self.window
        if (area.w, area.h) != (old.w, old.h):
            return (f"the game window is {area.w}x{area.h} but was set up at "
                    f"{old.w}x{old.h} - restore its size or re-run setup")
        dx, dy = area.x - old.x, area.y - old.y
        if dx or dy:
            self.translate(dx, dy)
            log.info("Game window moved by (%+d, %+d) - following it", dx, dy)
        return None

    def fit_grid(self, area: Region, origin: tuple[float, float],
                 pitch: tuple[float, float]) -> None:
        """Rescale the setup around the grid as the game draws it at a new size.

        ``origin`` and ``pitch`` are where the first bowl now is on screen and
        the new spacing; everything else keeps its place relative to the grid.
        """
        grid = self.grid
        sx, sy = pitch[0] / max(1, grid.pitch.x), pitch[1] / max(1, grid.pitch.y)
        ox, oy = grid.origin.x, grid.origin.y

        def place(x: float, y: float) -> tuple[int, int]:
            return round(origin[0] + (x - ox) * sx), round(origin[1] + (y - oy) * sy)

        self.start_button = Point(*place(self.start_button.x, self.start_button.y))
        self.regions = {
            name: Region(*place(r.x, r.y), round(r.w * sx), round(r.h * sy))
            for name, r in self.regions.items()
        }
        grid.cell = Point(round(grid.cell.x * sx), round(grid.cell.y * sy))
        grid.origin = Point(round(origin[0]), round(origin[1]))
        grid.pitch = Point(round(pitch[0]), round(pitch[1]))
        self.window = Region(area.x, area.y, area.w, area.h)

    def is_configured(self) -> bool:
        return bool(self.grid.origin.x or self.grid.origin.y) and bool(
            self.start_button.x or self.start_button.y
        )

    def to_dict(self) -> dict:
        d = asdict(self)
        d["regions"] = {k: v.to_dict() for k, v in self.regions.items()}
        d["window"] = self.window.to_dict() if self.window is not None else None
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Config":
        def usable(section, values: dict) -> dict:
            # Drop unknown keys, and stored nulls where the field now has a real default.
            fresh = section()
            return {
                key: value
                for key, value in values.items()
                if key in section.__dataclass_fields__
                and not (value is None and getattr(fresh, key) is not None)
            }

        def point(value, default: Point | None = None) -> Point:
            if not isinstance(value, dict):
                return default if default is not None else Point()
            return Point(int(value.get("x", 0)), int(value.get("y", 0)))

        base = cls()
        grid_d = d.get("grid", {})
        grid = Grid(
            rows=int(grid_d.get("rows", base.grid.rows)),
            cols=int(grid_d.get("cols", base.grid.cols)),
            origin=point(grid_d.get("origin")),
            pitch=point(grid_d.get("pitch"), base.grid.pitch),
            cell=point(grid_d.get("cell"), base.grid.cell),
        )

        return cls(
            version=int(d.get("version", CONFIG_VERSION)),
            window_title=str(d.get("window_title", cls.window_title)),
            window=Region.from_dict(d["window"]) if isinstance(d.get("window"), dict) else None,
            grid=grid,
            regions={
                k: Region.from_dict(v)
                for k, v in d.get("regions", {}).items()
                if k in KNOWN_REGIONS
            },
            start_button=point(d.get("start_button")),
            detection=replace(Detection(), **usable(Detection, d.get("detection", {}))),
            timing=replace(Timing(), **usable(Timing, d.get("timing", {}))),
            click=replace(Click(), **usable(Click, d.get("click", {}))),
        )

    def save(self, path: Path | None = None) -> Path:
        path = Path(path or CONFIG_FILE)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")
        tmp.replace(path)
        log.info("Saved configuration to %s", path)
        return path


# --------------------------------------------------------------------------- #
# Loading and migration
# --------------------------------------------------------------------------- #

_LEGACY_KEYS = {"sceneScreenshotCornerX", "leftBorderToToilet", "toiletToToiletX"}


def migrate_legacy(d: dict) -> Config:
    """Convert a whack-a-potato-bot ``coordinates.json`` into a Config."""
    cfg = Config()
    corner_x = int(d.get("sceneScreenshotCornerX", 0))
    corner_y = int(d.get("sceneScreenshotCornerY", 0))
    cfg.grid.origin = Point(
        corner_x + int(d.get("leftBorderToToilet", 0)),
        corner_y + int(d.get("topBorderToToilet", 0)),
    )
    cfg.grid.pitch = Point(
        int(d.get("toiletToToiletX", 178)), int(d.get("toiletToToiletY", 290))
    )
    cfg.grid.cell = Point(
        max(16, int(cfg.grid.pitch.x * 0.5)), max(16, int(cfg.grid.pitch.y * 0.4))
    )
    cfg.start_button = Point(int(d.get("startButtonX", 0)), int(d.get("startButtonY", 0)))

    ready_x = int(d.get("gameAvailableDetectionX", d.get("startScreenshotCornerX", 0)))
    ready_y = int(d.get("gameAvailableDetectionY", d.get("startScreenshotCornerY", 0)))
    cfg.set_region("ready", Region.centered(ready_x, ready_y, 220, 90))

    log.info("Migrated legacy coordinates.json layout")
    return cfg


def load(path: Path | None = None) -> Config:
    """Load the config, migrating the legacy format, falling back to defaults."""
    path = Path(path or CONFIG_FILE)
    if not path.exists():
        log.info("No config at %s - using defaults (run the setup first)", path)
        return Config()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        log.warning("Could not read %s (%s) - using defaults", path, exc)
        return Config()
    if _LEGACY_KEYS & set(data):
        return migrate_legacy(data)
    return Config.from_dict(data)


def load_or_import(path: Path | None = None, legacy: Path | None = None) -> Config:
    """Load ``config.json``, or import a neighbouring legacy setup if absent."""
    path = Path(path or CONFIG_FILE)
    if path.exists():
        return load(path)
    if legacy is not None and Path(legacy).exists():
        cfg = load(legacy)
        log.info("Imported settings from %s", legacy)
        return cfg
    return Config()
