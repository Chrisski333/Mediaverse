"""Plattformgerechte Speicherorte für Daten, Cache und Einstellungen."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from mediaverse import APP_ID


def data_dir() -> Path:
    """Verzeichnis für Mediathek-Datenbank, Einstellungen und Cover-Cache."""
    override = os.environ.get("MEDIAVERSE_HOME")
    if override:
        base = Path(override)
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / APP_ID
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / APP_ID
    else:
        xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        base = Path(xdg) / APP_ID.lower()
    base.mkdir(parents=True, exist_ok=True)
    return base


def cover_cache_dir() -> Path:
    d = data_dir() / "covers"
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_music_dir() -> Path:
    for name in ("Music", "Musik"):
        p = Path.home() / name
        if p.is_dir():
            return p
    return Path.home() / "Music"


def default_video_dir() -> Path:
    for name in ("Videos", "Movies", "Filme"):
        p = Path.home() / name
        if p.is_dir():
            return p
    return Path.home() / "Videos"
