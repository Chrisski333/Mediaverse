"""Recordings of radio and TV streams (local test server instead of real stations)."""

import json
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from mediaverse.core.mpv_backend import load_mpv
from mediaverse.server import recorder as rec_mod
from mediaverse.server.events import EventBus

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg nicht installiert")


class _Settings(dict):
    def get(self, key, default=None):
        return super().get(key, default)


@pytest.fixture
def station(tmp_path):
    """HTTP server: /radio.mp3 (throttled like a live station) and /tv/live.m3u8 (HLS)."""
    mp3 = tmp_path / "radio.mp3"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=500:duration=30",
                    "-ac", "2", "-b:a", "128k", str(mp3)], check=True)
    tv = tmp_path / "tv"
    tv.mkdir()
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=320x240:d=20:r=25",
                    "-f", "lavfi", "-i", "sine=duration=20", "-c:v", "libx264", "-preset", "ultrafast", "-g", "25",
                    "-c:a", "aac", "-shortest", "-f", "hls", "-hls_time", "2", "-hls_playlist_type", "vod",
                    str(tv / "live.m3u8")], check=True)
    data = mp3.read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path == "/radio.mp3":
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.end_headers()
                try:
                    for i in range(0, len(data), 4000):   # ~ real time at 128 kbit/s
                        self.wfile.write(data[i:i + 4000])
                        time.sleep(0.2)
                except OSError:
                    pass
                return
            f = tv / Path(self.path).name
            if not f.exists():
                self.send_response(404)
                self.end_headers()
                return
            body = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type",
                          "-of", "json", str(path)], capture_output=True, text=True).stdout
    d = json.loads(out)
    return float(d["format"].get("duration") or 0), sorted(s["codec_type"] for s in d["streams"])


def record(tmp_path, url, kind, seconds=3.0):
    bus = EventBus()
    q = bus.subscribe()
    r = rec_mod.Recorder(bus, _Settings(record_folder=str(tmp_path / "Mitschnitte")))
    job = r.start(url, "Sender: Test/1", kind)
    time.sleep(seconds)
    done = r.stop(job["id"])
    events = []
    while not q.empty():
        events.append(json.loads(q.get())["event"])
    return job, done, events


def test_record_radio_with_ffmpeg(tmp_path, station):
    job, done, events = record(tmp_path, f"{station}/radio.mp3", "radio")
    path = Path(done["path"])
    assert done["status"] == "stopped" and done["method"] == "ffmpeg"
    assert path.suffix == ".mp3" and path.name.startswith("Sender Test 1 ")   # special characters sanitized
    duration, streams = probe(path)
    assert duration > 1.0 and streams == ["audio"]
    assert events[0] == "record.started" and events[-1] == "record.stopped"


@pytest.mark.skipif(load_mpv() is None, reason="libmpv nicht installiert")
def test_record_radio_without_ffmpeg_uses_mpv(tmp_path, station, monkeypatch):
    real_which = shutil.which
    monkeypatch.setattr(rec_mod.shutil, "which", lambda name: None if name in ("ffmpeg", "ffprobe") else real_which(name))
    _job, done, _ = record(tmp_path, f"{station}/radio.mp3", "radio")
    path = Path(done["path"])
    assert done["status"] == "stopped" and done["method"] == "mpv" and path.suffix == ".mka"
    duration, streams = probe(path)
    assert duration > 1.0 and streams == ["audio"]


def test_record_tv_hls(tmp_path, station):
    _job, done, _ = record(tmp_path, f"{station}/tv/live.m3u8", "tv")
    path = Path(done["path"])
    assert done["status"] == "stopped" and path.suffix == ".ts"
    duration, streams = probe(path)
    assert duration > 1.0 and streams == ["audio", "video"]


def test_failed_recording_reports_error(tmp_path, station):
    _job, done, _ = record(tmp_path, f"{station}/gibt-es-nicht.mp3", "radio", seconds=2)
    assert done["status"] == "failed" and done["error"]
    assert not Path(done["path"]).exists()


def test_readable_title_for_bare_urls():
    assert rec_mod.readable_title("WDR 2", "https://x/y.mp3") == "WDR 2"
    assert rec_mod.readable_title("http://127.0.0.1:8000/radio.mp3", "http://127.0.0.1:8000/radio.mp3") == "radio"
    assert rec_mod.readable_title("", "https://cdn.sender.example/live/index.m3u8") == "cdn.sender.example"
