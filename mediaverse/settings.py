"""Simple JSON-based settings store (``settings.json`` in the data directory)."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from mediaverse.paths import data_dir, default_music_dir, default_video_dir

# Former default rip templates. Users who never changed the template get the new
# default (file name = track title) instead of the old one.
OLD_RIP_TEMPLATES = {"{albumartist}/{album}/{track:02d} {title}"}

# Keys written by earlier versions (e.g. the former Qt user interface) that no
# longer have any function. They are removed from ``settings.json`` on load.
OBSOLETE_KEYS = ("hwdec", "dvd_device", "custom_playlists_m3u", "window_geometry",
                 # DAB+ and DVB-T2 support was removed in 0.6.0
                 "welle_cli_path", "dab_input", "dvb_country")

# Every known setting with its default value. The user interface receives exactly
# these keys (see ``Api.state``), so a new setting only needs to be added here.
DEFAULTS: dict[str, Any] = {
    "library_folders": [],      # folders scanned for music and videos
    "theme": "system",          # system | dark | light
    "audio_language": "de",     # preferred audio track of videos/DVDs (language code, "" = as on the disc)
    "subtitle_language": "",    # preferred subtitles (language code, "" = none)
    "volume": 80,               # 0–130 (libmpv allows amplification above 100)
    "shuffle": False,
    "repeat": "off",            # off | all | one
    "rip_format": "mp3",        # key of mediaverse.core.ripper.FORMATS
    "rip_quality": "high",      # low | medium | high | best (ignored for lossless formats)
    "rip_folder": str(default_music_dir()),
    "rip_template": "{albumartist}/{album}/{title}",   # file name = track title
    "rip_eject_when_done": False,
    "rip_add_to_library": True,
    "musicbrainz_lookup": True,  # look up CD metadata automatically when a CD is read
    "radio_favorites": [],      # list of station dicts (see streams.Station.to_dict)
    "tv_favorites": [],
    # Grouped stations (see streams.group_stations), identified by their "key":
    "station_defaults": {},     # station key → URL of the stream played by default
    "hidden_stations": [],      # [{key, name, kind}] – not shown in the station lists
    "hidden_streams": [],       # [{key, station, name, url, kind}] – single hidden streams
    "tv_country": "de",         # last selected country of the TV page
    "epg_enabled": True,        # load the electronic programme guide (XMLTV)
    "record_folder": str(default_video_dir() / "Mediaverse Mitschnitte"),
    # Converting ("Konvertieren" page): last used choices; empty folder = next to the source
    "convert_profile": "mp3",
    "convert_quality": "medium",
    "convert_height": "",
    "convert_folder": "",
    "convert_add_to_library": False,
    "download_folder": str(default_video_dir() / "Mediaverse Downloads"),
    "download_add_to_library": True,
    "epg_sources": [],          # additional XMLTV URLs entered by the user
}


class Settings:
    """Thread-safe access to the persisted settings.

    Values that were never set fall back to :data:`DEFAULTS`. Writes are atomic
    (temporary file + rename), so a crash never leaves a half-written file.
    """

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or data_dir() / "settings.json"
        self._lock = threading.Lock()
        self._data: dict[str, Any] = {}
        self.load()

    def load(self) -> None:
        """(Re)reads the settings file; a missing or broken file yields empty settings."""
        try:
            self._data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(self._data, dict):
                self._data = {}
        except (OSError, ValueError):
            self._data = {}
        self._migrate()

    def _migrate(self) -> None:
        """Adapts values written by earlier versions."""
        if self._data.get("rip_template") in OLD_RIP_TEMPLATES:
            del self._data["rip_template"]   # → new default: file name = track title
        for key in OBSOLETE_KEYS:
            self._data.pop(key, None)

    def save(self) -> None:
        """Writes all settings atomically to disk."""
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)

    def get(self, key: str, default: Any = None) -> Any:
        """Returns a setting; unset keys fall back to ``default`` and then to :data:`DEFAULTS`."""
        if key in self._data:
            return self._data[key]
        if default is not None:
            return default
        value = DEFAULTS.get(key)
        # Copy lists/dicts so callers cannot accidentally modify the defaults
        return json.loads(json.dumps(value)) if isinstance(value, (list, dict)) else value

    def set(self, key: str, value: Any, save: bool = True) -> None:
        """Changes a setting; with ``save=False`` several changes can be written at once."""
        self._data[key] = value
        if save:
            self.save()
