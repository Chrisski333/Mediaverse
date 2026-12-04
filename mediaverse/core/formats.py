"""Supported file formats."""

from __future__ import annotations

from pathlib import Path

# File extensions treated as audio (played by libmpv in the backend)
AUDIO_EXTENSIONS = {
    ".mp3", ".m4a", ".aac", ".alac", ".flac", ".wav", ".wave", ".aif", ".aiff", ".aifc",
    ".ogg", ".oga", ".opus", ".wma", ".ape", ".wv", ".mka", ".mpc", ".ac3", ".dts",
    ".mp2", ".m4b", ".tta", ".dsf", ".dff", ".mid", ".midi",
}

# File extensions treated as video (shown in the <video> element, transcoded if necessary)
VIDEO_EXTENSIONS = {
    ".mp4", ".m4v", ".mkv", ".webm", ".avi", ".mov", ".wmv", ".asf", ".flv", ".mpg",
    ".mpeg", ".m2v", ".ts", ".m2ts", ".mts", ".vob", ".3gp", ".3g2", ".ogv", ".divx",
    ".rm", ".rmvb", ".f4v", ".hevc", ".y4m",
}

# Playlist files whose entries are expanded when opened
PLAYLIST_EXTENSIONS = {".m3u", ".m3u8", ".pls"}

# Typical names of cover images in album folders (checked with every image extension)
IMAGE_NAMES = ("cover", "folder", "front", "albumart", "album")
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")


def media_kind(path: str | Path) -> str | None:
    """``'audio'``, ``'video'`` or ``None`` for unsupported files (decided by the extension)."""
    ext = Path(path).suffix.lower()
    if ext in AUDIO_EXTENSIONS:
        return "audio"
    if ext in VIDEO_EXTENSIONS:
        return "video"
    return None


def is_stream_url(url: str) -> bool:
    """True for network addresses (HTTP, RTSP, RTMP, UDP, SRT …) that libmpv can play."""
    return url.split("://", 1)[0].lower() in {
        "http", "https", "rtsp", "rtmp", "rtmps", "mms", "mmsh", "udp", "rtp", "srt", "hls",
    } if "://" in url else False
