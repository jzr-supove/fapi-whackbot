#!/usr/bin/env python
"""FAPI-WHACK entry point. Run with no arguments for a menu, or see ``--help``."""

from __future__ import annotations

import argparse
import logging
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fapiwhack import APP_NAME, __version__, config  # noqa: E402
from fapiwhack.paths import CONFIG_FILE, ROOT, ensure_dirs  # noqa: E402
from fapiwhack.winapi import enable_dpi_awareness  # noqa: E402

# A whack-a-potato-bot checkout next to this one is imported on first run.
LEGACY_CONFIG = ROOT.parent / "whack-a-potato-bot" / "coordinates.json"

NOT_CONFIGURED = "No configuration yet - run 'python run.py setup' first."


def load_config() -> config.Config:
    """The saved setup, moved to wherever the game window is now."""
    from fapiwhack.align import follow_game_window
    from fapiwhack.capture import ScreenCapture, game_window_area

    cfg = config.load_or_import(CONFIG_FILE, LEGACY_CONFIG)
    if cfg.is_configured():
        with ScreenCapture() as capture:
            problem = follow_game_window(cfg, game_window_area(cfg.window_title), capture.grab)
        if problem:
            print(f"Note: {problem}.")
    return cfg


def countdown(seconds: float) -> None:
    for remaining in range(int(seconds), 0, -1):
        print(f"  {remaining}...", end="\r", flush=True)
        time.sleep(1)
    print(" " * 20, end="\r")


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #

def cmd_setup(args) -> int:
    from fapiwhack.ui import setup

    saved = setup.main(load_config(), delay=args.delay)
    if saved:
        print("\nSetup saved. Next: 'python run.py tune' to check what the detector sees.")
    return 0 if saved else 1


def cmd_tune(args) -> int:
    from fapiwhack.ui import tuner

    cfg = load_config()
    if not cfg.is_configured():
        print(NOT_CONFIGURED)
        return 1
    tuner.main(cfg)
    return 0


def cmd_grab(args) -> int:
    from fapiwhack.ui import grab

    grab.main(load_config(), delay=args.delay)
    return 0


def cmd_verify(args) -> int:
    from fapiwhack import verify

    cfg = load_config()
    if not cfg.is_configured():
        print(NOT_CONFIGURED)
        return 1
    verify.run(cfg, delay=args.delay)
    return 0


def cmd_play(args) -> int:
    from fapiwhack.bot import Bot

    cfg = load_config()
    if not cfg.is_configured():
        print(NOT_CONFIGURED)
        return 1
    if args.fps is not None:
        cfg.timing.scan_fps = args.fps

    bot = Bot(cfg, dry_run=args.dry_run, force=args.force)
    if os.environ.get("FAPIWHACK_STOP_ON_EOF"):
        # The window launcher asks for a clean stop by closing our stdin.
        threading.Thread(target=lambda: (sys.stdin.read(), bot.stop()), daemon=True).start()
    stats = bot.run()
    print()
    print(stats.report())
    return 0


def cmd_reference(args) -> int:
    """Record the empty playfield, used to recognise the minigame screen."""
    from fapiwhack.capture import ScreenCapture, focus_game
    from fapiwhack.detect import GridDetector, save_playfield_reference
    from fapiwhack.templates import TemplatePack

    cfg = load_config()
    if not cfg.is_configured():
        print(NOT_CONFIGURED)
        return 1

    print("Open the Whack-A-Potato screen - best taken with no potatoes up.")
    if not focus_game(cfg.window_title) and args.delay > 0:
        countdown(args.delay)

    with ScreenCapture() as capture:
        frame = capture.grab(cfg.play_area)

    bowls = GridDetector(cfg, TemplatePack()).bowl_score(frame)
    if bowls < 0.5 and not args.force:
        print(f"That does not look like the toilet board - only {bowls:.0%} of cells hold a")
        print("dark bowl. Open the minigame and try again, or pass --force.")
        return 1

    print(f"Saved {save_playfield_reference(frame)}")
    return 0


def cmd_clicktest(args) -> int:
    """Send real clicks at the START button and report whether Windows accepted them."""
    from fapiwhack import winapi
    from fapiwhack.input import Mouse

    cfg = load_config()
    x, y = cfg.start_button.as_tuple()
    if not (x or y):
        print(NOT_CONFIGURED)
        return 1

    print(f"{APP_NAME} click test")
    print(f"  running elevated  : {winapi.is_process_elevated()}")
    print(f"  target            : START button at ({x}, {y})")
    print(f"  move delay / hold : {cfg.click.move_delay_ms} ms / {cfg.click.hold_ms} ms")
    print("\nBring the game to the front. Clicking in 4 seconds.")
    countdown(4)

    focused = winapi.foreground_window_title().encode("ascii", "replace").decode()
    print(f"  focused window    : {focused!r}")

    mouse = Mouse(restore=False, move_delay_ms=cfg.click.move_delay_ms,
                  hold_ms=cfg.click.hold_ms)
    for i in range(3):
        ok = mouse.click(x, y)
        print(f"  click {i + 1}: {'accepted' if ok else 'REFUSED BY WINDOWS'}")
        time.sleep(0.6)

    print()
    if mouse.rejected:
        print("Windows refused the input. If the game runs as administrator, run this")
        print("terminal as administrator too (or the game without).")
    else:
        print("Windows accepted every click. If the game still did not react:")
        print(f"  - check the cursor ends up on START at ({x}, {y})")
        print("  - raise click.hold_ms (try 60) and click.move_delay_ms (try 20) in config.json")
        print("  - click the game once yourself - some games ignore the click that focuses them")
    return 0


def cmd_gui(args) -> int:
    try:
        from fapiwhack.ui import launcher

        launcher.main()
    except Exception as exc:
        # Under pythonw there is no console to show the error in.
        if sys.platform == "win32":
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, f"{type(exc).__name__}: {exc}", APP_NAME, 0x10)
        raise
    return 0


def cmd_doctor(args) -> int:
    """Report on the install and config, and benchmark the detector."""
    print(f"{APP_NAME} {__version__}")
    print(f"  python        {sys.version.split()[0]} ({sys.platform})")
    for module, note in (
        ("numpy", "required"),
        ("cv2", "required - opencv-python"),
        ("PIL", "required - Pillow"),
        ("mss", "recommended - fast capture"),
        ("pyautogui", "only needed off Windows"),
        ("pynput", "only needed off Windows"),
    ):
        try:
            version = getattr(__import__(module), "__version__", "?")
            print(f"  {module:<12}  {version:<10} ok")
        except ImportError:
            print(f"  {module:<12}  {'-':<10} MISSING ({note})")

    cfg = load_config()
    print(f"\nconfig: {CONFIG_FILE if CONFIG_FILE.exists() else 'not created yet'}")
    if not cfg.is_configured():
        print("  " + NOT_CONFIGURED)
        return 1

    from fapiwhack import winapi
    from fapiwhack.capture import ScreenCapture, game_window_area
    from fapiwhack.detect import MAX_SENSIBLE_COVERAGE, GridDetector, ink_coverage
    from fapiwhack.templates import TemplatePack

    grid = cfg.grid
    area = cfg.play_area
    print(f"  grid          {grid.rows}x{grid.cols}  pitch {grid.pitch.x}x{grid.pitch.y}"
          f"  search box {grid.cell.x}x{grid.cell.y}")
    print(f"  capture area  {area.w}x{area.h} at ({area.x}, {area.y})")
    print(f"  strategy      {cfg.detection.strategy}")
    if cfg.region("ready") is None:
        print("  WARNING: no banner region - the bot can't tell ready from cooldown.")

    pack = TemplatePack.load(cfg.detection.template_pack)
    if pack.good or pack.bad or pack.ui:
        print(f"  templates     {len(pack.good)} good, {len(pack.bad)} bad, "
              f"ui: {', '.join(sorted(pack.ui)) or 'none'}")

    found = bool(winapi.find_window(cfg.window_title))
    print(f"  game window   {cfg.window_title!r} {'found' if found else 'NOT FOUND'}")
    if not found and cfg.detection.verify_window:
        print("           Start the game, or set 'window_title' in config.json to match it.")
    area = game_window_area(cfg.window_title)
    if cfg.window is None:
        print("           Setup didn't record the window, so moving it breaks the setup."
              "\n           Re-run setup with the game open to fix that.")
    elif area is not None:
        lined_up = (area.w, area.h) == (cfg.window.w, cfg.window.h)
        print(f"  window area   {area.w}x{area.h} at ({area.x}, {area.y})"
              + ("" if lined_up else "  <- resized; open the empty Whack-A-Potato board "
                                     "so the bot can line up again"))

    with ScreenCapture() as capture:
        print(f"  capture       {capture.backend}")
        if capture.is_offscreen(area):
            print("  WARNING: part of the capture area is off the desktop - re-run setup.")
        detector = GridDetector(cfg, pack)
        frame = capture.grab(area)

        coverage = ink_coverage(frame, *cfg.detection.color_good)
        print(f"  colour range  matches {coverage:.1%} of the playfield")
        if coverage > MAX_SENSIBLE_COVERAGE:
            print("  WARNING: the range matches most of the board, so empty cells will be")
            print("           clicked. Open 'python run.py tune' and press 'Reset colours'.")

        method = detector.playfield_method()
        state = "minigame" if detector.on_playfield(frame) else "NOT the minigame"
        print(f"  playfield     {detector.playfield_score(frame):.0%} via {method} -> {state}")
        if method == "bowls":
            print("           No reference recorded - run 'python run.py reference' with the")
            print("           minigame open for a reliable screen check.")
        firing = len(detector.scan(frame).hits)
        if firing:
            print(f"  {firing} of {grid.rows * grid.cols} cells report a potato right now")

        started = time.perf_counter()
        for _ in range(20):
            capture.grab(area)
        grab_ms = (time.perf_counter() - started) / 20 * 1000

        started = time.perf_counter()
        for _ in range(20):
            detector.scan(frame)
        scan_ms = (time.perf_counter() - started) / 20 * 1000

    total = grab_ms + scan_ms
    print("\nbenchmark (20 frames)")
    print(f"  grab          {grab_ms:6.2f} ms")
    print(f"  detect        {scan_ms:6.2f} ms")
    print(f"  total         {total:6.2f} ms  ->  {1000 / max(total, 0.01):.0f} fps headroom")
    if capture.backend != "mss":
        print("  note: 'pip install mss' for much faster capture")
    return 0


# --------------------------------------------------------------------------- #
# Menu and CLI
# --------------------------------------------------------------------------- #

MENU = [
    ("1", "Setup - place the grid and banner", cmd_setup),
    ("2", "Capture templates from your own screen", cmd_grab),
    ("3", "Tune - see what the detector sees", cmd_tune),
    ("4", "Verify - save an annotated screenshot", cmd_verify),
    ("5", "Play (dry run - detects but never clicks)", None),
    ("6", "Play", cmd_play),
    ("7", "Doctor - check install and benchmark", cmd_doctor),
    ("8", "Click test - are clicks reaching the game?", cmd_clicktest),
    ("9", "Reference - re-record the playfield", cmd_reference),
    ("0", "Exit", None),
]


def menu() -> int:
    while True:
        print("\n" + "=" * 58)
        print(f"  {APP_NAME} {__version__}")
        print("=" * 58)
        if not CONFIG_FILE.exists():
            print("  No config yet - start with option 1.")
        for key, text, _ in MENU:
            print(f"  {key}.  {text}")
        print("=" * 58)

        try:
            choice = input("  choice> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if choice == "0":
            return 0

        args = argparse.Namespace(delay=3.0, dry_run=choice == "5", fps=None, force=False)
        handler = cmd_play if choice == "5" else next(
            (h for k, _, h in MENU if k == choice and h), None)
        if handler is None:
            print("  ?")
            continue
        try:
            handler(args)
        except KeyboardInterrupt:
            print("\n  interrupted")
        except Exception as exc:
            logging.exception("command failed: %s", exc)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run.py", description=f"{APP_NAME} - Whack-A-Potato bot for Farmer Against Potatoes Idle")
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="command")

    for name, help_text in (
        ("setup", "place the grid, START button and banner region"),
        ("grab", "cut templates off a frozen screenshot"),
        ("verify", "save an annotated screenshot of the config"),
        ("reference", "record the empty playfield for the screen check"),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--delay", type=float, default=3.0,
                       help="seconds to wait before the screenshot (default 3)")
    sub.choices["reference"].add_argument(
        "--force", action="store_true", help="save even if it doesn't look like the minigame")

    sub.add_parser("tune", help="live detection preview and threshold sliders")

    p = sub.add_parser("play", help="run the bot")
    p.add_argument("--dry-run", action="store_true", help="detect but never click")
    p.add_argument("--fps", type=int, help="scan rate target")
    p.add_argument("--force", action="store_true", help="play even if the preflight check fails")

    sub.add_parser("doctor", help="check the install and benchmark the detector")
    sub.add_parser("gui", help="open the launcher window")
    sub.add_parser("clicktest", help="send real clicks and report whether they landed")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    enable_dpi_awareness()
    ensure_dirs()

    handlers = {
        "setup": cmd_setup,
        "tune": cmd_tune,
        "grab": cmd_grab,
        "verify": cmd_verify,
        "reference": cmd_reference,
        "play": cmd_play,
        "doctor": cmd_doctor,
        "clicktest": cmd_clicktest,
        "gui": cmd_gui,
    }
    if args.command is None:
        return menu()
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
