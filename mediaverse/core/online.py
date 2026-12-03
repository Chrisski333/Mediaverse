"""Videoportale und Mediatheken (YouTube, Dailymotion, ARD, ZDF, ORF, NPO …) über yt-dlp.

Die Portale werden in der App als Webseite angezeigt; „In Mediaverse abspielen“ übergibt
die Adresse der Seite an yt-dlp, das die aktuellen Stream-Adressen ermittelt. Abgespielt
wird dann im eigenen Player (Warteschlange, Bild-in-Bild, Vollbild …).

Inhalte mit Kopierschutz (DRM, z. B. große Teile von NPO Start) kann yt-dlp nicht abspielen.
"""

from __future__ import annotations

import os
import re
import shutil
from functools import lru_cache

PORTALS = [
    {"key": "youtube", "label": "YouTube", "url": "https://www.youtube.com/", "kind": "video"},
    {"key": "dailymotion", "label": "Dailymotion", "url": "https://www.dailymotion.com/", "kind": "video"},
    {"key": "ardmediathek", "label": "ARD Mediathek", "url": "https://www.ardmediathek.de/", "kind": "video"},
    {"key": "ardsounds", "label": "ARD Sounds", "url": "https://www.ardsounds.de/", "kind": "audio"},
    {"key": "zdf", "label": "ZDF Mediathek", "url": "https://www.zdf.de/", "kind": "video"},
    {"key": "orfon", "label": "ORF ON", "url": "https://on.orf.at/", "kind": "video"},
    {"key": "npo", "label": "NPO Start", "url": "https://npo.nl/start", "kind": "video"},
]

# Bevorzugt H.264/AAC (kann Chromium direkt bzw. ffmpeg ohne Neukodierung verarbeiten),
# maximal 1080p und keine DASH-Segmentlisten.
FORMAT = ("bv*[vcodec^=avc1][height<=1080][protocol!*=dash]+ba[acodec^=mp4a][protocol!*=dash]"
          "/bv*[vcodec^=avc1][height<=1080][protocol!*=dash]+ba[protocol!*=dash]"
          "/b[vcodec^=avc1][height<=1080][protocol!*=dash]"
          "/bv*[height<=1080][protocol!*=dash]+ba[protocol!*=dash]"
          "/b[protocol!*=dash]/bv*+ba/b")


class OnlineError(Exception):
    pass


def available() -> bool:
    import importlib.util

    return importlib.util.find_spec("yt_dlp") is not None


def js_runtimes() -> dict:
    """JavaScript-Laufzeit für YouTube: Electron im Node-Modus (von der App übergeben) bzw. deno/node."""
    runtimes: dict = {}
    node = os.environ.get("MEDIAVERSE_NODE")
    if node and os.path.exists(node):
        runtimes["node"] = {"path": node}
    elif shutil.which("node"):
        runtimes["node"] = {}
    if shutil.which("deno"):
        runtimes["deno"] = {}
    return runtimes or {"deno": {}}


def ydl_params(**extra) -> dict:  # noqa: ANN003
    params = {
        "quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True,
        "format": FORMAT, "socket_timeout": 20, "js_runtimes": js_runtimes(),
        "extractor_retries": 1, "noprogress": True,
    }
    params.update(extra)
    return params


@lru_cache(maxsize=1)
def _extractors():
    from yt_dlp.extractor import gen_extractor_classes

    return [ie for ie in gen_extractor_classes() if ie.ie_key() != "Generic"]


def supported_site(url: str) -> str | None:
    """Name des passenden yt-dlp-Extraktors, falls die Seite bekanntermaßen abspielbar ist."""
    if not url.startswith(("http://", "https://")) or not available():
        return None
    for ie in _extractors():
        try:
            if ie.suitable(url) and ie.working():
                return ie.IE_NAME
        except Exception:
            continue
    return None


def _headers(fmt: dict, info: dict) -> dict:
    headers = dict(info.get("http_headers") or {})
    headers.update(fmt.get("http_headers") or {})
    return {k: v for k, v in headers.items() if k.lower() in ("user-agent", "referer", "origin", "cookie")}


def _stream_url(fmt: dict) -> str:
    proto = fmt.get("protocol") or ""
    if proto.startswith("m3u8") and fmt.get("manifest_url"):
        return fmt["manifest_url"]
    return fmt.get("url") or fmt.get("manifest_url") or ""


def build_item(info: dict, page_url: str) -> dict:
    """Wandelt das Ergebnis von yt-dlp in einen Eintrag für die Warteschlange um."""
    if info.get("_type") in ("playlist", "multi_video") or info.get("entries") is not None:
        raise OnlineError("Bitte eine einzelne Sendung bzw. ein einzelnes Video öffnen (keine Übersicht).")
    formats = info.get("requested_formats") or [info]
    video = next((f for f in formats if (f.get("vcodec") or "none") != "none"), None)
    audio = next((f for f in formats if f is not video and (f.get("acodec") or "none") != "none"), None)
    if video is None and audio is None:
        video = formats[0]            # Codecs unbekannt (z. B. einfache Webseiten): als Video behandeln
    main = video or audio
    url = _stream_url(main)
    if not url:
        raise OnlineError("Keine abspielbare Adresse gefunden.")
    kind = "video" if video is not None else "audio"
    stream = {
        "url": url,
        "audio_url": _stream_url(audio) if (audio is not None and video is not None) else None,
        "protocol": main.get("protocol") or "",
        "ext": main.get("ext") or "",
        "vcodec": (video or {}).get("vcodec") or "none",
        "acodec": ((audio or video) or {}).get("acodec") or "none",
        "headers": _headers(main, info),
        "is_live": bool(info.get("is_live")),
    }
    title = info.get("title") or info.get("fulltitle") or page_url
    if info.get("extractor_key") in ("Generic", "HTML5MediaEmbed"):
        title = re.sub(r" \(\d+\)$", "", title)     # „Titel (1)“ bei einfachen Webseiten
    return {
        "url": page_url,
        "title": title,
        "artist": info.get("channel") or info.get("uploader") or info.get("series") or "",
        "album": info.get("extractor_key") or "",
        "duration": None if info.get("is_live") else info.get("duration"),
        "cover": info.get("thumbnail"),
        "kind": kind,
        "online": True,
        "stream": stream,
        "webpage_url": info.get("webpage_url") or page_url,
    }


def resolve(url: str) -> dict:
    if not available():
        raise OnlineError("yt-dlp ist nicht installiert.")
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError

    try:
        with YoutubeDL(ydl_params()) as ydl:
            info = ydl.extract_info(url, download=False)
    except DownloadError as exc:
        msg = str(exc).replace("ERROR: ", "")
        if "DRM" in msg or "drm" in msg:
            msg = "Dieser Inhalt ist kopiergeschützt (DRM) und kann nicht in Mediaverse abgespielt werden."
        elif "Unsupported URL" in msg:
            msg = "Auf dieser Seite wurde kein abspielbares Video gefunden."
        raise OnlineError(msg) from exc
    return build_item(info, url)
