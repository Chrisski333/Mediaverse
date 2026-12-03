"""Ausweichreihenfolge der Live-Umwandlung (Fehler „Umwandlung konnte nicht gestartet werden“)."""

import json
import shutil
import subprocess
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

from mediaverse.core.mpv_backend import load_mpv
from mediaverse.server import video

pytestmark = [pytest.mark.skipif(load_mpv() is None, reason="libmpv nicht installiert"),
              pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg nicht installiert")]


@pytest.fixture
def media(tmp_path):
    ff = ["ffmpeg", "-loglevel", "error", "-y"]
    subprocess.run(ff + ["-f", "lavfi", "-i", "testsrc=s=320x240:d=3:r=25", "-f", "lavfi", "-i", "sine=d=3",
                         "-c:v", "mpeg4", "-c:a", "ac3", str(tmp_path / "alt.mkv")], check=True)
    subprocess.run(ff + ["-f", "lavfi", "-i", "testsrc=s=320x240:d=3:r=25", "-f", "lavfi", "-i", "sine=d=3",
                         "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(tmp_path / "h264.mp4")], check=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=str(tmp_path)))
    server.RequestHandlerClass.log_message = lambda *a: None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield tmp_path, f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture(autouse=True)
def fresh_caches():
    video.mpv_encoders.cache_clear()
    video.ffmpeg_encoders.cache_clear()
    yield
    video.mpv_encoders.cache_clear()
    video.ffmpeg_encoders.cache_clear()


def run(spec, tmp_path):
    out = bytearray()
    video.stream_transcode(spec, out.extend, video.TranscodeSessions(), "t")
    f = tmp_path / "out.mp4"
    f.write_bytes(bytes(out))
    res = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name", "-of", "json",
                          str(f)], capture_output=True, text=True).stdout
    return sorted((s["codec_type"], s["codec_name"]) for s in json.loads(res)["streams"])


def test_libmpv_without_h264_encoder_falls_back_to_ffmpeg(media, monkeypatch):
    path, _ = media
    monkeypatch.setattr(video, "mpv_encoders", lambda: frozenset({"mpeg4", "aac"}))   # wie eine libmpv ohne x264
    assert run({"url": str(path / "alt.mkv")}, path) == [("audio", "aac"), ("video", "h264")]


def test_failing_encoder_tries_the_next_one(media, monkeypatch):
    path, _ = media
    calls = []
    real = video._run_mpv

    def spy(spec, enc, *a):
        calls.append(enc)
        return real(spec, enc, *a)

    monkeypatch.setattr(video, "_run_mpv", spy)
    # gemeldet, aber nicht nutzbar (ein Encoder, den es nicht gibt; je nach libmpv-Version
    # bricht mpv ab oder schreibt still nur den Ton – beides muss zum nächsten Encoder führen)
    monkeypatch.setattr(video, "H264_ENCODERS", [("h264_gibtesnicht", "b=2000k"), ("libx264", "preset=ultrafast")])
    monkeypatch.setattr(video, "mpv_encoders", lambda: frozenset({"h264_gibtesnicht", "libx264"}))
    monkeypatch.setattr(video, "ffmpeg_encoders", lambda: frozenset())
    assert run({"url": str(path / "alt.mkv")}, path) == [("audio", "aac"), ("video", "h264")]
    assert [c[0] for c in calls] == ["h264_gibtesnicht", "libx264"]


def test_output_without_video_track_is_rejected():
    out = bytearray()
    gate = video._VideoGate(out.extend)
    box = lambda kind, body=b"": (8 + len(body)).to_bytes(4, "big") + kind + body  # noqa: E731
    head = box(b"ftyp", b"isom") + box(b"moov", box(b"trak", box(b"hdlr", b"\0" * 8 + b"soun")))
    assert gate(head[:10]) and not out          # zurückgehalten, bis moov vollständig ist
    assert gate(head[10:]) is False and gate.rejected and not out
    out.clear()
    gate = video._VideoGate(out.extend)
    head = box(b"ftyp", b"isom") + box(b"moov", box(b"trak", box(b"hdlr", b"\0" * 8 + b"vide")))
    assert gate(head) and gate(b"moof") and bytes(out) == head + b"moof"


def test_known_h264_stream_is_only_remuxed(media, monkeypatch):
    path, base = media
    used = []
    real = video._run_ffmpeg
    monkeypatch.setattr(video, "_run_ffmpeg", lambda cmd, *a: used.append(cmd) or real(cmd, *a))
    assert run({"url": f"{base}/h264.mp4", "video_codec": "h264"}, path) == [("audio", "aac"), ("video", "h264")]
    assert used and "copy" in used[0]          # Bild unverändert übernommen


def test_unknown_codec_and_forced_encoding_use_libmpv(media, monkeypatch):
    """Ohne bekanntes Videoformat (TV nach hls.js-Fehler) bzw. mit ``encode`` wird umgewandelt."""
    path, base = media
    used = []
    real = video._run_ffmpeg
    monkeypatch.setattr(video, "_run_ffmpeg", lambda cmd, *a: used.append(cmd) or real(cmd, *a))
    for spec in ({"url": f"{base}/h264.mp4"}, {"url": f"{base}/h264.mp4", "video_codec": "h264", "encode": True}):
        assert run(spec, path) == [("audio", "aac"), ("video", "h264")]
    assert used == []


def test_empty_encoder_list_still_tries_libx264(media, monkeypatch):
    path, _ = media
    monkeypatch.setattr(video, "mpv_encoders", lambda: frozenset())
    monkeypatch.setattr(video, "ffmpeg_encoders", lambda: frozenset())
    assert run({"url": str(path / "alt.mkv")}, path) == [("audio", "aac"), ("video", "h264")]


def test_error_message_names_the_causes(media):
    path, base = media
    with pytest.raises(RuntimeError) as err:
        video.stream_transcode({"url": f"{base}/gibt-es-nicht.ts"}, bytearray().extend, video.TranscodeSessions(), "t")
    msg = str(err.value)
    assert msg.startswith("Umwandlung konnte nicht gestartet werden (") and "libmpv (libx264)" in msg
