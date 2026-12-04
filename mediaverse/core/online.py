"""Video portals and broadcaster libraries (YouTube, Twitch, ARD, ZDF, ORF, SRF, BBC, Rai, SVT …) via yt-dlp.

The portals are shown in the app as web pages; "In Mediaverse abspielen" (play in
Mediaverse) passes the address of the page to yt-dlp, which determines the current
stream addresses. Playback then happens in the app's own player (queue,
picture-in-picture, full screen …).

Content with copy protection (DRM, e.g. large parts of NPO Start) cannot be played by yt-dlp.
"""

from __future__ import annotations

import os
import re
import shutil
from functools import lru_cache

# Portals by region (German labels for the UI); "note" points out restrictions (geo-blocking, login).
PORTALS = [
    # international
    {"key": "youtube", "label": "YouTube", "url": "https://www.youtube.com/", "kind": "video", "group": "International"},
    {"key": "twitch", "label": "Twitch", "url": "https://www.twitch.tv/", "kind": "video", "group": "International",
     "note": "Livestreams, Videos und Clips"},
    {"key": "dailymotion", "label": "Dailymotion", "url": "https://www.dailymotion.com/", "kind": "video",
     "group": "International"},
    {"key": "vimeo", "label": "Vimeo", "url": "https://vimeo.com/", "kind": "video", "group": "International"},
    {"key": "kick", "label": "Kick", "url": "https://kick.com/", "kind": "video", "group": "International",
     "note": "Livestreams"},
    {"key": "archive", "label": "Internet Archive", "url": "https://archive.org/details/movies", "kind": "video",
     "group": "International", "note": "Filme, Dokumentationen, Konzerte"},
    {"key": "peertube", "label": "PeerTube (SepiaSearch)", "url": "https://sepiasearch.org/", "kind": "video",
     "group": "International"},
    {"key": "soundcloud", "label": "SoundCloud", "url": "https://soundcloud.com/", "kind": "audio",
     "group": "International"},
    {"key": "mixcloud", "label": "Mixcloud", "url": "https://www.mixcloud.com/", "kind": "audio", "group": "International"},
    # Germany
    {"key": "ardmediathek", "label": "ARD Mediathek", "url": "https://www.ardmediathek.de/", "kind": "video",
     "group": "Deutschland"},
    {"key": "zdf", "label": "ZDF Mediathek", "url": "https://www.zdf.de/", "kind": "video", "group": "Deutschland"},
    {"key": "ardsounds", "label": "ARD Sounds", "url": "https://www.ardsounds.de/", "kind": "audio", "group": "Deutschland"},
    {"key": "3sat", "label": "3sat Mediathek", "url": "https://www.3sat.de/", "kind": "video", "group": "Deutschland"},
    {"key": "arte", "label": "ARTE", "url": "https://www.arte.tv/de/", "kind": "video", "group": "Deutschland"},
    {"key": "phoenix", "label": "phoenix", "url": "https://www.phoenix.de/", "kind": "video", "group": "Deutschland"},
    {"key": "kika", "label": "KiKA", "url": "https://www.kika.de/", "kind": "video", "group": "Deutschland"},
    # Austria and Switzerland
    {"key": "orfon", "label": "ORF ON", "url": "https://on.orf.at/", "kind": "video", "group": "Österreich & Schweiz"},
    {"key": "playsrf", "label": "Play SRF", "url": "https://www.srf.ch/play/tv", "kind": "video",
     "group": "Österreich & Schweiz"},
    {"key": "playrts", "label": "Play RTS", "url": "https://www.rts.ch/play/tv", "kind": "video",
     "group": "Österreich & Schweiz"},
    {"key": "playrsi", "label": "Play RSI", "url": "https://www.rsi.ch/play/tv", "kind": "video",
     "group": "Österreich & Schweiz"},
    {"key": "playsuisse", "label": "Play Suisse", "url": "https://www.playsuisse.ch/", "kind": "video",
     "group": "Österreich & Schweiz", "note": "kostenlose Anmeldung"},
    # Western Europe
    {"key": "npo", "label": "NPO Start", "url": "https://npo.nl/start", "kind": "video", "group": "Westeuropa",
     "note": "Niederlande; teils DRM"},
    {"key": "vrtmax", "label": "VRT MAX", "url": "https://www.vrt.be/vrtmax/", "kind": "video", "group": "Westeuropa",
     "note": "Belgien; kostenlose Anmeldung"},
    {"key": "francetv", "label": "france.tv", "url": "https://www.france.tv/", "kind": "video", "group": "Westeuropa",
     "note": "Frankreich"},
    {"key": "tv5monde", "label": "TV5MONDEplus", "url": "https://www.tv5monde.com/", "kind": "video",
     "group": "Westeuropa", "note": "frankophon, weltweit"},
    {"key": "bbciplayer", "label": "BBC iPlayer", "url": "https://www.bbc.co.uk/iplayer", "kind": "video",
     "group": "Westeuropa", "note": "nur im Vereinigten Königreich"},
    {"key": "bbcsounds", "label": "BBC Sounds", "url": "https://www.bbc.co.uk/sounds", "kind": "audio",
     "group": "Westeuropa"},
    # Southern Europe
    {"key": "raiplay", "label": "RaiPlay", "url": "https://www.raiplay.it/", "kind": "video", "group": "Südeuropa",
     "note": "Italien; teils nur in Italien"},
    {"key": "rtveplay", "label": "RTVE Play", "url": "https://www.rtve.es/play/", "kind": "video", "group": "Südeuropa",
     "note": "Spanien"},
    {"key": "rtpplay", "label": "RTP Play", "url": "https://www.rtp.pt/play/", "kind": "video", "group": "Südeuropa",
     "note": "Portugal"},
    {"key": "ertflix", "label": "ERTFLIX", "url": "https://www.ertflix.gr/", "kind": "video", "group": "Südeuropa",
     "note": "Griechenland"},
    # Northern Europe
    {"key": "svtplay", "label": "SVT Play", "url": "https://www.svtplay.se/", "kind": "video", "group": "Nordeuropa",
     "note": "Schweden; teils nur in Schweden"},
    {"key": "nrktv", "label": "NRK TV", "url": "https://tv.nrk.no/", "kind": "video", "group": "Nordeuropa",
     "note": "Norwegen"},
    {"key": "drtv", "label": "DRTV", "url": "https://www.dr.dk/drtv/", "kind": "video", "group": "Nordeuropa",
     "note": "Dänemark"},
    {"key": "yleareena", "label": "Yle Areena", "url": "https://areena.yle.fi/", "kind": "video", "group": "Nordeuropa",
     "note": "Finnland"},
    # Central and Eastern Europe
    {"key": "ctivysilani", "label": "ČT iVysílání", "url": "https://www.ceskatelevize.cz/ivysilani/", "kind": "video",
     "group": "Mittel- & Osteuropa", "note": "Tschechien"},
    {"key": "tvpvod", "label": "TVP VOD", "url": "https://vod.tvp.pl/", "kind": "video", "group": "Mittel- & Osteuropa",
     "note": "Polen"},
    # overseas
    {"key": "pbs", "label": "PBS", "url": "https://www.pbs.org/video/", "kind": "video", "group": "Übersee",
     "note": "USA; teils nur in den USA"},
    {"key": "cbcgem", "label": "CBC Gem", "url": "https://gem.cbc.ca/", "kind": "video", "group": "Übersee",
     "note": "Kanada"},
    {"key": "abciview", "label": "ABC iview", "url": "https://iview.abc.net.au/", "kind": "video", "group": "Übersee",
     "note": "Australien"},
    {"key": "sbsondemand", "label": "SBS On Demand", "url": "https://www.sbs.com.au/ondemand/", "kind": "video",
     "group": "Übersee", "note": "Australien; Anmeldung"},
]

# yt-dlp format selection: prefers H.264/AAC (Chromium plays it directly, ffmpeg can remux it
# without re-encoding), at most 1080p and no DASH segment lists. Each "/" starts a fallback.
FORMAT = ("bv*[vcodec^=avc1][height<=1080][protocol!*=dash]+ba[acodec^=mp4a][protocol!*=dash]"
          "/bv*[vcodec^=avc1][height<=1080][protocol!*=dash]+ba[protocol!*=dash]"
          "/b[vcodec^=avc1][height<=1080][protocol!*=dash]"
          "/bv*[height<=1080][protocol!*=dash]+ba[protocol!*=dash]"
          "/b[protocol!*=dash]/bv*+ba/b")


class OnlineError(Exception):
    """Error with a message that can be shown to the user as it is."""


def available() -> bool:
    """True if yt-dlp is installed (checked without importing it, which is slow)."""
    import importlib.util

    return importlib.util.find_spec("yt_dlp") is not None


def js_runtimes() -> dict:
    """JavaScript runtimes for yt-dlp (YouTube needs one to decipher its stream URLs).

    Prefers Electron in Node mode (its path is passed by the app in MEDIAVERSE_NODE),
    then node or deno from the PATH.
    """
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
    """Common yt-dlp options (information only, no download); ``extra`` overrides them."""
    params = {
        "quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True,
        "format": FORMAT, "socket_timeout": 20, "js_runtimes": js_runtimes(),
        "extractor_retries": 1, "noprogress": True,
    }
    params.update(extra)
    return params


@lru_cache(maxsize=1)
def _extractors():
    """All yt-dlp extractor classes except the generic one (which "supports" every URL)."""
    from yt_dlp.extractor import gen_extractor_classes

    return [ie for ie in gen_extractor_classes() if ie.ie_key() != "Generic"]


def supported_site(url: str) -> str | None:
    """Name of the matching yt-dlp extractor if the page is known to be playable, else ``None``."""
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
    """HTTP headers the stream requires (only those relevant for playback)."""
    headers = dict(info.get("http_headers") or {})
    headers.update(fmt.get("http_headers") or {})
    return {k: v for k, v in headers.items() if k.lower() in ("user-agent", "referer", "origin", "cookie")}


def _stream_url(fmt: dict) -> str:
    """Playable address of a format (for HLS the master playlist, so the player can switch quality)."""
    proto = fmt.get("protocol") or ""
    if proto.startswith("m3u8") and fmt.get("manifest_url"):
        return fmt["manifest_url"]
    return fmt.get("url") or fmt.get("manifest_url") or ""


def build_item(info: dict, page_url: str) -> dict:
    """Converts the result of yt-dlp into a queue entry.

    ``stream`` holds the actual media addresses; separate video and audio streams
    (``audio_url``) are combined by the backend (see ``server/video.py``).
    """
    if info.get("_type") in ("playlist", "multi_video") or info.get("entries") is not None:
        raise OnlineError("Bitte eine einzelne Sendung bzw. ein einzelnes Video öffnen (keine Übersicht).")
    formats = info.get("requested_formats") or [info]
    video = next((f for f in formats if (f.get("vcodec") or "none") != "none"), None)
    audio = next((f for f in formats if f is not video and (f.get("acodec") or "none") != "none"), None)
    if video is None and audio is None:
        video = formats[0]            # codecs unknown (e.g. simple web pages): treat as video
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
        title = re.sub(r" \(\d+\)$", "", title)     # "Title (1)" on simple web pages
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
    """Resolves the address of a web page into a queue entry (raises OnlineError)."""
    if not available():
        raise OnlineError("yt-dlp ist nicht installiert.")
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError

    try:
        with YoutubeDL(ydl_params()) as ydl:
            info = ydl.extract_info(url, download=False)
    except DownloadError as exc:
        # Translate the most common errors into understandable German messages
        msg = str(exc).replace("ERROR: ", "")
        if "DRM" in msg or "drm" in msg:
            msg = "Dieser Inhalt ist kopiergeschützt (DRM) und kann nicht in Mediaverse abgespielt werden."
        elif "Unsupported URL" in msg:
            msg = "Auf dieser Seite wurde kein abspielbares Video gefunden."
        raise OnlineError(msg) from exc
    return build_item(info, url)
