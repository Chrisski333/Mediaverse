"""Downloads with yt-dlp (local test server instead of a portal)."""

import shutil
import subprocess
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

from mediaverse.core import online
from mediaverse.server.downloader import Downloader, ydl_options

pytestmark = [pytest.mark.skipif(not online.available(), reason="yt-dlp nicht installiert"),
              pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg nicht installiert")]


class Bus:
    def __init__(self):
        self.events = []

    def publish(self, name, data):
        self.events.append((name, data))


class Settings(dict):
    def get(self, key, default=None):
        return super().get(key, default)


@pytest.fixture
def site(tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=320x240:d=3:r=25",
                    "-f", "lavfi", "-i", "sine=d=3", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-shortest", str(web / "sendung.mp4")], check=True)
    (web / "sendung.html").write_text('<html><head><title>Testsendung</title></head><body>'
                                      '<video src="sendung.mp4" controls></video></body></html>')
    handler = partial(SimpleHTTPRequestHandler, directory=str(web))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.RequestHandlerClass.log_message = lambda *a: None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def wait(dl, job_id, timeout=60):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        job = dl.jobs[job_id]
        if job.status in ("done", "failed", "cancelled"):
            return job
        time.sleep(0.1)
    raise AssertionError("Download nicht beendet")


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", path],
                         capture_output=True, text=True).stdout.split()
    return sorted(out)


def test_download_video_and_audio_from_page(site, tmp_path):
    bus, added = Bus(), []

    class Library:
        def add_files(self, paths):
            added.extend(paths)

    dl = Downloader(bus, Settings(download_folder=str(tmp_path / "dl"), download_add_to_library=True), Library())
    video = wait(dl, dl.start(f"{site}/sendung.html")["id"])
    assert video.status == "done", video.error
    assert video.path.endswith(".mp4") and "Testsendung" in video.path
    assert probe(video.path) == ["audio", "video"]
    audio = wait(dl, dl.start(f"{site}/sendung.html", "audio")["id"])
    assert audio.status == "done", audio.error
    assert audio.path.endswith(".m4a") and probe(audio.path) == ["audio"]
    assert added == [video.path, audio.path]
    names = [n for n, _ in bus.events]
    assert names.count("download.started") == 2 and names.count("download.finished") == 2


def test_invalid_and_cancelled_downloads(site, tmp_path):
    dl = Downloader(Bus(), Settings(download_folder=str(tmp_path / "dl")))
    with pytest.raises(ValueError):
        dl.start("/etc/passwd")
    failed = wait(dl, dl.start(f"{site}/gibt-es-nicht.html")["id"])
    assert failed.status == "failed" and failed.error
    job = dl.start(f"{site}/sendung.mp4")
    dl.cancel(job["id"])
    assert wait(dl, job["id"]).status in ("cancelled", "done")     # small file may finish first
    assert not [f for f in (tmp_path / "dl").iterdir() if f.suffix == ".part"]


def test_options_without_ffmpeg(tmp_path):
    opts = ydl_options("video", tmp_path, has_ffmpeg=False)
    assert opts["format"].startswith("b[") and "postprocessors" not in opts and not opts["skip_download"]
    audio = ydl_options("audio", tmp_path, has_ffmpeg=True)
    assert audio["postprocessors"][0]["key"] == "FFmpegExtractAudio"
