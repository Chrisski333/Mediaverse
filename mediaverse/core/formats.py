"""Unterstützte Dateiformate."""

from __future__ import annotations

from pathlib import Path

AUDIO_EXTENSIONS = {
    ".mp3", ".m4a", ".aac", ".alac", ".flac", ".wav", ".wave", ".aif", ".aiff", ".aifc",
    ".ogg", ".oga", ".opus", ".wma", ".ape", ".wv", ".mka", ".mpc", ".ac3", ".dts",
    ".mp2", ".m4b", ".tta", ".dsf", ".dff", ".mid", ".midi",
}

VIDEO_EXTENSIONS = {
    ".mp4", ".m4v", ".mkv", ".webm", ".avi", ".mov", ".wmv", ".asf", ".flv", ".mpg",
    ".mpeg", ".m2v", ".ts", ".m2ts", ".mts", ".vob", ".3gp", ".3g2", ".ogv", ".divx",
    ".rm", ".rmvb", ".f4v", ".hevc", ".y4m",
}

PLAYLIST_EXTENSIONS = {".m3u", ".m3u8", ".pls"}

IMAGE_NAMES = ("cover", "folder", "front", "albumart", "album")
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")


def media_kind(path: str | Path) -> str | None:
    """'audio', 'video' oder None für nicht unterstützte Dateien."""
    ext = Path(path).suffix.lower()
    if ext in AUDIO_EXTENSIONS:
        return "audio"
    if ext in VIDEO_EXTENSIONS:
        return "video"
    return None


def is_stream_url(url: str) -> bool:
    return url.split("://", 1)[0].lower() in {
        "http", "https", "rtsp", "rtmp", "rtmps", "mms", "mmsh", "udp", "rtp", "srt", "hls",
    } if "://" in url else False


def file_dialog_filter() -> str:
    audio = " ".join(f"*{e}" for e in sorted(AUDIO_EXTENSIONS))
    video = " ".join(f"*{e}" for e in sorted(VIDEO_EXTENSIONS))
    lists = " ".join(f"*{e}" for e in sorted(PLAYLIST_EXTENSIONS))
    return (
        f"Alle Mediendateien ({audio} {video} {lists});;"
        f"Audio ({audio});;Video ({video});;Wiedergabelisten ({lists});;Alle Dateien (*)"
    )


def format_duration(seconds: float | None) -> str:
    if seconds is None or seconds != seconds or seconds < 0:  # None/NaN
        return "–:––"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
