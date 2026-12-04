"""Combined search in broadcaster libraries and video portals.

Sources with freely accessible search:

* MediathekViewWeb – searches the libraries of ARD (incl. regional broadcasters), ZDF,
  ORF, SRF, 3sat, ARTE, KiKA, phoenix, DW, funk and others and returns direct video URLs.
* YouTube (via yt-dlp), Dailymotion, Internet Archive and PeerTube (SepiaSearch).

Every source returns entries in the same format; errors of one source do not affect the others.
"""

from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from mediaverse.core import net

TIMEOUT = 15   # seconds per request
LIMIT = 25     # results per source

# Source keys and their German labels for the UI
SOURCES = {
    "mediathek": "Mediatheken (ARD, ZDF, ORF, SRF, 3sat, ARTE …)",
    "youtube": "YouTube",
    "dailymotion": "Dailymotion",
    "archive": "Internet Archive",
    "peertube": "PeerTube",
}

# Performs a request and returns the body (replaceable in tests)
Fetch = Callable[[urllib.request.Request], bytes]


def _fetch(req: urllib.request.Request) -> bytes:
    """Default fetch function: request with the shared SSL context."""
    with net.urlopen(req, timeout=TIMEOUT) as resp:
        return resp.read()


def _get_json(fetch: Fetch, url: str, data: bytes | None = None, content_type: str = "application/json") -> dict:
    """GET (or POST if ``data`` is given) request returning parsed JSON."""
    headers = {"User-Agent": net.USER_AGENT, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = content_type
    return json.loads(fetch(urllib.request.Request(url, data=data, headers=headers)).decode("utf-8"))


def _date(ts: float | int | None) -> str:
    """Unix time → German date "31.12.2026" (empty if unknown)."""
    if not ts:
        return ""
    try:
        return time.strftime("%d.%m.%Y", time.localtime(float(ts)))
    except (OverflowError, OSError, ValueError):
        return ""


def _iso_date(value: str | None) -> str:
    """ISO date "2026-12-31…" → "31.12.2026" (empty if the value is not an ISO date)."""
    if not isinstance(value, str) or len(value) < 10:
        return ""
    parts = value[:10].split("-")
    # Free-text dates like "ca. 1950-1960" (Internet Archive) used to raise a
    # ValueError here, which made the whole source fail.
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return ""
    y, m, d = parts
    return f"{d}.{m}.{y}"


def result(source: str, title: str, url: str, **extra) -> dict:  # noqa: ANN003
    """A search result in the common format; empty ``extra`` values keep the defaults."""
    entry = {"source": source, "title": title or url, "url": url, "subtitle": "", "duration": None, "date": "",
             "thumbnail": None, "kind": "video", "stream": None, "description": ""}
    entry.update({k: v for k, v in extra.items() if v not in (None, "")})
    return entry


# --------------------------------------------------------------------------- sources

def search_mediathek(query: str, fetch: Fetch = _fetch, limit: int = LIMIT) -> list[dict]:
    """MediathekViewWeb: newest programmes whose title or topic matches (direct video URLs)."""
    body = {"queries": [{"fields": ["title", "topic"], "query": query}], "sortBy": "timestamp",
            "sortOrder": "desc", "future": False, "offset": 0, "size": limit}
    # The address can be replaced for tests (e2e tests use a local mock server)
    api = os.environ.get("MEDIAVERSE_MEDIATHEK_API") or "https://mediathekviewweb.de/api/query"
    # The API expects the JSON body with the content type text/plain
    data = _get_json(fetch, api, json.dumps(body).encode("utf-8"), "text/plain")
    if data.get("err"):
        raise RuntimeError(str(data["err"]))
    out = []
    for r in (data.get("result") or {}).get("results", []):
        video = r.get("url_video_hd") or r.get("url_video") or r.get("url_video_low")   # best quality first
        if not video:
            continue
        hls = ".m3u8" in video.split("?", 1)[0]
        stream = {"url": video, "audio_url": None, "protocol": "m3u8_native" if hls else "https",
                  "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a", "headers": {}, "is_live": False}
        out.append(result(
            "mediathek", r.get("title", ""), r.get("url_website") or video,
            subtitle=" · ".join(x for x in (r.get("channel"), r.get("topic")) if x),
            duration=r.get("duration") or None, date=_date(r.get("timestamp")),
            description=(r.get("description") or "")[:400], stream=stream, channel=r.get("channel")))
    return out


def search_youtube(query: str, fetch: Fetch = _fetch, limit: int = LIMIT) -> list[dict]:
    """YouTube search via yt-dlp ("ytsearchN:"); only the flat result list is fetched."""
    from mediaverse.core import online

    if not online.available():
        raise RuntimeError("yt-dlp ist nicht installiert")
    from yt_dlp import YoutubeDL

    params = online.ydl_params(extract_flat="in_playlist", noplaylist=False)
    with YoutubeDL(params) as ydl:
        info = ydl.extract_info(f"ytsearch{limit}:{query}", download=False)
    out = []
    for e in info.get("entries") or []:
        vid = e.get("id")
        if not vid or e.get("ie_key") not in (None, "Youtube"):
            continue
        thumbs = e.get("thumbnails") or []
        live = e.get("live_status") == "is_live"
        out.append(result(
            "youtube", e.get("title", ""), f"https://www.youtube.com/watch?v={vid}",
            subtitle=e.get("channel") or e.get("uploader") or "", duration=None if live else e.get("duration"),
            thumbnail=thumbs[-1].get("url") if thumbs else None, live=live or None))
    return out


def search_dailymotion(query: str, fetch: Fetch = _fetch, limit: int = LIMIT) -> list[dict]:
    """Dailymotion via its public REST API."""
    q = urllib.parse.urlencode({"search": query, "limit": limit, "sort": "relevance",
                                "fields": "id,title,duration,owner.screenname,thumbnail_360_url,url,"
                                          "created_time,onair"})
    data = _get_json(fetch, f"https://api.dailymotion.com/videos?{q}")
    return [result("dailymotion", v.get("title", ""), v.get("url") or f"https://www.dailymotion.com/video/{v['id']}",
                   subtitle=v.get("owner.screenname", ""), duration=v.get("duration") or None,
                   date=_date(v.get("created_time")), thumbnail=v.get("thumbnail_360_url"),
                   live=bool(v.get("onair")) or None)
            for v in data.get("list", []) if v.get("id")]


def search_archive(query: str, fetch: Fetch = _fetch, limit: int = LIMIT) -> list[dict]:
    """Internet Archive "advanced search": videos and audio, most downloaded first."""
    q = urllib.parse.urlencode([("q", f"({query}) AND mediatype:(movies OR audio)"), ("fl[]", "identifier"),
                                ("fl[]", "title"), ("fl[]", "creator"), ("fl[]", "date"), ("fl[]", "mediatype"),
                                ("rows", str(limit)), ("output", "json"), ("sort[]", "downloads desc")])
    data = _get_json(fetch, f"https://archive.org/advancedsearch.php?{q}")
    out = []
    for d in (data.get("response") or {}).get("docs", []):
        ident = d.get("identifier")
        if not ident:
            continue
        creator = d.get("creator")
        out.append(result(
            "archive", str(d.get("title") or ident), f"https://archive.org/details/{ident}",
            subtitle=", ".join(creator) if isinstance(creator, list) else (creator or ""),
            date=_iso_date(d.get("date")), thumbnail=f"https://archive.org/services/img/{ident}",
            kind="audio" if d.get("mediatype") == "audio" else "video"))
    return out


def search_peertube(query: str, fetch: Fetch = _fetch, limit: int = LIMIT) -> list[dict]:
    """PeerTube videos of all instances via the SepiaSearch index."""
    q = urllib.parse.urlencode({"search": query, "count": limit, "sort": "-match", "nsfw": "false"})
    data = _get_json(fetch, f"https://sepiasearch.org/api/v1/search/videos?{q}")
    out = []
    for v in data.get("data", []):
        url = v.get("url")
        if not url:
            continue
        thumb = v.get("thumbnailUrl")
        if not thumb and v.get("thumbnailPath"):   # relative path on the video's instance
            host = (v.get("account") or {}).get("host") or urllib.parse.urlparse(url).netloc
            thumb = f"https://{host}{v['thumbnailPath']}"
        account = v.get("account") or {}
        out.append(result(
            "peertube", v.get("name", ""), url,
            subtitle=account.get("displayName") or account.get("name") or "",
            duration=v.get("duration") or None, date=_iso_date(v.get("publishedAt")), thumbnail=thumb,
            live=bool(v.get("isLive")) or None))
    return out


# Search function per source key
SEARCHERS: dict[str, Callable[..., list[dict]]] = {
    "mediathek": search_mediathek,
    "youtube": search_youtube,
    "dailymotion": search_dailymotion,
    "archive": search_archive,
    "peertube": search_peertube,
}


def search(query: str, sources: list[str] | None = None, fetch: Fetch = _fetch) -> dict:
    """Searches the chosen sources in parallel; returns results and errors per source."""
    query = query.strip()
    if not query:
        return {"results": {}, "errors": {}}
    wanted = [s for s in (sources or list(SEARCHERS)) if s in SEARCHERS]
    results: dict[str, list[dict]] = {}
    errors: dict[str, str] = {}

    def run(src: str) -> None:
        try:
            results[src] = SEARCHERS[src](query, fetch)
        except Exception as exc:  # one source may fail
            results[src] = []
            errors[src] = str(exc) or exc.__class__.__name__

    with ThreadPoolExecutor(max_workers=len(wanted) or 1) as pool:
        list(pool.map(run, wanted))
    return {"results": {s: results.get(s, []) for s in wanted}, "errors": errors}
