"""Platform-specific locations for data, caches and settings."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from mediaverse import APP_ID


def data_dir() -> Path:
    """Directory for the library database, the settings and the cover cache.

    * Windows: ``%APPDATA%\\Mediaverse``
    * macOS:   ``~/Library/Application Support/Mediaverse``
    * Linux:   ``$XDG_DATA_HOME/mediaverse`` (default ``~/.local/share/mediaverse``)

    The environment variable ``MEDIAVERSE_HOME`` overrides the location; the
    automated tests use it to work in a temporary directory. The directory is
    created on first use.
    """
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
    """Directory for cover images extracted from audio files or downloaded from the internet."""
    d = data_dir() / "covers"
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_music_dir() -> Path:
    """The user's music folder (English or German name), used as default rip target."""
    for name in ("Music", "Musik"):
        p = Path.home() / name
        if p.is_dir():
            return p
    return Path.home() / "Music"


def default_video_dir() -> Path:
    """The user's video folder (Windows/Linux, macOS or German name), used for recordings."""
    for name in ("Videos", "Movies", "Filme"):
        p = Path.home() / name
        if p.is_dir():
            return p
    return Path.home() / "Videos"
