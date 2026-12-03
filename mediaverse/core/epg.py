"""Elektronischer Programmführer (EPG) im XMLTV-Format.

* Quellen: XMLTV-Dateien (auch .gz) – Standardquellen pro Land, Adressen aus M3U-Listen
  (``#EXTM3U x-tvg-url="…"``) und eigene Adressen aus den Einstellungen.
* Zuordnung Sender ↔ EPG-Kanal über die Kanal-ID (tvg-id) oder den Sendernamen.
* Nur ein Zeitfenster (2 Stunden zurück bis 36 Stunden voraus) wird gehalten und als
  JSON zwischengespeichert, damit auch große Dateien wenig Speicher benötigen.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

from mediaverse.core import net
from mediaverse.core.streams import USER_AGENT, name_tokens, normalize_name

# Freie XMLTV-Sammlungen der Community (epgshare01). Weitere Quellen lassen sich in den
# Einstellungen ergänzen; M3U-Listen mit x-tvg-url bringen ihre Quelle selbst mit.
DEFAULT_SOURCES: dict[str, list[str]] = {
    "de": ["https://epgshare01.online/epgshare01/epg_ripper_DE1.xml.gz"],
    "uk": ["https://epgshare01.online/epgshare01/epg_ripper_UK1.xml.gz"],
    "ie": ["https://epgshare01.online/epgshare01/epg_ripper_IE1.xml.gz"],
    "at": ["https://epgshare01.online/epgshare01/epg_ripper_AT1.xml.gz"],
    "ch": ["https://epgshare01.online/epgshare01/epg_ripper_CH1.xml.gz"],
}

PAST_WINDOW = 2 * 3600
FUTURE_WINDOW = 36 * 3600
MAX_AGE = 12 * 3600           # nach 12 Stunden neu laden
_COUNTRY_SUFFIXES = ("de", "uk", "ie", "at", "ch", "gb", "us", "fr", "it", "es", "nl", "be", "lu", "pl")


@dataclass
class Programme:
    start: float
    stop: float
    title: str
    subtitle: str = ""
    desc: str = ""
    category: str = ""


def parse_time(text: str) -> float:
    """XMLTV-Zeit „20261203201500 +0100“ → Unix-Zeit."""
    text = (text or "").strip()
    stamp, _, offset = text.partition(" ")
    dt = datetime.strptime(stamp[:14].ljust(14, "0"), "%Y%m%d%H%M%S")
    seconds = 0
    if offset and offset[0] in "+-" and len(offset) >= 5:
        seconds = (int(offset[1:3]) * 3600 + int(offset[3:5]) * 60) * (1 if offset[0] == "+" else -1)
    return dt.replace(tzinfo=timezone.utc).timestamp() - seconds


def channel_keys(channel_id: str = "", names: Iterable[str] = ()) -> set[str]:
    """Vergleichsschlüssel für Kanal-IDs („DasErste.de@SD“, „Das.Erste.de“) und Namen."""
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
    """Liest Kanäle (ID → Anzeigenamen) und Sendungen im Zeitfenster."""
    if data[:2] == b"\x1f\x8b":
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
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
    with net.urlopen(req, timeout=timeout) as resp:
        return resp.read()


class EpgStore:
    """Hält EPG-Daten mehrerer Quellen und ordnet Sender zu."""

    def __init__(self, cache_dir: Path, downloader: Callable[[str], bytes] = _download) -> None:
        self.cache_dir = cache_dir
        self.downloader = downloader
        self._lock = threading.Lock()
        self._sources: dict[str, float] = {}          # URL → Ladezeitpunkt
        self._loading: set[str] = set()
        self._errors: dict[str, str] = {}
        self._programmes: dict[str, list[Programme]] = {}
        self._index: dict[str, str] = {}              # Schlüssel → Kanal-ID
        self._names: dict[str, str] = {}              # Kanal-ID → Anzeigename

    # ------------------------------------------------------------------ Laden

    def _cache_file(self, url: str) -> Path:
        return self.cache_dir / (hashlib.sha1(url.encode()).hexdigest() + ".json")

    def _merge(self, channels: dict[str, list[str]], programmes: dict[str, list[Programme]]) -> None:
        with self._lock:
            for cid, names in channels.items():
                if cid not in self._names:
                    self._names[cid] = names[0] if names else cid
                for key in channel_keys(cid, names):
                    self._index.setdefault(key, cid)
            for cid, lst in programmes.items():
                if cid not in self._names:
                    self._names[cid] = cid
                    for key in channel_keys(cid):
                        self._index.setdefault(key, cid)
                self._programmes[cid] = lst

    def load(self, url: str, force: bool = False) -> None:
        """Lädt eine Quelle (aus dem Zwischenspeicher, falls jünger als 12 Stunden)."""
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
        """Startet fehlende/veraltete Quellen im Hintergrund. Liefert die noch ladenden URLs."""
        started = []
        for url in dict.fromkeys(urls):
            loaded = self._sources.get(url)
            if (loaded and time.time() - loaded < MAX_AGE) or url in self._loading:
                continue
            self._loading.add(url)
            started.append(url)

            def work(u: str = url) -> None:
                error = None
                try:
                    self.load(u)
                    self._errors.pop(u, None)
                except Exception as exc:
                    error = str(exc) or exc.__class__.__name__
                    self._errors[u] = error
                    self._sources[u] = time.time() - MAX_AGE + 1800   # nach 30 min erneut versuchen
                finally:
                    self._loading.discard(u)
                    if on_done:
                        on_done(u, error)

            threading.Thread(target=work, daemon=True).start()
        return [u for u in urls if u in self._loading]

    def status(self) -> dict:
        return {"sources": list(self._sources), "loading": sorted(self._loading), "errors": self._errors,
                "channels": len(self._programmes)}

    # ------------------------------------------------------------------ Abfragen

    def channel_for(self, epg_id: str = "", name: str = "") -> str | None:
        for key in channel_keys(epg_id, [name] if name else []):
            cid = self._index.get(key)
            if cid and self._programmes.get(cid):
                return cid
        return None

    def now_next(self, epg_id: str = "", name: str = "", now: float | None = None) -> dict | None:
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
        cid = self.channel_for(epg_id, name)
        if cid is None:
            return None
        return {"channel": cid, "channel_name": self._names.get(cid, cid),
                "programmes": [asdict(p) for p in self._programmes.get(cid, [])]}
