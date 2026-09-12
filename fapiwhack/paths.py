"""Filesystem locations, resolved relative to the repository root."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

CONFIG_FILE = ROOT / "config.json"
TEMPLATE_ROOT = ROOT / "templates"
USER_TEMPLATE_PACK = TEMPLATE_ROOT / "user"
CAPTURES_DIR = ROOT / "captures"
REFERENCE_DIR = ROOT / "reference"
PLAYFIELD_REFERENCE = REFERENCE_DIR / "playfield.png"


def ensure_dirs() -> None:
    """Create the writable directories the tools need."""
    for directory in (USER_TEMPLATE_PACK, CAPTURES_DIR, REFERENCE_DIR):
        directory.mkdir(parents=True, exist_ok=True)
