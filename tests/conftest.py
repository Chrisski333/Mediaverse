import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture
def make_audio(tmp_path):
    """Erzeugt kurze Testdateien mit ffmpeg (Test wird übersprungen, falls ffmpeg fehlt)."""
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg nicht installiert")

    def _make(name, seconds=1, tags=None, codec_args=()):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        cmd = ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
               f"sine=frequency=440:duration={seconds}", "-ac", "2", "-ar", "44100", *codec_args]
        for k, v in (tags or {}).items():
            cmd += ["-metadata", f"{k}={v}"]
        cmd.append(str(path))
        subprocess.run(cmd, check=True)
        return path

    return _make
