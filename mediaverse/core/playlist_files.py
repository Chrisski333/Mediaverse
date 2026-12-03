"""Lesen von M3U/M3U8- und PLS-Wiedergabelisten (lokal und für IPTV)."""

from __future__ import annotations

import configparser
import re
from dataclasses import dataclass, field
from pathlib import Path

_ATTR_RE = re.compile(r'([A-Za-z0-9_-]+)="([^"]*)"')


@dataclass
class PlaylistEntry:
    url: str
    title: str = ""
    duration: float | None = None
    attrs: dict[str, str] = field(default_factory=dict)

    @property
    def logo(self) -> str:
        return self.attrs.get("tvg-logo", "")

    @property
    def group(self) -> str:
        return self.attrs.get("group-title", "")


def parse_m3u(text: str, base: Path | None = None) -> list[PlaylistEntry]:
    entries: list[PlaylistEntry] = []
    pending: PlaylistEntry | None = None
    for raw in text.splitlines():
        line = raw.strip().lstrip("﻿")
        if not line:
            continue
        if line.startswith("#EXTINF"):
            head, _, title = line.partition(",")
            attrs = dict(_ATTR_RE.findall(head))
            dur_text = head.split(":", 1)[1].split(" ", 1)[0] if ":" in head else ""
            try:
                duration = float(dur_text)
                duration = None if duration < 0 else duration
            except ValueError:
                duration = None
            pending = PlaylistEntry(url="", title=title.strip(), duration=duration, attrs=attrs)
            continue
        if line.startswith("#EXTVLCOPT:"):
            # z. B. #EXTVLCOPT:http-user-agent=… bzw. http-referrer=… (für manche Sender nötig)
            key, _, value = line[len("#EXTVLCOPT:"):].partition("=")
            if pending is None:
                pending = PlaylistEntry(url="")
            pending.attrs[f"vlc:{key.strip().lower()}"] = value.strip()
            continue
        if line.startswith("#"):
            continue
        url = line
        if "://" not in url and base is not None and not Path(url).is_absolute():
            url = str((base / url).resolve())
        entry = pending or PlaylistEntry(url="")
        entry.url = url
        entries.append(entry)
        pending = None
    return entries


def parse_pls(text: str, base: Path | None = None) -> list[PlaylistEntry]:
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        cp.read_string(text)
    except configparser.Error:
        return []
    section = next((s for s in cp.sections() if s.lower() == "playlist"), None)
    if not section:
        return []
    sec = cp[section]
    entries = []
    i = 1
    while f"file{i}" in sec:
        url = sec[f"file{i}"].strip()
        if "://" not in url and base is not None and not Path(url).is_absolute():
            url = str((base / url).resolve())
        try:
            length = float(sec.get(f"length{i}", "-1"))
        except ValueError:
            length = -1
        entries.append(PlaylistEntry(url, sec.get(f"title{i}", "").strip(), length if length >= 0 else None))
        i += 1
    return entries


def load_playlist_file(path: str | Path) -> list[PlaylistEntry]:
    path = Path(path)
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() == ".pls":
        return parse_pls(text, path.parent)
    return parse_m3u(text, path.parent)
