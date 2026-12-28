"""The bot loop: wait for a round, whack, settle, repeat. ESC stops, F8 pauses."""

from __future__ import annotations

import logging
import time

from .align import follow_game_window
from .capture import ScreenCapture, game_window_area
from .config import Config
from .detect import BAD, GridDetector, UiDetector
from .input import Hotkeys, Mouse, interruptible_sleep
from .stats import SessionStats
from .templates import TemplatePack

log = logging.getLogger(__name__)


class Bot:
    def __init__(self, cfg: Config, dry_run: bool = False, force: bool = False) -> None:
        self.cfg = cfg
        self.dry_run = dry_run or cfg.click.move_only
        self.force = force
        self.capture = ScreenCapture()
        self.pack = TemplatePack.load(cfg.detection.template_pack)
        self.detector = GridDetector(cfg, self.pack)
        self.ui = UiDetector(cfg, self.pack, self.capture)
        self.mouse = Mouse(
            restore=cfg.click.restore_cursor,
            move_delay_ms=cfg.click.move_delay_ms,
            hold_ms=cfg.click.hold_ms,
        )
        self.keys = Hotkeys(("esc", "f8"))
        self.locate_window = lambda: game_window_area(cfg.window_title)
        self.stats = SessionStats()
        self.paused = False
        self._stop = False

    # -- control ------------------------------------------------------------ #

    def should_stop(self) -> bool:
        """Poll the hotkeys; ESC stops, F8 toggles pause."""
        if self._stop:
            return True
        if self.keys.pressed("esc"):
            log.info("ESC pressed - stopping")
            self._stop = True
            return True
        if self.keys.pressed("f8"):
            self.paused = not self.paused
            log.info("%s (F8)", "Paused" if self.paused else "Resumed")
        return False

    def stop(self) -> None:
        self._stop = True

    # -- guards ------------------------------------------------------------- #

    def _playfield_label(self) -> str:
        if self.detector.playfield_method() == "reference":
            return "playfield match"
        return "cells holding a bowl"

    def follow_window(self) -> str | None:
        """Line the setup up with the game window. Returns why it can't yet.

        A window that isn't found or is minimised is left to game_visible().
        """
        return follow_game_window(self.cfg, self.locate_window(), self.capture.grab)

    def preflight(self, force: bool = False) -> bool:
        """Refuse to start on the wrong screen or with a box that reads the board."""
        grid = self.cfg.grid
        problem = self.follow_window()
        if problem is not None:
            log.error("Can't line up with the game: %s.", problem)
            return force
        frame = self.capture.grab(self.cfg.play_area)

        if not self.detector.on_playfield(frame):
            log.error("The game is not showing the Whack-A-Potato screen (%s %.0f%%). "
                      "Open the minigame first.",
                      self._playfield_label(), self.detector.playfield_score(frame) * 100)
            return force

        if self.cfg.window is None:
            # A config from before window following: the screen check just
            # passed, so the coordinates fit the window where it is now.
            area = self.locate_window()
            if area is not None:
                self.cfg.window = area
                log.info("Following the game window from here on; run setup once to keep "
                         "that across sessions")

        scan = self.detector.scan(frame)
        firing = len(scan.hits) + sum(1 for c in scan.cells if c.label == BAD)
        total = max(1, len(scan.cells))
        if firing < total * 0.6:
            return True

        log.error("%d of %d cells report a potato before the round has started.", firing, total)
        log.error("The search box is %dx%d against a %dx%d spacing (%.0f%% x %.0f%%) and is "
                  "probably reading the wooden board.",
                  grid.cell.x, grid.cell.y, grid.pitch.x, grid.pitch.y,
                  grid.cell.x / max(1, grid.pitch.x) * 100,
                  grid.cell.y / max(1, grid.pitch.y) * 100)
        log.error("Re-run 'python run.py setup' and shrink it until 'cells firing' reads 0.")
        if force:
            log.warning("--force given, playing anyway.")
            return True
        log.error("Refusing to play. Use --force to override.")
        return False

    def blocked_reason(self) -> str | None:
        """Why the bot must not act right now, or None if it may."""
        problem = self.follow_window()
        if problem is not None:
            return problem
        if not self.ui.game_visible():
            return "the game is covered by another window"
        frame = self.capture.grab(self.cfg.play_area)
        if not self.detector.on_playfield(frame):
            return (f"the game is not on the Whack-A-Potato screen "
                    f"({self._playfield_label()} {self.detector.playfield_score(frame):.0%})")
        return None

    # -- states ------------------------------------------------------------- #

    def wait_for_round(self) -> bool:
        """Block until the banner says a round can start. False if stopped."""
        log.info("Watching for the round to become available - ESC to stop, F8 to pause")
        started = time.monotonic()
        last_blocked: str | None = None
        ready_streak = 0
        while not self.should_stop():
            if self.paused:
                if not interruptible_sleep(0.2, self.should_stop):
                    return False
                started += 0.2
                continue

            blocked = self.blocked_reason()
            if blocked is None and self.ui.ready():
                ready_streak += 1
                if ready_streak >= max(1, self.cfg.timing.confirm_readings):
                    print(" " * 64, end="\r")
                    waited = time.monotonic() - started
                    if waited > 5:
                        log.info("Ready after %d:%02d", int(waited) // 60, int(waited) % 60)
                    return True
            else:
                ready_streak = 0

            waited = int(time.monotonic() - started)
            if blocked is not None:
                if blocked != last_blocked:
                    last_blocked = blocked
                    print(" " * 64, end="\r")
                    log.warning("Waiting - %s", blocked)
                print(f"  paused: {blocked[:52]}   ", end="\r", flush=True)
            else:
                if last_blocked is not None:
                    last_blocked = None
                    print(" " * 64, end="\r")
                    log.info("Back on the Whack-A-Potato screen")
                print(f"  waiting {waited // 60:02d}:{waited % 60:02d}"
                      f"   banner ink {self.ui.last_ready_ink * 100:.2f}%   ",
                      end="\r", flush=True)
            if not interruptible_sleep(self.cfg.timing.idle_poll_interval, self.should_stop):
                return False
        return False

    def start_round(self) -> None:
        x, y = self.cfg.start_button.as_tuple()
        log.info("Round %d - clicking START at (%d, %d)", self.stats.games_played + 1, x, y)
        if not self.dry_run:
            self.mouse.click(x, y)  # cursor is restored at the end of the round
        interruptible_sleep(self.cfg.timing.post_start_delay, self.should_stop)

    def play_round(self) -> str:
        """Whack until the round ends. Returns why it ended."""
        cfg = self.cfg
        timing = cfg.timing
        area = cfg.play_area
        frame_budget = 1.0 / max(1, timing.scan_fps)
        cooldown = timing.cell_cooldown_ms / 1000.0

        round_start = time.monotonic()
        last_click = round_start
        next_ui_check = round_start + timing.ui_check_interval
        cell_ready = [0.0] * (cfg.grid.rows * cfg.grid.cols)
        clicks = 0
        blocked_by: str | None = None
        over_streak = 0
        ended_by = "unknown"

        log.info("Playing - scanning %dx%d cells in a %dx%d px area",
                 cfg.grid.rows, cfg.grid.cols, area.w, area.h)

        while True:
            frame_start = time.monotonic()

            if self.should_stop():
                ended_by = "stopped"
                break
            if self.paused:
                interruptible_sleep(0.2, self.should_stop)
                continue

            elapsed = frame_start - round_start
            if elapsed > timing.max_game_seconds:
                ended_by = "timeout"
                break
            if frame_start - last_click > timing.idle_end_seconds:
                ended_by = "idle"
                break

            if frame_start >= next_ui_check:
                next_ui_check = frame_start + timing.ui_check_interval
                blocked = self.blocked_reason()
                if blocked is not None:
                    if blocked != blocked_by:
                        blocked_by = blocked
                        log.warning("Holding fire - %s", blocked)
                    interruptible_sleep(0.3, self.should_stop)
                    last_click = time.monotonic()  # being blocked is not being idle
                    continue
                area = cfg.play_area  # the game window may have moved
                if blocked_by:
                    blocked_by = None
                    over_streak = 0
                    log.info("Playfield is back - resuming")

                # The opening animation can make the banner look finished.
                if elapsed < timing.min_round_seconds:
                    over_streak = 0
                elif self.ui.game_over():
                    over_streak += 1
                    if over_streak >= max(1, timing.confirm_readings):
                        ended_by = "banner"
                        break
                else:
                    over_streak = 0

            frame = self.capture.grab(area)
            scan = self.detector.scan(frame)
            self.stats.add_frame(time.monotonic() - frame_start)

            clicked_any = False
            for cell in scan.cells:
                if frame_start < cell_ready[cell.index]:
                    continue
                # A potato stays up for several frames; the per-cell cooldown
                # means one click (or one "avoided" count) per potato.
                if cell.label == BAD:
                    cell_ready[cell.index] = frame_start + cooldown
                    self.stats.misses += 1
                elif cell.hit:
                    cell_ready[cell.index] = frame_start + cooldown
                    if not self.dry_run:
                        self.mouse.click(*cell.point)
                    clicks += 1
                    clicked_any = True
                    last_click = time.monotonic()

            if clicked_any and clicks % 25 == 0:
                log.info("  %d whacks", clicks)

            slack = frame_budget - (time.monotonic() - frame_start)
            if slack > 0:
                time.sleep(slack)

        self.mouse.release()
        duration = time.monotonic() - round_start
        self.stats.add_game(clicks, duration, ended_by)
        if self.mouse.rejected:
            log.error("Windows refused %d click(s). If the game runs as administrator, this "
                      "bot must too - see 'python run.py clicktest'.", self.mouse.rejected)
        log.info("Round over (%s) - %d whacks in %.1fs", ended_by, clicks, duration)
        return ended_by

    def cooldown(self) -> bool:
        """Wait between rounds. False if stopped.

        With a banner region this is only a short settle; :meth:`wait_for_round`
        then watches the banner, so the real cooldown length doesn't matter.
        """
        timing = self.cfg.timing
        if self.ui.has_ready_landmark():
            log.info("Round over - settling for %.0fs, then watching for the banner",
                     timing.post_round_settle)
            return interruptible_sleep(timing.post_round_settle, self.should_stop)

        total = timing.cooldown_seconds
        if total <= 0:
            return True
        log.info("Cooling down for %d:%02d - ESC to stop, F8 to pause", total // 60, total % 60)
        deadline = time.monotonic() + total
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                print(" " * 40, end="\r")
                return True
            if self.should_stop():
                return False
            if self.paused:
                deadline += 0.25
            mins, secs = divmod(int(remaining), 60)
            print(f"  next round in {mins:02d}:{secs:02d}   ", end="\r", flush=True)
            time.sleep(0.25)

    # -- main --------------------------------------------------------------- #

    def run(self) -> SessionStats:
        log.info("FAPI-WHACK started - ESC stops, F8 pauses")
        log.info("Capture backend: %s", self.capture.backend)
        if self.dry_run:
            log.warning("DRY RUN - detection runs but no clicks are sent")
        try:
            if not self.preflight(self.force or self.dry_run):
                return self.stats
            while not self.should_stop():
                if not self.wait_for_round():
                    break
                self.start_round()
                if self.play_round() == "stopped":
                    break
                if not self.cooldown():
                    break
        except KeyboardInterrupt:
            log.info("Interrupted")
        finally:
            self.mouse.release()
            self.capture.close()
        return self.stats
