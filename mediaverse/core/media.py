"""Common data model for playable entries (queue items)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class MediaItem:
    """An entry of the play queue as sent to the user interface (see ``api.item_dict``)."""

    url: str                      # file path, stream URL or disc URL (dvd://, bd://, cdda://)
    title: str = ""
    artist: str = ""
    album: str = ""
    duration: float | None = None
    cover: str | None = None      # local image path or http(s) URL
    kind: str = "audio"           # audio | video | stream | tv | dvd | bluray | cd
    media_id: int | None = None   # ID in the media library, if the item comes from there
    options: dict[str, Any] = field(default_factory=dict)  # additional mpv options (devices, start/end …)
    disc_titles: list[dict] | None = None   # DVD: title table from the IFO files (see core.dvdinfo)
    disc_key: str = ""                      # DVD: stable identifier of the disc (resume position)

    @property
    def display_title(self) -> str:
        """Title for display: the tag title, else the URL (streams) or the file name."""
        if self.title:
            return self.title
        if "://" in self.url:
            return self.url
        return Path(self.url).stem
