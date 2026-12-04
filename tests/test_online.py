"""Video portals and broadcaster libraries via yt-dlp – without internet (local test pages)."""

import json
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from mediaverse.core import online
from mediaverse.core.mpv_backend import load_mpv

pytestmark = pytest.mark.skipif(not online.available(), reason="yt-dlp nicht installiert")


def test_build_item_youtube_like_separate_tracks():
    info = {
        "title": "Ein Video", "channel": "Kanal", "duration": 212, "thumbnail": "https://i/x.jpg",
        "extractor_key": "Youtube", "webpage_url": "https://www.youtube.com/watch?v=abc",
        "http_headers": {"User-Agent": "UA", "Accept": "*/*"},
        "requested_formats": [
            {"url": "https://g/v.mp4", "vcodec": "avc1.640028", "acodec": "none", "protocol": "https", "ext": "mp4"},
            {"url": "https://g/a.m4a", "vcodec": "none", "acodec": "mp4a.40.2", "protocol": "https", "ext": "m4a"},
        ],
    }
    item = online.build_item(info, "https://www.youtube.com/watch?v=abc")
    assert item["kind"] == "video" and item["title"] == "Ein Video" and item["artist"] == "Kanal"
    assert item["stream"]["url"] == "https://g/v.mp4" and item["stream"]["audio_url"] == "https://g/a.m4a"
    assert item["stream"]["vcodec"].startswith("avc1") and item["stream"]["headers"] == {"User-Agent": "UA"}


def test_build_item_live_hls_and_audio_only():
    live = online.build_item({"title": "Live", "is_live": True, "duration": 999, "url": "https://x/chunk.m3u8",
                              "manifest_url": "https://x/master.m3u8", "protocol": "m3u8_native",
                              "vcodec": "avc1", "acodec": "mp4a"}, "https://p")
    assert live["stream"]["url"] == "https://x/master.m3u8" and live["duration"] is None
    audio = online.build_item({"title": "Podcast", "url": "https://a/f.mp3", "vcodec": "none", "acodec": "mp3",
                               "protocol": "https"}, "https://www.ardsounds.de/episode/x")
    assert audio["kind"] == "audio" and audio["stream"]["audio_url"] is None
    with pytest.raises(online.OnlineError):
        online.build_item({"_type": "playlist", "entries": []}, "https://www.youtube.com/@kanal")


def test_supported_sites():
    assert online.supported_site("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "youtube"
    assert online.supported_site("https://www.dailymotion.com/video/x8abcd1") == "dailymotion"
    assert online.supported_site(
        "https://www.ardsounds.de/episode/urn:ard:episode:0123456789abcdef") == "ARDAudiothek"
    assert online.supported_site("http://127.0.0.1:1/seite.html") is None


@pytest.fixture
def site(tmp_path):
    """Local "broadcaster library": page with <video>, page with <audio>, separate video/audio tracks."""
    ff = ["ffmpeg", "-loglevel", "error", "-y"]
    subprocess.run(ff + ["-f", "lavfi", "-i", "testsrc=s=320x240:d=4:r=25", "-f", "lavfi", "-i", "sine=d=4",
                         "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest",
                         str(tmp_path / "clip.mp4")], check=True)
    subprocess.run(ff + ["-f", "lavfi", "-i", "testsrc=s=320x240:d=4:r=25", "-c:v", "libx264", "-preset",
                         "ultrafast", "-an", str(tmp_path / "video-only.mp4")], check=True)
    subprocess.run(ff + ["-f", "lavfi", "-i", "sine=frequency=600:d=4", "-c:a", "aac", "-vn",
                         str(tmp_path / "audio-only.m4a")], check=True)
    subprocess.run(ff + ["-f", "lavfi", "-i", "sine=d=4", "-c:a", "libmp3lame", str(tmp_path / "folge.mp3")],
                   check=True)
    (tmp_path / "video.html").write_text('<html><head><title>Testsendung</title>'
                                         '<meta property="og:title" content="Testsendung"></head><body>'
                                         '<video controls src="clip.mp4"></video></body></html>')
    (tmp_path / "audio.html").write_text('<html><head><title>Podcastfolge</title></head><body>'
                                         '<audio controls src="folge.mp3"></audio></body></html>')
    seen_referers = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            seen_referers.append(self.headers.get("Referer"))
            f = tmp_path / Path(self.path.split("?")[0]).name
            if not f.exists():
                self.send_response(404)
                self.end_headers()
                return
            body = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", {".html": "text/html", ".mp4": "video/mp4", ".m4a": "audio/mp4",
                                              ".mp3": "audio/mpeg"}.get(f.suffix, "application/octet-stream"))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    yield base, seen_referers
    server.shutdown()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg nicht installiert")
def test_resolve_web_pages_with_video_and_audio(site):
    base, _ = site
    video = online.resolve(f"{base}/video.html")
    assert video["kind"] == "video" and video["title"] == "Testsendung"
    assert video["stream"]["url"].endswith("/clip.mp4")
    audio = online.resolve(f"{base}/audio.html")
    assert audio["kind"] == "audio" and audio["stream"]["url"].endswith("/folge.mp3")
    with pytest.raises(online.OnlineError):
        online.resolve(f"{base}/gibt-es-nicht.html")


def _stream(spec, monkeypatch=None):
    from mediaverse.server.video import TranscodeSessions, stream_transcode

    out = bytearray()
    stream_transcode(spec, out.extend, TranscodeSessions(), "t")
    return bytes(out)


def _streams_of(data, tmp_path):
    f = tmp_path / "out.mp4"
    f.write_bytes(data)
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "json", str(f)],
                         capture_output=True, text=True).stdout
    return sorted(s["codec_type"] for s in json.loads(out)["streams"])


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg nicht installiert")
def test_separate_video_and_audio_are_merged_with_ffmpeg(site, tmp_path):
    base, referers = site
    spec = {"url": f"{base}/video-only.mp4", "audio_url": f"{base}/audio-only.m4a", "video_codec": "h264",
            "headers": {"Referer": "https://portal.example/"}}
    assert _streams_of(_stream(spec), tmp_path) == ["audio", "video"]
    assert "https://portal.example/" in referers


@pytest.mark.skipif(load_mpv() is None, reason="libmpv nicht installiert")
def test_separate_video_and_audio_are_merged_with_mpv(site, tmp_path, monkeypatch):
    from mediaverse.server import video as video_mod

    base, referers = site
    real_which = shutil.which
    monkeypatch.setattr(video_mod.shutil, "which", lambda n: None if n == "ffmpeg" else real_which(n))
    spec = {"url": f"{base}/video-only.mp4", "audio_url": f"{base}/audio-only.m4a", "video_codec": "h264",
            "headers": {"Referer": "https://portal.example/"}}
    assert _streams_of(_stream(spec), tmp_path) == ["audio", "video"]
    assert referers.count("https://portal.example/") >= 2
