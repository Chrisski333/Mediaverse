"""Einfache JSON-basierte Einstellungen."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from mediaverse.paths import data_dir, default_music_dir

DEFAULTS: dict[str, Any] = {
    "library_folders": [],
    "theme": "system",          # system | dark | light
    "volume": 80,
    "shuffle": False,
    "repeat": "off",            # off | all | one
    "hwdec": True,
    "rip_format": "mp3",
    "rip_quality": "high",
    "rip_folder": str(default_music_dir()),
    "rip_template": "{albumartist}/{album}/{track:02d} {title}",
    "rip_eject_when_done": False,
    "rip_add_to_library": True,
    "musicbrainz_lookup": True,
    "radio_favorites": [],
    "tv_favorites": [],
    "tv_country": "de",
    "epg_enabled": True,
    "epg_sources": [],
    "custom_playlists_m3u": [],
    "dvd_device": "",
    "window_geometry": "",
}


class Settings:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or data_dir() / "settings.json"
        self._lock = threading.Lock()
        self._data: dict[str, Any] = {}
        self.load()

    def load(self) -> None:
        try:
            self._data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(self._data, dict):
                self._data = {}
        except (OSError, ValueError):
            self._data = {}

    def save(self) -> None:
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)

    def get(self, key: str, default: Any = None) -> Any:
        if key in self._data:
            return self._data[key]
        if default is not None:
            return default
        value = DEFAULTS.get(key)
        # Listen/Dicts kopieren, damit Defaults nicht versehentlich verändert werden
        return json.loads(json.dumps(value)) if isinstance(value, (list, dict)) else value

    def set(self, key: str, value: Any, save: bool = True) -> None:
        self._data[key] = value
        if save:
            self.save()
