"""Frei zugängliche Radio- und TV-Streams.

* Radio: Community-Verzeichnis https://www.radio-browser.info (freie API, > 40 000 Sender)
* TV: frei empfangbare Sender aus den öffentlichen Listen von https://github.com/iptv-org/iptv
"""

from __future__ import annotations

import json
import random
import socket
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass

from mediaverse import APP_NAME, __version__
from mediaverse.core.playlist_files import parse_m3u

USER_AGENT = f"{APP_NAME.replace(' ', '')}/{__version__}"
TIMEOUT = 15

RADIO_BROWSER_FALLBACK = [
    "de1.api.radio-browser.info",
    "de2.api.radio-browser.info",
    "fi1.api.radio-browser.info",
    "nl1.api.radio-browser.info",
]

IPTV_COUNTRY_URL = "https://iptv-org.github.io/iptv/countries/{code}.m3u"
IPTV_CATEGORY_URL = "https://iptv-org.github.io/iptv/categories/{code}.m3u"

TV_COUNTRIES = {
    "de": "Deutschland", "at": "Österreich", "ch": "Schweiz", "lu": "Luxemburg",
    "fr": "Frankreich", "it": "Italien", "es": "Spanien", "nl": "Niederlande",
    "be": "Belgien", "dk": "Dänemark", "se": "Schweden", "no": "Norwegen", "fi": "Finnland",
    "pl": "Polen", "cz": "Tschechien", "pt": "Portugal", "gr": "Griechenland", "tr": "Türkei",
    "uk": "Vereinigtes Königreich", "ie": "Irland", "us": "USA", "ca": "Kanada",
    "au": "Australien", "jp": "Japan", "br": "Brasilien", "mx": "Mexiko", "in": "Indien",
    "int": "International",
}

TV_CATEGORIES = {
    "news": "Nachrichten", "documentary": "Dokumentation", "music": "Musik",
    "kids": "Kinder", "science": "Wissenschaft", "culture": "Kultur", "sports": "Sport",
    "education": "Bildung", "weather": "Wetter", "movies": "Filme",
}


@dataclass
class Station:
    name: str
    url: str
    kind: str = "radio"         # radio | tv
    country: str = ""
    tags: str = ""
    logo: str = ""
    codec: str = ""
    bitrate: int = 0
    uuid: str = ""
    group: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Station":
        fields = cls.__dataclass_fields__
        return cls(**{k: v for k, v in data.items() if k in fields})


def _get(url: str, timeout: float = TIMEOUT) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


# --------------------------------------------------------------------------- Radio

class RadioBrowser:
    def __init__(self) -> None:
        self._server: str | None = None

    def servers(self) -> list[str]:
        try:
            infos = socket.getaddrinfo("all.api.radio-browser.info", 443, proto=socket.IPPROTO_TCP)
            names = set()
            for info in infos:
                try:
                    names.add(socket.gethostbyaddr(info[4][0])[0])
                except OSError:
                    pass
            if names:
                hosts = list(names)
                random.shuffle(hosts)
                return hosts + RADIO_BROWSER_FALLBACK
        except OSError:
            pass
        return list(RADIO_BROWSER_FALLBACK)

    def _request(self, path: str, params: dict | None = None):
        query = "?" + urllib.parse.urlencode(params) if params else ""
        candidates = ([self._server] if self._server else []) + self.servers()
        last_error: Exception | None = None
        for host in candidates:
            try:
                data = json.loads(_get(f"https://{host}/json/{path}{query}"))
                self._server = host
                return data
            except Exception as exc:  # nächsten Server versuchen
                last_error = exc
                if host == self._server:
                    self._server = None
        raise ConnectionError(f"Radio-Browser nicht erreichbar: {last_error}")

    @staticmethod
    def _to_station(d: dict) -> Station:
        return Station(
            name=(d.get("name") or "").strip(),
            url=d.get("url_resolved") or d.get("url") or "",
            kind="radio",
            country=d.get("countrycode") or d.get("country") or "",
            tags=d.get("tags") or "",
            logo=d.get("favicon") or "",
            codec=d.get("codec") or "",
            bitrate=int(d.get("bitrate") or 0),
            uuid=d.get("stationuuid") or "",
        )

    def search(self, name: str = "", country: str = "", tag: str = "", limit: int = 200) -> list[Station]:
        params = {
            "limit": limit, "hidebroken": "true", "order": "clickcount", "reverse": "true",
        }
        if name:
            params["name"] = name
        if country:
            params["countrycode"] = country.upper()
        if tag:
            params["tag"] = tag
        data = self._request("stations/search", params)
        return [self._to_station(d) for d in data if d.get("url_resolved") or d.get("url")]

    def top(self, limit: int = 100, country: str = "") -> list[Station]:
        if country:
            return self.search(country=country, limit=limit)
        data = self._request(f"stations/topclick/{limit}", {"hidebroken": "true"})
        return [self._to_station(d) for d in data]

    def count_click(self, uuid: str) -> None:
        """Meldet einen Abruf (vom Radio-Browser-Projekt erwünscht)."""
        if uuid:
            try:
                self._request(f"url/{uuid}")
            except ConnectionError:
                pass


# --------------------------------------------------------------------------- TV

def stations_from_m3u(text: str, kind: str = "tv", country: str = "") -> list[Station]:
    result = []
    for e in parse_m3u(text):
        if "://" not in e.url:
            continue
        name = e.title or e.attrs.get("tvg-name", "") or e.url
        result.append(Station(
            name=name, url=e.url, kind=kind, country=country, logo=e.logo,
            group=e.group, tags=e.group.replace(";", ","), uuid=e.attrs.get("tvg-id", ""),
        ))
    return result


def fetch_tv_country(code: str) -> list[Station]:
    text = _get(IPTV_COUNTRY_URL.format(code=code)).decode("utf-8", errors="replace")
    stations = stations_from_m3u(text, "tv", code)
    stations.sort(key=lambda s: s.name.lower())
    return stations


def fetch_tv_category(code: str) -> list[Station]:
    text = _get(IPTV_CATEGORY_URL.format(code=code)).decode("utf-8", errors="replace")
    stations = stations_from_m3u(text, "tv")
    stations.sort(key=lambda s: s.name.lower())
    return stations


def fetch_m3u_url(url: str, kind: str = "tv") -> list[Station]:
    text = _get(url).decode("utf-8", errors="replace")
    return stations_from_m3u(text, kind)
