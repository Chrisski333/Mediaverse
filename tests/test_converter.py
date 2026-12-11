"""Converter (server/converter.py): command lines, target names and a real conversion."""

import shutil
import subprocess
import time

import pytest

from mediaverse.server import converter
from mediaverse.server.converter import PROFILES, Converter, ffmpeg_args, target_path


class Bus:
    def __init__(self):
        self.events = []

    def publish(self, name, data):
        self.events.append((name, data))


def test_ffmpeg_args():
    a = ffmpeg_args("in.mkv", "out.mp3", PROFILES["mp3"], "high")
    assert a[a.index("-b:a") + 1] == "256k" and "-vn" in a and a[-1] == "out.mp3"
    v = ffmpeg_args("in.avi", "out.mp4", PROFILES["mp4"], "small", "720")
    assert v[v.index("-crf") + 1] == "27" and "scale=-2:'min(720,ih)'" in v
    r = ffmpeg_args("in.mkv", "out.mp4", PROFILES["remux-mp4"], "high", "720")
    assert "copy" in r and "-vf" not in r


def test_target_path_does_not_overwrite(tmp_path):
    src = tmp_path / "Lied.wav"
    src.write_bytes(b"x")
    assert target_path(str(src), PROFILES["mp3"]).name == "Lied.mp3"
    (tmp_path / "Lied.mp3").write_bytes(b"x")
    assert target_path(str(src), PROFILES["mp3"]).name == "Lied (2).mp3"
    # converting to the same format never targets the source itself
    assert target_path(str(src), PROFILES["wav"]).name == "Lied (2).wav"
    assert target_path(str(src), PROFILES["flac"], str(tmp_path / "out")).parent == tmp_path / "out"


def test_audio_cannot_become_video(tmp_path, monkeypatch):
    monkeypatch.setattr(Converter, "available", staticmethod(lambda: True))
    src = tmp_path / "a.mp3"
    src.write_bytes(b"x")
    with pytest.raises(ValueError):
        Converter(Bus()).start([str(src)], "mp4")


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg missing")
def test_real_conversion(tmp_path):
    src = tmp_path / "ton.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=3", str(src)], check=True)
    bus = Bus()
    conv = Converter(bus)
    jobs = conv.start([str(src)], "flac", folder=str(tmp_path / "out"))
    for _ in range(200):
        if conv.jobs[jobs[0]["id"]].status not in ("waiting", "running"):
            break
        time.sleep(0.05)
    job = conv.jobs[jobs[0]["id"]]
    assert job.status == "done", job.error
    assert (tmp_path / "out" / "ton.flac").stat().st_size > 1000
    assert converter.media_duration(job.target) == pytest.approx(3, abs=0.1)
    assert bus.events[-1][0] == "convert.finished"
