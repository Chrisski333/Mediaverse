"""Electronic programme guide (EPG) in XMLTV format.

* Sources: XMLTV files (also .gz) – default sources per country, addresses from M3U
  lists (``#EXTM3U x-tvg-url="…"``) and custom addresses from the settings.
* Station ↔ EPG channel mapping via the channel ID (tvg-id) or the station name.
* Only a time window (2 hours back to 36 hours ahead) is kept and cached as JSON,
  so that even large files need little memory.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

from mediaverse.core import net
from mediaverse.core.streams import name_tokens, normalize_name

# Free XMLTV collections of the community (epgshare01). More sources can be added in
# the settings; M3U lists with x-tvg-url bring their own source.
DEFAULT_SOURCES: dict[str, list[str]] = {
    "de": ["https://epgshare01.online/epgshare01/epg_ripper_DE1.xml.gz"],
    "uk": ["https://epgshare01.online/epgshare01/epg_ripper_UK1.xml.gz"],
    "ie": ["https://epgshare01.online/epgshare01/epg_ripper_IE1.xml.gz"],
    "at": ["https://epgshare01.online/epgshare01/epg_ripper_AT1.xml.gz"],
    "ch": ["https://epgshare01.online/epgshare01/epg_ripper_CH1.xml.gz"],
}

PAST_WINDOW = 2 * 3600        # keep programmes that ended up to 2 hours ago
FUTURE_WINDOW = 36 * 3600     # … and those starting within the next 36 hours
MAX_AGE = 12 * 3600           # reload after 12 hours
# Country suffixes of channel IDs and names ("DasErste.de", "BBC One UK")
_COUNTRY_SUFFIXES = ("de", "uk", "ie", "at", "ch", "gb", "us", "fr", "it", "es", "nl", "be", "lu", "pl")


@dataclass
class Programme:
    """A programme entry (times as Unix time)."""

    start: float
    stop: float
    title: str
    subtitle: str = ""
    desc: str = ""
    category: str = ""


def parse_time(text: str) -> float:
    """XMLTV time "20261203201500 +0100" → Unix time (raises ValueError if invalid)."""
    text = (text or "").strip()
    stamp, _, offset = text.partition(" ")
    dt = datetime.strptime(stamp[:14].ljust(14, "0"), "%Y%m%d%H%M%S")
    seconds = 0
    if offset and offset[0] in "+-" and len(offset) >= 5:
        seconds = (int(offset[1:3]) * 3600 + int(offset[3:5]) * 60) * (1 if offset[0] == "+" else -1)
    return dt.replace(tzinfo=timezone.utc).timestamp() - seconds


def channel_keys(channel_id: str = "", names: Iterable[str] = ()) -> set[str]:
    """Comparison keys for channel IDs ("DasErste.de@SD", "Das.Erste.de") and names.

    Each ID/name yields its normalised form and, if it ends with a country suffix,
    additionally the form without it.
    """
    keys = set()
    if channel_id:
        base = channel_id.split("@")[0]
        keys.add(normalize_name(base))
        parts = base.lower().rsplit(".", 1)
        if len(parts) == 2 and parts[1] in _COUNTRY_SUFFIXES:
            keys.add(normalize_name(parts[0]))
    for name in names:
        tokens = name_tokens(name)
        if tokens:
            keys.add("".join(tokens))
            if len(tokens) > 1 and tokens[-1] in _COUNTRY_SUFFIXES:
                keys.add("".join(tokens[:-1]))
    keys.discard("")
    return keys


def parse_xmltv(data: bytes, now: float | None = None) -> tuple[dict[str, list[str]], dict[str, list[Programme]]]:
    """Reads channels (ID → display names) and the programmes within the time window.

    ``iterparse`` with ``el.clear()`` processes the file element by element, so the
    complete XML tree (often hundreds of MB) never has to be held in memory.
    """
    if data[:2] == b"\x1f\x8b":   # gzip magic number
        data = gzip.decompress(data)
    now = time.time() if now is None else now
    lo, hi = now - PAST_WINDOW, now + FUTURE_WINDOW
    channels: dict[str, list[str]] = {}
    programmes: dict[str, list[Programme]] = {}
    for _event, el in ET.iterparse(io.BytesIO(data), events=("end",)):
        if el.tag == "channel":
            channels[el.get("id", "")] = [d.text.strip() for d in el.findall("display-name") if d.text]
            el.clear()
        elif el.tag == "programme":
            try:
                start, stop = parse_time(el.get("start", "")), parse_time(el.get("stop", ""))
            except ValueError:
                el.clear()
                continue
            if stop > lo and start < hi:
                def text(tag: str) -> str:
                    node = el.find(tag)
                    return (node.text or "").strip() if node is not None and node.text else ""

                programmes.setdefault(el.get("channel", ""), []).append(Programme(
                    start, stop, text("title"), text("sub-title"), text("desc")[:600], text("category")))
            el.clear()
    for lst in programmes.values():
        lst.sort(key=lambda p: p.start)
    return channels, programmes


def _download(url: str, timeout: float = 90) -> bytes:
    """Downloads an XMLTV file (".gz" files are decompressed later by ``parse_xmltv``)."""
    return net.http_get(url, {"Accept-Encoding": "identity"}, timeout)


class EpgStore:
    """Holds the EPG data of several sources and maps stations to EPG channels."""

    def __init__(self, cache_dir: Path, downloader: Callable[[str], bytes] = _download) -> None:
        self.cache_dir = cache_dir
        self.downloader = downloader
        self._lock = threading.Lock()
        self._sources: dict[str, float] = {}          # URL → time of loading
        self._loading: set[str] = set()               # URLs currently being loaded
        self._errors: dict[str, str] = {}             # URL → last error message
        self._programmes: dict[str, list[Programme]] = {}   # channel ID → programmes
        self._index: dict[str, str] = {}              # comparison key → channel ID
        self._names: dict[str, str] = {}              # channel ID → display name

    # ------------------------------------------------------------------ loading

    def _cache_file(self, url: str) -> Path:
        """Cache file of a source (SHA-1 of the URL as file name)."""
        return self.cache_dir / (hashlib.sha1(url.encode()).hexdigest() + ".json")

    def _merge(self, channels: dict[str, list[str]], programmes: dict[str, list[Programme]]) -> None:
        """Adds the data of a source; the first source providing a key keeps it."""
        with self._lock:
            for cid, names in channels.items():
                if cid not in self._names:
                    self._names[cid] = names[0] if names else cid
                for key in channel_keys(cid, names):
                    self._index.setdefault(key, cid)
            for cid, lst in programmes.items():
                if cid not in self._names:   # programmes of a channel without <channel> element
                    self._names[cid] = cid
                    for key in channel_keys(cid):
                        self._index.setdefault(key, cid)
                self._programmes[cid] = lst

    def load(self, url: str, force: bool = False) -> None:
        """Loads a source (from the cache if it is younger than MAX_AGE)."""
        cache = self._cache_file(url)
        if not force:
            try:
                cached = json.loads(cache.read_text(encoding="utf-8"))
                if time.time() - cached["time"] < MAX_AGE:
                    self._merge(cached["channels"], {k: [Programme(**p) for p in v]
                                                     for k, v in cached["programmes"].items()})
                    self._sources[url] = cached["time"]
                    return
            except (OSError, ValueError, KeyError, TypeError):
                pass
        channels, programmes = parse_xmltv(self.downloader(url))
        self._merge(channels, programmes)
        self._sources[url] = time.time()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({
            "time": time.time(), "url": url, "channels": channels,
            "programmes": {k: [asdict(p) for p in v] for k, v in programmes.items()},
        }, ensure_ascii=False), encoding="utf-8")

    def ensure(self, urls: Iterable[str], on_done: Callable[[str, str | None], None] | None = None) -> list[str]:
        """Starts missing/outdated sources in the background; returns the URLs still loading.

        ``on_done(url, error)`` is called when a source has finished loading.
        """
        # Materialise the URLs first: they are iterated twice, and a generator would be
        # exhausted after the first loop (the result was then always empty).
        urls = list(dict.fromkeys(urls))
        for url in urls:
            with self._lock:   # check-and-set, ensure() is called from several HTTP threads
                loaded = self._sources.get(url)
                if (loaded and time.time() - loaded < MAX_AGE) or url in self._loading:
                    continue
                self._loading.add(url)

            def work(u: str = url) -> None:
                error = None
                try:
                    self.load(u)
                    self._errors.pop(u, None)
                except Exception as exc:
                    error = str(exc) or exc.__class__.__name__
                    self._errors[u] = error
                    self._sources[u] = time.time() - MAX_AGE + 1800   # retry after 30 minutes
                finally:
                    self._loading.discard(u)
                    if on_done:
                        on_done(u, error)

            threading.Thread(target=work, daemon=True).start()
        return [u for u in urls if u in self._loading]

    def status(self) -> dict:
        """Loaded sources, sources being loaded, errors and number of channels (for the UI)."""
        return {"sources": list(self._sources), "loading": sorted(self._loading), "errors": self._errors,
                "channels": len(self._programmes)}

    # ------------------------------------------------------------------ queries

    def channel_for(self, epg_id: str = "", name: str = "") -> str | None:
        """EPG channel ID of a station (by tvg-id or name) that actually has programmes."""
        for key in channel_keys(epg_id, [name] if name else []):
            cid = self._index.get(key)
            if cid and self._programmes.get(cid):
                return cid
        return None

    def now_next(self, epg_id: str = "", name: str = "", now: float | None = None) -> dict | None:
        """Current and next programme of a station (``None`` if unknown)."""
        cid = self.channel_for(epg_id, name)
        if cid is None:
            return None
        now = time.time() if now is None else now
        lst = self._programmes.get(cid, [])
        current = next((p for p in lst if p.start <= now < p.stop), None)
        upcoming = next((p for p in lst if p.start >= now), None)
        if current is None and upcoming is None:
            return None
        return {"channel": cid, "channel_name": self._names.get(cid, cid),
                "now": asdict(current) if current else None, "next": asdict(upcoming) if upcoming else None}

    def schedule(self, epg_id: str = "", name: str = "") -> dict | None:
        """All programmes of a station within the time window."""
        cid = self.channel_for(epg_id, name)
        if cid is None:
            return None
        return {"channel": cid, "channel_name": self._names.get(cid, cid),
                "programmes": [asdict(p) for p in self._programmes.get(cid, [])]}
