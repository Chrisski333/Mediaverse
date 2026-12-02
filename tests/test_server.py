"""Tests des HTTP-Backends, das die Electron-Oberfläche nutzt."""

import json
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request

import pytest

from mediaverse.core.mpv_backend import load_mpv

needs_mpv = pytest.mark.skipif(load_mpv() is None, reason="libmpv nicht installiert")
TOKEN = "test-token"


@pytest.fixture
def backend(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDIAVERSE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MEDIAVERSE_MPV_OPTS", "ao=null")
    from mediaverse.core.library import Library
    from mediaverse.server.api import Api
    from mediaverse.server.httpserver import Server
    from mediaverse.settings import Settings

    (tmp_path / "home").mkdir()
    settings = Settings(tmp_path / "home" / "settings.json")
    library = Library(tmp_path / "home" / "lib.db", tmp_path / "home")
    api = Api(settings, library)
    server = Server(api, TOKEN)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.port}"

    def call(path, body=None, token=TOKEN, headers=None, raw=False):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(base + path, data=data, headers={"X-Token": token, **(headers or {})})
        with urllib.request.urlopen(req, timeout=60) as resp:
            content = resp.read()
            return (resp, content) if raw else json.loads(content)

    call.base = base
    call.api = api
    yield call
    server.shutdown()
    api.shutdown()


def test_token_required(backend):
    with pytest.raises(urllib.error.HTTPError) as err:
        backend("/api/state", token="falsch")
    assert err.value.code == 403
    state = backend("/api/state")
    assert state["app"] == "Mediaverse Player"
    assert {f["key"] for f in state["rip_formats"]} == {"mp3", "m4a", "oga", "flac", "wav"}


def test_library_scan_playlists_and_media(backend, make_audio, tmp_path):
    music = tmp_path / "music"
    make_audio("music/a.mp3", tags={"title": "Eins", "artist": "Band", "album": "Album", "track": "1"})
    make_audio("music/b.mp3", tags={"title": "Zwei", "artist": "Band", "album": "Album", "track": "2"})
    backend("/api/settings", {"values": {"library_folders": [str(music)]}})
    for _ in range(100):
        if len(backend("/api/library/tracks")) == 2 and not backend("/api/state")["scanning"]:
            break
        time.sleep(0.05)
    tracks = backend("/api/library/tracks")
    assert [t["title"] for t in tracks] == ["Eins", "Zwei"]
    assert tracks[0]["item"]["url"].endswith("a.mp3")
    assert backend("/api/library/albums")[0]["name"] == "Album"

    pl = backend("/api/playlists", {"name": "Liste", "ids": [tracks[1]["id"]]})
    assert [t["title"] for t in backend(f"/api/playlists/{pl['id']}")] == ["Zwei"]

    # Datei-Auslieferung mit Range-Unterstützung (für <video>/<audio>)
    path = tracks[0]["path"]
    resp, content = backend(f"/media?path={urllib.request.quote(path)}", headers={"Range": "bytes=0-99"}, raw=True)
    assert resp.status == 206 and len(content) == 100
    assert resp.headers["Content-Range"].startswith("bytes 0-99/")

    items = backend("/api/open", {"paths": [str(music)]})
    assert [i["title"] for i in items] == ["Eins", "Zwei"]


@needs_mpv
def test_probe_and_transcode_stream(backend, tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg nicht installiert")
    src = tmp_path / "film.mkv"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:d=4:r=25",
                    "-f", "lavfi", "-i", "sine=d=4", "-c:v", "mpeg4", "-c:a", "ac3", str(src)], check=True)
    info = backend("/api/video/probe", {"url": str(src)})
    assert info["has_video"] and not info["direct"]       # MPEG-4 Part 2 + AC3 kann Chromium nicht
    assert 3.5 < info["duration"] < 4.5

    session = backend("/api/video/session", {"url": str(src), "start": 1, "video_codec": info["video_codec"]})
    resp, content = backend(f"/video/stream/{session['id']}?token={TOKEN}", raw=True)
    out = tmp_path / "out.mp4"
    out.write_bytes(content)
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0",
                            str(out)], capture_output=True, text=True).stdout.split()
    assert sorted(probe) == ["aac", "h264"]


@needs_mpv
def test_audio_engine_reports_end_of_file(backend, make_audio):
    src = make_audio("kurz.wav", seconds=1)
    events = []

    def listen():
        req = urllib.request.Request(f"{backend.base}/api/events?token={TOKEN}")
        with urllib.request.urlopen(req, timeout=20) as resp:
            for line in resp:
                if line.startswith(b"data: "):
                    events.append(json.loads(line[6:]))
                    if events[-1]["event"] == "audio.ended":
                        return

    t = threading.Thread(target=listen, daemon=True)
    t.start()
    time.sleep(0.3)
    token = backend("/api/audio/load", {"url": str(src)})["token"]
    t.join(15)
    names = [e["event"] for e in events]
    assert "audio.duration" in names and "audio.position" in names
    assert events[-1] == {"event": "audio.ended", "data": {"token": token}}
