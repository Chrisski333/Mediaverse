"""Tests for the IFO reader (mediaverse.core.dvdinfo)."""

import shutil
import subprocess

import pytest

from mediaverse.core import dvdinfo


def test_playback_time_bcd():
    # 01:23:45 and 12 frames at 25 fps (frame-rate bits 01)
    assert dvdinfo.playback_time(bytes([0x01, 0x23, 0x45, 0x40 | 0x12])) == pytest.approx(5025 + 12 / 25)
    # 30 fps (frame-rate bits 11)
    assert dvdinfo.playback_time(bytes([0, 0, 0x10, 0xC0 | 0x15])) == pytest.approx(10.5)


def test_unreadable_folders(tmp_path):
    assert dvdinfo.read_titles(tmp_path) is None
    (tmp_path / "VIDEO_TS").mkdir()
    (tmp_path / "VIDEO_TS" / "VIDEO_TS.IFO").write_bytes(b"not an ifo")
    assert dvdinfo.read_titles(tmp_path) is None


def test_main_title():
    t = [dvdinfo.DvdTitle(0, 5, 1, 1, 1), dvdinfo.DvdTitle(1, 90, 3, 1, 1), dvdinfo.DvdTitle(2, 90, 2, 1, 1)]
    assert dvdinfo.main_title(t).index == 1
    assert dvdinfo.main_title([]) is None


@pytest.mark.skipif(not (shutil.which("dvdauthor") and shutil.which("ffmpeg")), reason="dvdauthor/ffmpeg missing")
def test_read_authored_dvd(tmp_path):
    def mpg(name, secs):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=s=720x576:d={secs}:r=25",
                        "-f", "lavfi", "-i", f"sine=duration={secs}", "-f", "lavfi", "-i", f"sine=duration={secs}",
                        "-map", "0", "-map", "1", "-map", "2", "-target", "pal-dvd", str(tmp_path / name)],
                       check=True)
    mpg("a.mpg", 12)
    mpg("b.mpg", 3)
    xml = tmp_path / "dvd.xml"
    xml.write_text(f"""<dvdauthor dest="{tmp_path / 'DVD'}"><vmgm/><titleset><titles>
      <video format="pal"/><audio lang="de"/><audio lang="en"/>
      <pgc><vob file="{tmp_path / 'a.mpg'}" chapters="0,0:04,0:08"/></pgc>
      <pgc><vob file="{tmp_path / 'b.mpg'}"/></pgc></titles></titleset></dvdauthor>""")
    subprocess.run(["dvdauthor", "-x", str(xml)], check=True, capture_output=True,
                   env={"VIDEO_FORMAT": "PAL", "PATH": "/usr/bin:/bin"})
    titles = dvdinfo.read_titles(tmp_path / "DVD")
    assert [t.index for t in titles] == [0, 1]
    assert titles[0].length == pytest.approx(12, abs=1) and titles[0].chapters == 3
    assert [a["lang"] for a in titles[0].audio] == ["de", "en"]
    assert dvdinfo.main_title(titles).index == 0
    # the VIDEO_TS folder itself works as well
    assert len(dvdinfo.read_titles(tmp_path / "DVD" / "VIDEO_TS")) == 2
