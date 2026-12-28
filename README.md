# FAPI-WHACK

[![tests](https://github.com/jzr-supove/fapi-whackbot/actions/workflows/tests.yml/badge.svg)](https://github.com/jzr-supove/fapi-whackbot/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A bot for the **Whack-A-Potato** minigame in
[Farmer Against Potatoes Idle][steam]. It whacks the good potatoes, skips the bad
ones, and waits out the cooldown between rounds on its own.

![FAPI-WHACK playing a round](docs/gameplay.gif)

*The first 15 seconds of a real round. White rings mark the bot's clicks; screen
capture leaves out the cursor.*

<details>
<summary>Watch the whole round (1:07): 532 whacks in 62 seconds, 500 combo</summary>

https://github.com/user-attachments/assets/395487a9-1358-40f3-a6b8-d6d907baef5e

</details>

It combines the visual setup of [whack-a-potato-bot][wap] with the image-based
detection idea of [Farmers-Against-Potatoes-Clicker][fapc]:

| | whack-a-potato-bot | Farmers-Against-Potatoes-Clicker | FAPI-WHACK |
|---|---|---|---|
| Setup | drag-and-drop overlay | edit the source | drag-and-drop over a frozen screenshot, live grid preview |
| Detection | one pixel per toilet | template matching | colour masks per cell, optional templates |
| Search area | grid region | the whole desktop, every frame | grid region, one grab per frame |
| Tuning | none | a confidence number | live tuner with every score and threshold |
| Round timing | fixed timers | fixed timers | reads the game's banner |

Scanning only the grid keeps each frame to a few milliseconds instead of the
second-plus a full-screen template search takes on a large monitor. Run
`python run.py doctor` to see the numbers on your machine.

## Install

You need Windows, the game running windowed, and Python 3.10 or newer. Clicks
and hotkeys use the Win32 API; other platforms have untested fallbacks via
pyautogui/pynput.

### Without the command line

1. Install Python from [python.org](https://www.python.org/downloads/). In the
   installer, tick **Add python.exe to PATH**.
2. On this page, click **Code > Download ZIP** and extract the ZIP anywhere.
3. Double-click `start.bat` in the extracted folder. The first start installs
   what the bot needs into a `.venv` folder, which takes a minute or two; after
   that it opens straight away. If Windows warns about running a downloaded
   file, choose **More info > Run anyway**.

The FAPI-WHACK window has a button for every step below, and shows what the bot
is doing.

![The FAPI-WHACK window](docs/launcher.png)

### From the command line

```bash
git clone https://github.com/jzr-supove/fapi-whackbot
cd fapi-whackbot
pip install -r requirements.txt
python run.py doctor
```

## Quick start

Open the Whack-A-Potato screen in the game, then use the buttons in order, or
the matching commands:

```bash
python run.py setup           # 1. place the grid, START button and banner region
python run.py tune            # 2. check what the detector sees; adjust and save
python run.py play --dry-run  # 3. detect without clicking, to confirm it works
python run.py play            # 4. play
```

**ESC** stops the bot at any time, **F8** pauses. `python run.py gui` opens the
window; `python run.py` with no arguments opens a text menu instead.

The setup is tied to the game window: move or resize the window and the bot
follows it.

## Commands

| Command | What it does |
|---|---|
| `setup` | Freezes the screen and lets you place the grid, the START button and the banner region. Also records the playfield reference. |
| `tune` | Live view of what the detector sees, with scores and threshold sliders. Click a potato to teach the colour range. Never clicks. |
| `play` | Runs the bot. `--dry-run` detects without clicking; `--force` skips the preflight check. |
| `reference` | Re-records the picture of the empty playfield used to recognise the minigame screen. |
| `grab` | Cuts templates off a frozen screenshot into `templates/user/`. Optional. |
| `verify` | Saves `captures/verify.png`: your setup and the detector's verdict drawn over a screenshot. |
| `doctor` | Checks the install and config, and benchmarks capture and detection. |
| `clicktest` | Sends three real clicks at START and reports whether Windows accepted them. |
| `gui` | Opens the FAPI-WHACK window, with a button for each command. `start.bat` opens it too. |

## Setup

`setup` brings the game to the front, freezes the screen, and overlays these
handles on the screenshot:

- **① yellow ring** - centre of the top-left toilet bowl
- **② orange ring** - centre of the bowl to its right (column spacing)
- **③ pink ring** - centre of the bowl below it (row spacing)
- **green corner** - size of the search box in each toilet
- **START cross** - the START button
- **blue box** - the banner above the playfield

Drag inside a box to move it; the ✥ grips move and the corner squares resize.
Arrow keys nudge by a pixel (Shift for ten), Tab cycles the selection, R retakes
the screenshot, Space saves.

Two things matter most:

**Keep the search box inside the dark bowl.** The wooden board behind the
toilets is the same colour as a potato, so a box that reaches it makes every cell
look like a hit. Roughly 74% of the column spacing and 48% of the row spacing is
the limit. The panel shows **cells firing** live; on an empty board it should
read 0, and `play` refuses to start if most cells fire.

**Put the blue box on the banner, not on the START button.** The button looks
identical during the cooldown. The banner reads "Potatoes are ready..." when a
round can start and shows a countdown when it can't.

## How it works

**Potatoes.** Each frame is one screen grab of the rectangle around the grid;
every cell is a slice of it. A cell is a hit when the largest blob of
good-potato colour in it is at least `min_pixels`, and the click goes to that
blob's centre. The default colour ranges were measured on real frames:

| What pops up | HSV | Action |
|---|---|---|
| Tan potato | H17 S170 V212 | whack |
| Golden potato | H21 S244 V255 | whack |
| Green-masked potato | H41 S255 V201 | skip |
| Empty bowl | H10 S165 V24 | ignore |
| Wooden board | H14 S227 V188 | matches the good range - keep the box off it |

With `strategy: "hybrid"` (the default), templates you capture with `grab` can
veto a hit (`bad_*.png`) or, with `require_template`, also be required to
confirm it (`good_*.png`). With no templates, hybrid behaves like `color`.

**Round state.** The bot reads how much white text is in the banner:

| Banner | White-text coverage |
|---|---|
| ready - "Potatoes are ready. Are you? Press START !!!" | ~6.3% |
| playing - combo, timer and token counters | ~4.8-5.5% |
| cooldown - "04:25" | ~0.9% |

Above `ready_ink_min` (3%) a round can start; at or below `game_over_ink_max`
(2.9%) the round is over. Near-solid rows and columns are ignored, so a border
line caught by the box doesn't skew the reading. Between rounds the bot settles
for a few seconds and then watches the banner, so it follows your actual
cooldown. A round also ends after 15 s without a potato.

**Guards.** Before acting, the bot checks that:

- the game's own window owns the playfield and banner (`verify_window`), so a
  window covering the game can't be clicked into;
- the playfield matches the recorded reference picture (`require_playfield`), so
  it doesn't click through other in-game screens where the coordinates now land
  on menu buttons;
- the banner reading is within `ready_ink_min`..`ready_ink_max`, so a bright
  window over the banner doesn't count as "ready";
- the round has run for `min_round_seconds` and a reading has repeated
  `confirm_readings` times, so the opening animation isn't mistaken for the end.

If any check fails it holds fire, says why, and resumes when things are back.

**Following the window.** `setup` records where the game window's client area
was when you placed the markers. Every few hundred milliseconds the bot looks
the window up again and shifts the grid, START button and banner by however far
it moved. When the window changes size, the game redraws the board at a new
scale, so the bot holds fire until it can see all 15 empty bowls, measures the
new grid from them, and rescales the search boxes, START button and banner
around it. Moving the game to a monitor with different display scaling counts
as a resize. The saved setup isn't changed; the fit is redone when needed. A
config saved before this feature records the window the first time `play`
passes its screen check; rerun `setup` once to keep it.

## Configuration

`config.json` is written by `setup` and `tune`; you rarely need to edit it.

```jsonc
{
  "window_title": "Farmer Against Potatoes",   // used to find the game window
  "window": { "x": 1450, "y": 31, "w": 1438, "h": 805 },  // its client area at setup;
                                                           // the coordinates move with it
  "grid": {
    "rows": 3, "cols": 5,
    "origin": { "x": 1560, "y": 242 },  // centre of the top-left toilet
    "pitch":  { "x": 86,   "y": 142 },  // spacing between toilets
    "cell":   { "x": 56,   "y": 60 }    // search box inside each one
  },
  "regions": { "ready": { "x": 1490, "y": 56, "w": 463, "h": 36 } },  // the banner
  "start_button": { "x": 1722, "y": 664 },
  "detection": {
    "strategy": "hybrid",              // "color", "template" or "hybrid"
    "color_good": [[10, 110, 150], [32, 255, 255]],
    "color_bad":  [[33, 120, 90],  [55, 255, 255]],
    "min_pixels": 20,
    "ready_ink_min": 0.03,
    "ready_ink_max": 0.20,
    "game_over_ink_max": 0.029,
    "verify_window": true,
    "require_playfield": true
  },
  "timing": {
    "cell_cooldown_ms": 220,           // one click per potato
    "idle_end_seconds": 15,
    "min_round_seconds": 5,
    "confirm_readings": 2,
    "post_round_settle": 10
  },
  "click": {
    "move_delay_ms": 8,                // pause between moving and pressing
    "hold_ms": 30,                     // how long the button is held
    "restore_cursor": true
  }
}
```

A `coordinates.json` from a whack-a-potato-bot checkout next to this folder is
imported automatically the first time; run `setup` afterwards to size the
search boxes.

## Troubleshooting

**It clicks empty toilets.** The search box reaches the wooden board. Rerun
`setup` and shrink it until *cells firing* reads 0. If that doesn't fix it, run
`doctor`: if the colour range matches more than ~35% of the playfield, open
`tune` and press **Reset colours** (a tuner sample taken from the bowl or board
widens the range to cover everything).

**The cursor moves but nothing gets clicked.** Run `clicktest`. If Windows
refused the clicks, the game is running as administrator and the bot isn't - run
both at the same level. If the clicks were accepted, raise `click.hold_ms` and
`click.move_delay_ms`.

**It starts rounds during the cooldown, or never starts.** Check the banner ink
in `tune`: it should be several percent on "Potatoes are ready..." and under 1%
on the countdown. If not, move the blue box onto the banner.

**It stands down with "not on the Whack-A-Potato screen".** Open the minigame. If
you are on it, rerun `python run.py reference` (for example after a game update).
If `doctor` says setup didn't record the window, the window has probably moved
since setup: rerun `setup`.

**It holds fire with "the game window is ... but was set up at ...".** The
window changed size and the bot is waiting to see the empty board to line up
again. Open the Whack-A-Potato screen; it lines up between rounds, once no
potatoes are showing. If the message stays, rerun `setup`.

**It stands down with "the game is covered".** Bring the game window to the front,
or set `window_title` to match your game window's title.

**Coordinates are off by a scale factor.** Launch through `run.py`, which enables
per-monitor DPI awareness before anything else.

## Development

```bash
pip install pytest
python -m pytest tests
```

The tests run against synthetic boards and against crops of real gameplay
screenshots in `tests/fixtures/`. See [CONTRIBUTING.md](CONTRIBUTING.md) before
opening a pull request.

## Credits

- [whack-a-potato-bot][wap] - the visual coordinate setup and three-marker grid idea
- [Farmers-Against-Potatoes-Clicker][fapc] - the image-recognition approach

## License

[MIT](LICENSE)

## Disclaimer

This automates gameplay, which may break the game's terms of service. Use it at
your own risk. Not affiliated with the game's developers.

[wap]: https://github.com/jakedev796/whack-a-potato-bot
[fapc]: https://github.com/nikkelly/Farmers-Against-Potatoes-Clicker
[steam]: https://store.steampowered.com/app/1535560/Farmer_Against_Potatoes_Idle/
