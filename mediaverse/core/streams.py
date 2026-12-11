"""Freely accessible radio and TV streams.

* Radio: community directory https://www.radio-browser.info (free API, > 40,000 stations)
* TV: free-to-air channels from the public lists of https://github.com/iptv-org/iptv,
  https://github.com/Free-TV/IPTV and https://github.com/jnk22/kodinerds-iptv
* Radio (additionally): the Kodinerds radio list (Germany, Austria, Switzerland, UK …)
* SRG SSR (Switzerland): official live streams via the public Play API

All lists contain several streams of many stations – the same programme from different
sources, in different qualities or as regional/language variants. ``group_stations``
combines them into one ``Station`` per station with all its ``streams``.
"""

from __future__ import annotations

import json
import random
import re
import socket
import time
import urllib.parse
from dataclasses import asdict, dataclass, field

from mediaverse.core import net
from mediaverse.core.playlist_files import parse_m3u

TIMEOUT = 15   # seconds per HTTP request

# Used if the server list cannot be fetched (radio-browser has no fixed main server)
RADIO_BROWSER_FALLBACK = [
    "all.api.radio-browser.info",     # distributes to the current servers itself
    "de1.api.radio-browser.info",
    "de2.api.radio-browser.info",
    "fi1.api.radio-browser.info",
]

# Station lists of iptv-org per country and per category
IPTV_COUNTRY_URL = "https://iptv-org.github.io/iptv/countries/{code}.m3u"
IPTV_CATEGORY_URL = "https://iptv-org.github.io/iptv/categories/{code}.m3u"

# Countries offered in the TV page (ISO code → German name)
TV_COUNTRIES = {
    "de": "Deutschland", "at": "Österreich", "ch": "Schweiz", "lu": "Luxemburg",
    "fr": "Frankreich", "it": "Italien", "es": "Spanien", "nl": "Niederlande",
    "be": "Belgien", "dk": "Dänemark", "se": "Schweden", "no": "Norwegen", "fi": "Finnland",
    "pl": "Polen", "cz": "Tschechien", "pt": "Portugal", "gr": "Griechenland", "tr": "Türkei",
    "uk": "Vereinigtes Königreich", "ie": "Irland", "us": "USA", "ca": "Kanada",
    "au": "Australien", "jp": "Japan", "br": "Brasilien", "mx": "Mexiko", "in": "Indien",
    "int": "International",
}

# Curated Free-TV list; its entries are grouped by country names
FREE_TV_URL = "https://raw.githubusercontent.com/Free-TV/IPTV/master/playlist.m3u8"
# (every country of TV_COUNTRIES that Free-TV lists; up to 0.6 the countries from "cz" on
# were missing, so their Free-TV streams never appeared)
FREE_TV_GROUPS: dict[str, tuple[str, ...]] = {
    "de": ("Germany",), "at": ("Austria",), "ch": ("Switzerland",), "uk": ("UK", "United Kingdom"),
    "ie": ("Ireland",), "fr": ("France",), "it": ("Italy",), "es": ("Spain",), "nl": ("Netherlands",),
    "be": ("Belgium",), "lu": ("Luxembourg",), "dk": ("Denmark",), "se": ("Sweden",), "no": ("Norway",),
    "fi": ("Finland",), "pl": ("Poland",), "pt": ("Portugal",), "us": ("USA", "United States"),
    "cz": ("Czech Republic", "Czechia"), "gr": ("Greece",), "tr": ("Turkey", "Türkiye"), "ca": ("Canada",),
    "au": ("Australia",), "jp": ("日本 / Japan", "Japan"), "br": ("Brazil",), "mx": ("Mexico",), "in": ("India",),
}

# Kodinerds IPTV (curated German list of free-to-air TV and radio streams); its entries are
# grouped as "IPTV-DE" / "Radio-DE" (the codes are mostly ISO, with two exceptions)
KODINERDS_TV_URL = "https://raw.githubusercontent.com/jnk22/kodinerds-iptv/master/iptv/clean/clean_tv.m3u"
KODINERDS_RADIO_URL = "https://raw.githubusercontent.com/jnk22/kodinerds-iptv/master/iptv/clean/clean_radio.m3u"
KODINERDS_CODES = {"sw": "se", "gb": "uk"}   # list code → code of TV_COUNTRIES

# iptv-org categories offered in the TV page
TV_CATEGORIES = {
    "news": "Nachrichten", "documentary": "Dokumentation", "music": "Musik",
    "kids": "Kinder", "science": "Wissenschaft", "culture": "Kultur", "sports": "Sport",
    "education": "Bildung", "weather": "Wetter", "movies": "Filme",
}


@dataclass
class Station:
    """A radio or TV station (sent to the UI as dict)."""

    name: str
    url: str                    # stream URL (or "srg:<urn>", resolved on playback)
    kind: str = "radio"         # radio | tv
    country: str = ""
    tags: str = ""
    logo: str = ""
    codec: str = ""
    bitrate: int = 0
    uuid: str = ""
    group: str = ""
    epg_id: str = ""            # channel ID for the programme guide (tvg-id)
    user_agent: str = ""        # special request headers from the station list
    referrer: str = ""
    popularity: int = 0         # for sorting (clicks + votes on radio-browser)
    source: str = ""            # list the entry comes from (radio-browser, iptv-org, Free-TV …)
    # further streams of the same station ({url, user_agent, referrer}); the player tries
    # them in order when the main stream fails
    alternatives: list = field(default_factory=list)
    # all streams of the station (see group_stations): [{name, url, user_agent, referrer,
    # source, codec, bitrate, tags}]; the first one is the station's own url
    streams: list = field(default_factory=list)
    key: str = ""               # stable ID of the station (default stream, hiding)

    def stream_info(self) -> dict:
        """This entry as one stream of a grouped station."""
        return {"name": self.name, "url": self.url, "user_agent": self.user_agent, "referrer": self.referrer,
                "source": self.source, "codec": self.codec, "bitrate": self.bitrate, "tags": self.tags}

    def to_dict(self) -> dict:
        """All fields as dict (JSON for the UI)."""
        return asdict(self)


def _get(url: str, timeout: float = TIMEOUT) -> bytes:
    """GET request with the app's user agent (default fetch function of this module)."""
    return net.http_get(url, timeout=timeout)


# --------------------------------------------------------------------------- radio

class RadioBrowser:
    """Client for the radio-browser.info API with automatic server selection."""

    def __init__(self) -> None:
        self._server: str | None = None      # last server that answered
        self._servers: list[str] = []
        self._servers_time = 0.0             # time of the last server list update

    def servers(self) -> list[str]:
        """Available API servers in random order (cached for one hour)."""
        if self._servers and time.time() - self._servers_time < 3600:
            return list(self._servers)
        hosts: list[str] = []
        try:   # 1. official server list
            data = json.loads(_get("https://all.api.radio-browser.info/json/servers", timeout=8))
            hosts = [d["name"] for d in data if isinstance(d, dict) and d.get("name")]
        except Exception:
            pass
        if not hosts:   # 2. DNS – only names that can be resolved again (reverse lookup fails on macOS)
            try:
                for info in socket.getaddrinfo("all.api.radio-browser.info", 443, proto=socket.IPPROTO_TCP):
                    try:
                        name = socket.gethostbyaddr(info[4][0])[0]
                        socket.getaddrinfo(name, 443, proto=socket.IPPROTO_TCP)
                        hosts.append(name)
                    except OSError:
                        pass
            except OSError:
                pass
        hosts = list(dict.fromkeys(hosts))   # remove duplicates, keep order
        random.shuffle(hosts)                # spread the load as the API documentation asks
        self._servers = hosts + [h for h in RADIO_BROWSER_FALLBACK if h not in hosts]
        self._servers_time = time.time()
        return list(self._servers)

    def _request(self, path: str, params: dict | None = None):
        """JSON request to the last working server, then to the others in turn."""
        query = "?" + urllib.parse.urlencode(params) if params else ""
        candidates = list(dict.fromkeys(([self._server] if self._server else []) + self.servers()))
        errors: list[str] = []
        for host in candidates:
            try:
                data = json.loads(_get(f"https://{host}/json/{path}{query}"))
                self._server = host
                return data
            except Exception as exc:  # try the next server
                errors.append(f"{host}: {getattr(exc, 'reason', exc)}")
                if host == self._server:
                    self._server = None
        raise ConnectionError("Radio-Browser nicht erreichbar (" + "; ".join(errors[:3])
                              + (f" … und {len(errors) - 3} weitere" if len(errors) > 3 else "") + ")")

    @staticmethod
    def _to_station(d: dict) -> Station:
        """Converts a radio-browser station record."""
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
            popularity=int(d.get("clickcount") or 0) + 10 * int(d.get("votes") or 0),
            source="radio-browser",
        )

    def search(self, name: str = "", country: str = "", tag: str = "", limit: int = 200) -> list[Station]:
        """Searches stations by name, country code and/or tag (most popular first)."""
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
        """The most-clicked stations (of a country, if given)."""
        if country:
            return self.search(country=country, limit=limit)
        data = self._request(f"stations/topclick/{limit}", {"hidebroken": "true"})
        return [self._to_station(d) for d in data]

    def count_click(self, uuid: str) -> None:
        """Reports that a station is played (requested by the radio-browser project for its statistics)."""
        if uuid:
            try:
                self._request(f"url/{uuid}")
            except ConnectionError:
                pass


# --------------------------------------------------------------------------- TV

# Markers in station lists (e.g. Free-TV): Ⓖ geo-blocked, Ⓢ not around the clock, Ⓨ YouTube
_MARKERS = {"Ⓖ": "Geoblocking", "Ⓢ": "nicht rund um die Uhr", "Ⓨ": "YouTube"}
_CIRCLED_RE = re.compile("[\u24b6-\u24e9]")   # all circled letters Ⓐ…ⓩ
# YouTube pages are not directly playable streams
_UNPLAYABLE_RE = re.compile(r"^https?://(www\.)?(youtube\.com|youtu\.be)/", re.IGNORECASE)


# --- recognising radio stations in TV lists -------------------------------------------------
_RADIO_URL_RE = re.compile(
    r"(streamtheworld\.com|sharp-stream\.com|icecast|shoutcast|radiohost|laut\.fm|streams\.radio|"
    r"radioplayer|/listen(\.|/|$)|;stream|\.(mp3|aac|ogg|opus|pls)(\?|$))", re.IGNORECASE)
_RADIO_NAME_RE = re.compile(r"\b(radio|fm|hörfunk|webradio)\b", re.IGNORECASE)
_TV_NAME_RE = re.compile(r"\b(tv|television|televisión|télévision|tele|fernsehen|visual|video|kanal|channel)\b",
                         re.IGNORECASE)
# TV broadcasters with "Radio" in their name
_TV_BROADCASTERS = ("radiobremen", "radiotelevision", "radiotelevizija", "radiotelevisione", "radiocanada",
                    "radiotelevisao")


def looks_like_radio(name: str, url: str) -> bool:
    """True if an entry of a TV list is probably a pure radio station.

    TV lists contain quite a few audio-only streams. TV hints (name, resolution
    like "(720p)", "tv"/"video" in the path) win over radio hints.
    """
    if normalize_name(name).startswith(_TV_BROADCASTERS):
        return False
    path = url.split("?", 1)[0].lower()
    tv_hint = (bool(_TV_NAME_RE.search(name)) or bool(re.search(r"\(\d{3,4}p\)", name))   # "(720p)" = picture
               or "tv" in path.split("//", 1)[-1].split("/", 1)[-1] or "video" in path)
    if tv_hint:
        return False
    return bool(_RADIO_URL_RE.search(url) or _RADIO_NAME_RE.search(name))


def stations_from_m3u(text: str, kind: str = "tv", country: str = "", source: str = "") -> list[Station]:
    """Converts an IPTV M3U list into stations (radio entries in TV lists are re-labelled)."""
    result = []
    for e in parse_m3u(text):
        if "://" not in e.url or _UNPLAYABLE_RE.match(e.url):
            continue   # YouTube pages are not directly playable streams
        raw = e.title or e.attrs.get("tvg-name", "") or e.url
        notes = [label for mark, label in _MARKERS.items() if mark in raw]
        name = _CIRCLED_RE.sub("", raw).strip()
        tags = ", ".join([t for t in e.group.split(";") if t] + notes)
        entry_kind = "radio" if kind == "tv" and looks_like_radio(name, e.url) else kind
        if entry_kind != kind:
            notes.append("Radio")
            tags = ", ".join([t for t in e.group.split(";") if t] + notes)
        result.append(Station(
            name=name, url=e.url, kind=entry_kind, country=country or e.attrs.get("tvg-country", "").lower(),
            logo=e.logo, group=e.group, tags=tags, uuid=e.attrs.get("tvg-id", ""),
            epg_id=e.attrs.get("tvg-id", ""),
            user_agent=e.attrs.get("vlc:http-user-agent", "") or e.attrs.get("http-user-agent", ""),
            referrer=e.attrs.get("vlc:http-referrer", "") or e.attrs.get("http-referrer", ""),
            source=source,
        ))
    return result


# EPG addresses in the #EXTM3U header (both spellings are common)
_EPG_HEADER_RE = re.compile(r'(?:x-tvg-url|url-tvg)="([^"]+)"', re.IGNORECASE)


def m3u_epg_urls(text: str) -> list[str]:
    """EPG addresses (XMLTV) from the header of an M3U list (#EXTM3U x-tvg-url="…")."""
    head = next((line for line in text.splitlines()[:5] if line.startswith("#EXTM3U")), "")
    urls: list[str] = []
    for m in _EPG_HEADER_RE.findall(head):
        urls += [u.strip() for u in m.split(",") if u.strip().startswith(("http://", "https://"))]
    return urls


def fetch_iptv_org_country(code: str) -> list[Station]:
    """iptv-org list of a country."""
    text = _get(IPTV_COUNTRY_URL.format(code=code)).decode("utf-8", errors="replace")
    return stations_from_m3u(text, "tv", code, "iptv-org")


def fetch_free_tv(code: str) -> list[Station]:
    """Curated list of free-to-air channels (github.com/Free-TV/IPTV), filtered by country."""
    groups = FREE_TV_GROUPS.get(code)
    if not groups:
        return []
    text = _get(FREE_TV_URL).decode("utf-8", errors="replace")
    return filter_free_tv(stations_from_m3u(text, "tv", code, "Free-TV"), groups)


def filter_free_tv(stations: list[Station], groups: tuple[str, ...]) -> list[Station]:
    """Keeps the stations whose (first) group is one of the country names."""
    wanted = {g.lower() for g in groups}
    return [s for s in stations if s.group.split(";")[0].strip().lower() in wanted]


def kodinerds_country(group: str) -> str:
    """Country code of a Kodinerds group ("IPTV-DE" → "de", "Radio-UK" → "uk", "IPTV-SW" → "se")."""
    code = group.split("-", 1)[-1].strip().lower() if "-" in group else ""
    return KODINERDS_CODES.get(code, code)


def kodinerds_stations(text: str, kind: str) -> list[Station]:
    """Entries of a Kodinerds list with the country taken from their group."""
    stations = stations_from_m3u(text, kind, source="Kodinerds")
    for st in stations:
        st.kind = kind              # the radio list has no pictures, the TV list no pure radios
        st.country = kodinerds_country(st.group)
        st.tags = ""                # the group ("IPTV-DE") is no category
    return stations


def fetch_kodinerds(kind: str, code: str = "") -> list[Station]:
    """Kodinerds TV or radio list, filtered by country code (all entries without code)."""
    text = _get(KODINERDS_TV_URL if kind == "tv" else KODINERDS_RADIO_URL).decode("utf-8", errors="replace")
    stations = kodinerds_stations(text, kind)
    code = code.lower()
    code = "uk" if code == "gb" else code
    return [s for s in stations if s.country == code] if code else stations


# --------------------------------------------------------------------------- grouping streams

# Additions in names that only describe a stream, not the station: resolution "(720p)",
# remarks "[Geo-blocked]", "[Not 24/7]" and a trailing quality word ("Das Erste HD")
_STREAM_NOTE_RE = re.compile(r"\s*(\(\d{3,4}[pi]\)|\[[^\]]*\])")
_TRAILING_QUALITY_RE = re.compile(r"\s+(hd|sd|fhd|uhd|4k)$", re.IGNORECASE)


def display_name(name: str) -> str:
    """Station name without stream remarks ("Das Erste HD (1080p) [Geo-blocked]" → "Das Erste")."""
    clean = _STREAM_NOTE_RE.sub("", name).strip()
    while True:
        shorter = _TRAILING_QUALITY_RE.sub("", clean).strip()
        if shorter == clean or not shorter:
            return clean
        clean = shorter


def channel_id(epg_id: str) -> str:
    """Channel part of a tvg-id ("WDRFernsehen.de@Koeln" → "wdrfernsehen.de").

    iptv-org gives every feed of a channel (regions, languages, qualities) the same
    channel ID with a different "@feed"; Kodinerds and Free-TV use the same IDs.
    """
    return epg_id.split("@", 1)[0].strip().lower()


def _country_key(country: str) -> str:
    country = (country or "").strip().lower()
    return "uk" if country == "gb" else country


def _group_name(names: list[str]) -> str:
    """Display name of a group: the words all its names share at the start, if there are
    any ("WDR Aachen", "WDR Bonn" → "WDR"), otherwise the shortest name."""
    clean = [display_name(n) for n in names if display_name(n)]
    if not clean:
        return names[0] if names else ""
    tokens = [name_tokens(n) for n in clean]
    common = 0
    while all(len(t) > common for t in tokens) and len({t[common] for t in tokens}) == 1:
        common += 1
    shortest = min(clean, key=lambda n: (len(name_tokens(n)), len(n)))
    if common == 0 or common >= len(name_tokens(shortest)):
        return shortest
    # the words of the shortest name that make up the common tokens
    words, count = [], 0
    for word in shortest.split():
        if count >= common:
            break
        words.append(word)
        count += len(name_tokens(word))
    return " ".join(words).rstrip(" -–:,") or shortest


def group_stations(*lists: list[Station]) -> list[Station]:
    """Combines the entries of station lists into one station per station.

    Two entries belong to the same station if

    * their names are equal apart from spelling, quality and remarks ("ZDF HD (720p)" and
      "ZDF") within the same country, or
    * they carry the same channel ID (tvg-id without "@feed"): regional, language and
      quality variants of one channel ("WDR Köln HD", "WDR Aachen HD").

    Names alone never join different stations with a common prefix: "BBC One"/"BBC Two"
    and "WDR 3"/"WDR 5" stay apart, their normalized names and channel IDs differ.
    The streams keep the order of the lists (the first list wins as default stream); an
    address listed twice for a station is kept once, and an entry that only repeats the
    address of an earlier station under another name is left out.
    """
    entries = [st for lst in lists for st in lst if st.url]

    # union-find over the entries, linked by name key and channel ID
    parent = list(range(len(entries)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    owner: dict[str, int] = {}
    for i, st in enumerate(entries):
        keys = []
        name = normalize_name(st.name)
        if name:
            keys.append(f"n:{st.kind}:{_country_key(st.country)}:{name}")
        cid = channel_id(st.epg_id)
        if cid:
            keys.append(f"i:{st.kind}:{cid}")
        for k in keys:
            if k in owner:
                a, b = find(owner[k]), find(i)
                if a != b:
                    parent[max(a, b)] = min(a, b)   # the earlier entry stays the root
            else:
                owner[k] = i

    groups: dict[int, list[Station]] = {}
    for i, st in enumerate(entries):
        groups.setdefault(find(i), []).append(st)

    result = []
    seen_urls: set[str] = set()
    for members in groups.values():   # dicts keep insertion order: order of first appearance
        # an address listed twice for a station is kept once; a station whose addresses all
        # belong to stations before it is the same stream under another name: dropped
        unique = list({m.url: m for m in reversed(members)}.values())[::-1]
        if all(m.url in seen_urls for m in unique):
            continue
        seen_urls.update(m.url for m in unique)
        members = unique
        first = members[0]
        ids = sorted({channel_id(m.epg_id) for m in members if channel_id(m.epg_id)})
        names = sorted({normalize_name(m.name) for m in members if normalize_name(m.name)})
        key = f"{first.kind}:" + (f"id:{ids[0]}" if ids else f"{_country_key(first.country)}:{names[0] if names else first.url}")
        station = Station(
            name=_group_name([m.name for m in members]), url=first.url, kind=first.kind,
            country=next((m.country for m in members if m.country), ""),
            tags=first.tags, logo=next((m.logo for m in members if m.logo), ""),
            codec=first.codec, bitrate=first.bitrate, uuid=first.uuid,
            group=first.group, epg_id=next((m.epg_id for m in members if m.epg_id), ""),
            user_agent=first.user_agent, referrer=first.referrer,
            popularity=max(m.popularity for m in members), source=first.source,
            streams=[m.stream_info() for m in members], key=key,
        )
        station.alternatives = [{"url": m.url, "user_agent": m.user_agent, "referrer": m.referrer}
                                for m in members[1:]]
        result.append(station)
    return result


# Older name, kept for callers that only want one entry per station
merge_stations = group_stations


# Stations missing from the lists whose streams may be reachable with the same scheme as
# listed stations (e.g. SAT.1 next to SAT.1 Gold at the Slovak cable operator Antik).
# They only appear if one of the addresses actually answers.
# Format: country → [(name, EPG ID, candidate URLs)]
TV_CANDIDATES: dict[str, list[tuple[str, str, tuple[str, ...]]]] = {
    "de": [
        ("SAT.1", "SAT1.de@SD", (
            "https://dash4.antik.sk/live/test_sat_eins_tizen/playlist.m3u8",
            "https://dash2.antik.sk/live/test_sat_eins_tizen/playlist.m3u8",
            "https://dash4.antik.sk/live/test_sat1_tizen/playlist.m3u8",
        )),
    ],
}


def _is_playlist(url: str, get=None) -> bool:
    """True if the URL answers with an HLS playlist."""
    try:
        data = (get or (lambda u: _get(u, timeout=6)))(url)
    except Exception:
        return False
    return data[:7] == b"#EXTM3U"


def probe_candidates(code: str, present: list[Station], get=None) -> list[Station]:
    """Checks the candidates of a country; returns the reachable stations not listed yet."""
    from concurrent.futures import ThreadPoolExecutor

    have = {normalize_name(s.name) for s in present}
    wanted = [c for c in TV_CANDIDATES.get(code, []) if normalize_name(c[0]) not in have]
    if not wanted:
        return []

    def check(cand: tuple[str, str, tuple[str, ...]]) -> Station | None:
        name, epg_id, urls = cand
        for url in urls:
            if _is_playlist(url, get):
                return Station(name=name, url=url, kind="tv", country=code, epg_id=epg_id, uuid=epg_id, source="Weiterverbreitung",
                               tags="Weiterverbreitung")
        return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        return [st for st in pool.map(check, wanted) if st]


def fetch_tv_country(code: str) -> list[Station]:
    """iptv-org country list, grouped with the Free-TV and Kodinerds lists (if reachable).

    iptv-org comes first (as in the first versions): for stations in several lists its
    stream is the default; the streams of the other lists – Free-TV often only has
    addresses released for the home country – follow as further streams of the station.
    """
    lists, errors = [], []
    for fetch in (fetch_iptv_org_country, fetch_free_tv, lambda c: fetch_kodinerds("tv", c)):
        try:
            lists.append(fetch(code))
        except Exception as exc:  # one source may fail
            errors.append(exc)
    if not lists:
        raise errors[0]
    candidates = probe_candidates(code, [st for lst in lists for st in lst])
    stations = group_stations(*lists, candidates)
    stations.sort(key=lambda s: s.name.lower())
    return stations


def fetch_tv_category(code: str) -> list[Station]:
    """iptv-org list of a category (news, music …)."""
    text = _get(IPTV_CATEGORY_URL.format(code=code)).decode("utf-8", errors="replace")
    stations = group_stations(stations_from_m3u(text, "tv", source="iptv-org"))
    stations.sort(key=lambda s: s.name.lower())
    return stations


def fetch_m3u_url(url: str, kind: str = "tv") -> tuple[list[Station], list[str]]:
    """Loads an M3U list; returns its stations and the EPG addresses given in it."""
    text = _get(url).decode("utf-8", errors="replace")
    return group_stations(stations_from_m3u(text, kind, source="M3U")), m3u_epg_urls(text)


# --------------------------------------------------------------------------- comparing names

# Transliteration of common accented letters (used for name comparison only)
_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "é": "e", "è": "e", "á": "a",
                          "í": "i", "ó": "o", "ú": "u", "ñ": "n"})
# Quality suffixes and bracketed additions that do not identify a station
# (only remarks in square brackets and resolutions in parentheses: "(Berlin)" in
# "Radio X (Berlin)" names a different station than "Radio X (München)")
_QUALITY_RE = re.compile(r"\[.*?\]|\(\s*\d{3,4}[pi]\s*\)|\b(hd|sd|fhd|uhd|4k|720p|1080p)\b", re.IGNORECASE)


def name_tokens(name: str) -> list[str]:
    """Lower-case words of a station name without quality suffixes and "@…" (EPG IDs)."""
    text = name.split("@")[0].lower().translate(_UMLAUTS)
    text = _QUALITY_RE.sub(" ", text)
    return re.findall(r"[a-z0-9]+", text)


def normalize_name(name: str) -> str:
    """Comparison key: "Das Erste HD", "das-erste" and "DasErste.de@SD" become comparable."""
    return "".join(name_tokens(name))


# --------------------------------------------------------------------------- radio collections

@dataclass(frozen=True)
class Collection:
    """A hand-picked group of radio stations, resolved via radio-browser."""

    key: str
    label: str
    country: str                    # ISO code for radio-browser (DE, GB, IE)
    names: tuple[str, ...] = ()     # stations searched by name
    tags: tuple[str, ...] = ()      # additionally all stations with these tags


# Collections offered in the radio page
RADIO_COLLECTIONS: dict[str, Collection] = {c.key: c for c in (
    Collection("de-campus", "Hochschulradios (Deutschland)", "DE", (
        "Radio Q", "CT das radio", "Hertz 87.9", "eldoradio*", "Campus FM", "Hochschulradio Düsseldorf",
        "Hochschulradio Aachen", "radius 92.1", "Kanal C", "Radio Mephisto 97.6", "Campusradio Jena",
        "radio 98eins", "M94.5", "UniRadio Berlin-Brandenburg",
    ), ("hochschulradio", "campusradio", "uniradio", "campus radio", "college radio", "student radio")),
    Collection("de-local-nrw", "Lokalradios NRW", "DE", (
        "Antenne Münster", "Radio WAF", "Radio Kiepenkerl", "Radio RST", "Radio WMW", "Radio Emscher Lippe",
        "Radio Bielefeld", "Radio Gütersloh", "Radio Hochstift", "Radio Lippe", "Radio Herford",
        "Radio Westfalica", "Radio Essen", "Radio Bochum", "Radio Duisburg", "Radio 91.2", "Radio Herne",
        "Radio Hagen", "Radio Mülheim", "Radio Oberhausen", "Radio Ennepe Ruhr", "Radio Vest",
        "Radio Köln", "Radio Bonn/Rhein-Sieg", "Radio Erft", "Radio Berg", "Radio Leverkusen",
        "Radio Wuppertal", "Radio RSG", "Radio Neandertal", "Radio 90,1", "Radio Euskirchen", "Radio Rur",
        "Antenne AC", "Radio Sauerland", "Radio MK", "Radio Siegen", "Radio Lippewelle Hamm",
        "Antenne Unna", "Antenne Düsseldorf", "Antenne Niederrhein", "Radio K.W.",
    )),
    Collection("de-regional", "Landes- & Regionalprogramme (Deutschland)", "DE", (
        "1LIVE", "WDR 2", "WDR 4", "WDR 5", "WDR 3", "COSMO", "NDR 2", "NDR 1 Niedersachsen", "N-JOY",
        "Bayern 1", "Bayern 3", "BR-Klassik", "Antenne Bayern", "Rock Antenne", "SWR1 Baden-Württemberg",
        "SWR3", "DASDING", "hr1", "hr3", "YOU FM", "radioeins", "Fritz", "Antenne Brandenburg", "MDR JUMP",
        "MDR Sachsen", "SPUTNIK", "Radio Bremen Eins", "Bremen Vier", "SR 1", "Radio Hamburg", "radio ffn",
        "Hit-Radio Antenne", "Antenne Niedersachsen", "R.SH", "delta radio", "Radio SAW", "Radio PSR",
        "bigFM", "Radio Regenbogen", "Antenne 1", "Radio BOB!", "egoFM", "energy München",
        "Deutschlandfunk", "Deutschlandfunk Kultur", "Deutschlandfunk Nova", "Radio Teddy",
    )),
    Collection("ie", "Irland", "IE", (
        "RTÉ Radio 1", "RTÉ 2FM", "RTÉ lyric fm", "RTÉ Raidió na Gaeltachta", "RTÉ Pulse", "RTÉ Gold",
        "Today FM", "Newstalk", "Spin 1038", "Spin South West", "FM104", "98FM", "Q102", "Classic Hits",
        "Radio Nova", "Sunshine 106.8", "Radio Kerry", "Cork's 96FM", "Cork's Red FM", "Galway Bay FM",
        "WLR FM", "Highland Radio", "LMFM", "Raidió Rí-Rá", "Beat 102 103", "iRadio", "Shannonside",
        "Midwest Radio", "KCLR 96FM", "Tipp FM", "Clare FM", "Live 95", "Ocean FM", "Radio Kilkenny",
        "Dublin City FM", "Near FM", "Flirt FM", "UCC 98.3FM", "Wired FM",
    )),
    Collection("uk", "Vereinigtes Königreich", "GB", (
        "BBC Radio 1", "BBC Radio 1Xtra", "BBC Radio 2", "BBC Radio 3", "BBC Radio 4", "BBC Radio 4 Extra",
        "BBC Radio 5 Live", "BBC Radio 6 Music", "BBC World Service", "BBC Asian Network",
        "BBC Radio Scotland", "BBC Radio Ulster", "BBC Radio Wales", "BBC Radio Cymru", "BBC Radio London",
        "BBC Radio Manchester", "Absolute Radio", "Absolute 80s", "Classic FM", "Capital FM", "Heart",
        "LBC", "Kiss", "Smooth Radio", "Magic Radio", "Times Radio", "Radio X", "talkSPORT",
        "Greatest Hits Radio", "Jazz FM", "Scala Radio", "Virgin Radio UK", "Boom Radio", "Gold Radio",
        "Union JACK", "Kerrang! Radio", "Planet Rock", "Radio Caroline", "Resonance FM", "NTS Radio",
    )),
    Collection("uk-ie-student", "Studentenradios (UK & Irland)", "GB", (
        "URN", "Fuse FM", "Smoke Radio", "Xpress Radio", "Burn FM", "Radio DUR", "Cam FM", "Oxide Radio",
        "IC Radio", "Fresh Air Radio", "University Radio York", "Radio Warwick", "LSR", "Spark Sunderland",
        "Subcity Radio", "Demon FM", "Storm FM", "1449AM URB",
    ), ("student radio", "college radio", "university radio")),
)}


def best_match(wanted: str, candidates: list[Station]) -> Station | None:
    """Picks the best matching station from search results (exact name before partial match, then popularity)."""
    target, want = normalize_name(wanted), name_tokens(wanted)
    if not target:
        return None
    scored = []
    for st in candidates:
        name, have = normalize_name(st.name), name_tokens(st.name)
        if not name or not st.url:
            continue
        n = len(want)
        if name == target:
            rank = 0                                   # same name (ignoring spaces/punctuation)
        elif have[:n] == want:
            rank = 1                                   # "Radio Q" → "Radio Q 90.9", not "Radio Queen"
        elif any(have[i:i + n] == want for i in range(1, len(have) - n + 1)):
            rank = 2                                   # whole words in the middle of the name
        else:
            continue
        scored.append((rank, -st.popularity, len(name), st))
    scored.sort(key=lambda t: t[:3])
    return scored[0][3] if scored else None


def fetch_collection(radio: RadioBrowser, col: Collection, workers: int = 6) -> list[Station]:
    """Resolves a collection via radio-browser (named stations first, then tags), in parallel."""
    from concurrent.futures import ThreadPoolExecutor

    errors: list[Exception] = []

    def by_name(name: str) -> Station | None:
        try:
            return best_match(name, radio.search(name=name, country=col.country, limit=30))
        except Exception as exc:
            errors.append(exc)
            return None

    def by_tag(tag: str) -> list[Station]:
        try:
            return radio.search(tag=tag, country=col.country, limit=100)
        except Exception as exc:
            errors.append(exc)
            return []

    with ThreadPoolExecutor(max_workers=workers) as pool:
        named = [st for st in pool.map(by_name, col.names) if st is not None]
        tagged = [st for lst in pool.map(by_tag, col.tags) for st in lst]
    tagged.sort(key=lambda st: -st.popularity)
    stations = group_stations(named, tagged)
    for st in stations:
        st.group = col.label
    if not stations and errors:
        raise ConnectionError(f"Radio-Browser nicht erreichbar: {errors[0]}")
    return stations


# --------------------------------------------------------------------------- SRG SSR (Switzerland)
# Official live streams of SRF, RTS and RSI via the public interface of the Play
# services. The streams are only available in Switzerland (geo-blocking).

SRG_API = "https://il.srgssr.ch/integrationlayer/2.0"
SRG_TOKEN_URL = "https://tp.srgssr.ch/akahd/token?acl=*"
# Business units: German-, French- and Italian-speaking Switzerland
SRG_UNITS = {"srf": "SRF", "rts": "RTS", "rsi": "RSI"}


def fetch_srg_livestreams(get=_get) -> list[Station]:
    """Live TV streams of all SRG units; the URL "srg:<urn>" is resolved on playback."""
    stations, errors = [], []
    for bu, label in SRG_UNITS.items():
        try:
            data = json.loads(get(f"{SRG_API}/{bu}/mediaList/video/livestreams.json"))
        except Exception as exc:
            errors.append(exc)
            continue
        for media in data.get("mediaList", []):
            urn = media.get("urn")
            if not urn:
                continue
            stations.append(Station(
                name=media.get("title") or urn, url=f"srg:{urn}", kind="tv", country="ch",
                logo=media.get("imageUrl", ""), tags=f"{label}, SRG SSR, nur in der Schweiz",
                group=label, epg_id=media.get("title", ""), source="SRG SSR",
            ))
    if not stations and errors:
        raise ConnectionError(f"SRG-Schnittstelle nicht erreichbar: {errors[0]}")
    return stations


def resolve_srg(urn: str, get=_get) -> str:
    """Determines the current HLS address (without DRM) of an SRG live stream.

    Raises PermissionError if the stream is geo-blocked or only offered with DRM.
    """
    comp = json.loads(get(f"{SRG_API}/mediaComposition/byUrn/{urn}.json"))
    chapters = comp.get("chapterList") or []
    chapter = next((c for c in chapters if c.get("urn") == comp.get("chapterUrn")), chapters[0] if chapters else {})
    blocked = chapter.get("blockReason")
    if blocked:
        raise PermissionError("Dieser Sender ist nur in der Schweiz verfügbar." if blocked == "GEOBLOCK"
                              else f"Sender nicht verfügbar ({blocked}).")
    resources = [r for r in chapter.get("resourceList", [])
                 if r.get("protocol") in ("HLS", "HLS-DVR") and not r.get("drmList")]
    if not resources:
        raise PermissionError("Dieser Sender wird nur mit Kopierschutz angeboten.")
    resources.sort(key=lambda r: {"HD": 0, "SD": 1}.get(r.get("quality"), 2))   # best quality first
    url = resources[0]["url"]
    if resources[0].get("tokenType") == "AKAMAI":   # the CDN requires a short-lived token
        token = json.loads(get(SRG_TOKEN_URL)).get("token", {}).get("authparams")
        if token:
            url += ("&" if "?" in url else "?") + token
    return url
