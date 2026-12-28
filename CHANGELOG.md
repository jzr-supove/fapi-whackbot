# Changelog

## 1.1.0 - 2026-12-29

### Added

- **A window instead of the command line.** Double-click `start.bat`: the first
  start sets up a virtual environment and installs the requirements, then the
  FAPI-WHACK window opens with a button for each step and a live log. Also
  `python run.py gui`.
- **Follows the game window.** Setup records where the game window was; move it
  and the bot moves the grid, START button and banner with it. Resize it, or
  move it to a monitor with other display scaling, and the bot finds the empty
  bowls again and rescales the setup to match.
- `doctor` reports where the game window is, and whether the setup can follow it.

### Changed

- Setups saved by 1.0.0 still work. They start following the window once `play`
  passes its screen check; rerun `setup` once to keep that between sessions.

### Fixed

- The off-screen capture tests failed with a monitor above or left of the main one.

## 1.0.0 - 2026-12-28

First release: colour-based potato detection over a drag-and-drop grid setup,
banner-driven round timing, screen and window guards, a live tuner, and the
`verify`, `doctor` and `clicktest` diagnostics.
