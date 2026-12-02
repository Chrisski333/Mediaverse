"""Gemeinsames Datenmodell für abspielbare Einträge."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class MediaItem:
    url: str
    title: str = ""
    artist: str = ""
    album: str = ""
    duration: float | None = None
    cover: str | None = None
    kind: str = "audio"           # audio | video | stream | tv | dvd | bluray | cd
    media_id: int | None = None   # ID in der Mediathek, falls vorhanden
    options: dict[str, Any] = field(default_factory=dict)  # zusätzliche mpv-Optionen

    @property
    def display_title(self) -> str:
        if self.title:
            return self.title
        if "://" in self.url:
            return self.url
        return Path(self.url).stem

    @property
    def is_video_kind(self) -> bool:
        return self.kind in {"video", "tv", "dvd", "bluray"}
