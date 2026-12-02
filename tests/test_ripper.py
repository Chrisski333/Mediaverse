import pytest

from mediaverse.core.cd import CdInfo, CdTrack
from mediaverse.core.mpv_backend import load_mpv
from mediaverse.core.ripper import FORMATS, rip_track

pytestmark = pytest.mark.skipif(load_mpv() is None, reason="libmpv nicht installiert")


@pytest.mark.parametrize("fmt", sorted(FORMATS))
def test_rip_from_aiff_source(tmp_path, make_audio, fmt):
    """Simuliert eine macOS-Audio-CD (Track liegt als AIFF vor) und rippt in jedes Format."""
    import mutagen

    src = make_audio("cd/1 Audio Track.aiff", seconds=2)
    track = CdTrack(1, 150, 150, title="Erster Titel", source_file=str(src))
    info = CdInfo(1, 1, 300, [track], album="Testalbum", artist="Testband", year=1999)
    target = tmp_path / "out" / f"01.{FORMATS[fmt].ext}"
    progress = []
    rip_track(info, track, "", target, fmt, "medium", cover=b"\xff\xd8\xff\xe0fakejpeg",
              progress=progress.append)
    assert target.exists()
    audio = mutagen.File(str(target), easy=True)
    assert audio is not None
    assert 1.5 < audio.info.length < 2.5
    if fmt != "wav":
        assert audio["title"] == ["Erster Titel"]
        assert audio["album"] == ["Testalbum"]
    assert progress[-1] == 1.0
