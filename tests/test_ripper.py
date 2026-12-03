import pytest

from mediaverse.core.cd import CdInfo, CdTrack
from mediaverse.core.mpv_backend import load_mpv
from mediaverse.core import ripper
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


def test_oga_falls_back_to_builtin_vorbis_encoder(tmp_path, make_audio, monkeypatch):
    """Ohne libvorbis (z. B. Homebrew) wird FFmpegs eingebauter Vorbis-Encoder verwendet."""
    import dataclasses
    import mutagen

    from mediaverse.core import ripper

    broken = dataclasses.replace(ripper.FORMATS["oga"], codec="libvorbis_fehlt", ffmpeg_codec="libvorbis_fehlt")
    monkeypatch.setitem(ripper.FORMATS, "oga", broken)
    src = make_audio("cd/1 Audio Track.aiff", seconds=2)
    track = CdTrack(1, 150, 150, title="Ersatz", source_file=str(src))
    info = CdInfo(1, 1, 300, [track], album="A", artist="B")
    target = tmp_path / "out" / "01.oga"
    rip_track(info, track, "", target, "oga", "medium")
    audio = mutagen.File(str(target), easy=True)
    assert audio["title"] == ["Ersatz"]
    assert 1.5 < audio.info.length < 2.5


def ffprobe_tags(path):
    import json
    import subprocess

    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags:stream=codec_type:stream_tags", "-of", "json",
                          str(path)], capture_output=True, text=True).stdout
    data = json.loads(out)
    tags = dict(data.get("format", {}).get("tags", {}))
    for stream in data.get("streams", []):       # Ogg: Tags hängen am Audio-Stream (nicht am Cover-Bild)
        if stream.get("codec_type") == "audio":
            tags.update(stream.get("tags", {}))
    return {k.lower(): v for k, v in tags.items()}


@pytest.mark.parametrize("fmt", sorted(FORMATS))
def test_ripped_files_contain_all_metadata(tmp_path, make_audio, fmt):
    """Metadaten der CD landen in jeder Datei – geprüft mit mutagen und unabhängig mit ffprobe."""
    import mutagen

    src = make_audio("cd/1 Audio Track.aiff", seconds=2)
    track = CdTrack(3, 150, 150, title="Über den Dächern", artist="Gastsängerin", source_file=str(src))
    info = CdInfo(1, 1, 300, [CdTrack(1, 0, 0), CdTrack(2, 0, 0), track], album="Größte Hits",
                  artist="Die Band", year=2021, genre="Pop")
    target = tmp_path / "out" / f"Über den Dächern.{FORMATS[fmt].ext}"
    rip_track(info, track, "", target, fmt, "medium", cover=b"\xff\xd8\xff\xe0fakejpeg")
    tags = ffprobe_tags(target)
    assert tags.get("title") == "Über den Dächern"
    assert tags.get("artist") == "Gastsängerin"
    assert tags.get("album") == "Größte Hits"
    assert tags.get("genre") == "Pop"
    assert str(tags.get("date", "")).startswith("2021")
    assert str(tags.get("track", tags.get("tracknumber", ""))).split("/")[0] == "3"
    if fmt == "mp3":
        assert mutagen.File(str(target)).tags.version[:2] == (2, 3)   # für Windows lesbar
    if fmt == "wav":
        raw = target.read_bytes()
        # Windows-Explorer: RIFF-INFO hinter den Audiodaten, Texte in Windows-1252, ID3 dahinter
        assert raw.index(b"data") < raw.index(b"LIST") < raw.index(b"id3 ")
        assert b"INAM" in raw and raw.count(b"RIFF") == 1
        assert mutagen.File(str(target)).info.length > 1.5             # Datei bleibt gültig


def test_wav_info_text_is_windows_1252():
    assert ripper._ansi("Über Ängste – „ok“ € 𝄞 Øresund ŁódŹ") == "Über Ängste – „ok“ € ? Øresund ?ódZ".encode("cp1252")
