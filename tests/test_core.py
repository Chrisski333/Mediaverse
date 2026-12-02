from pathlib import Path

from mediaverse.core.cd import CdInfo, CdTrack, _build_info, musicbrainz_disc_id
from mediaverse.core.formats import format_duration, is_stream_url, media_kind
from mediaverse.core.playlist_files import parse_m3u, parse_pls
from mediaverse.core.ripper import build_target, sanitize
from mediaverse.core.streams import stations_from_m3u


def test_media_kind():
    assert media_kind("a/b/song.MP3") == "audio"
    assert media_kind("film.mkv") == "video"
    assert media_kind("notes.txt") is None


def test_stream_url():
    assert is_stream_url("https://example.org/live.m3u8")
    assert not is_stream_url("/home/user/file.mp3")


def test_format_duration():
    assert format_duration(65) == "1:05"
    assert format_duration(3725) == "1:02:05"
    assert format_duration(None) == "–:––"


def test_disc_id_matches_libdiscid_reference():
    offsets = [150, 18901, 39738, 59557, 79152, 100126, 124833, 147278, 166336, 182560]
    assert musicbrainz_disc_id(1, 10, 206535, offsets) == "Wn8eRBtfLDfM0qjYPdxrz.Zjs_U-"


def test_enhanced_cd_data_track_is_dropped():
    info = _build_info([(1, 150, False), (2, 20000, False), (3, 60000, True)], 90000)
    assert [t.number for t in info.tracks] == [1, 2]
    assert info.leadout == 60000 - 11400
    assert info.tracks[1].length == info.leadout - 20000


def test_parse_m3u_with_attributes():
    text = (
        '#EXTM3U\n#EXTINF:-1 tvg-id="das.de" tvg-logo="https://x/logo.png" group-title="News",Das Erste\n'
        "https://example.org/daserste.m3u8\n#EXTINF:123,Lokales Lied\nmusik/lied.mp3\n"
    )
    entries = parse_m3u(text, Path("/base"))
    assert entries[0].title == "Das Erste"
    assert entries[0].logo == "https://x/logo.png"
    assert entries[0].group == "News"
    assert entries[1].duration == 123
    assert entries[1].url.endswith("lied.mp3") and "base" in entries[1].url
    stations = stations_from_m3u(text)
    assert len(stations) == 1 and stations[0].name == "Das Erste"


def test_parse_pls():
    text = "[playlist]\nFile1=http://radio.example/stream\nTitle1=Radio\nLength1=-1\nNumberOfEntries=1\n"
    entries = parse_pls(text)
    assert entries[0].url == "http://radio.example/stream"
    assert entries[0].title == "Radio"
    assert entries[0].duration is None


def test_rip_target_path_is_sanitized(tmp_path):
    info = CdInfo(1, 1, 1000, [CdTrack(3, 150, 850, title='Wer? Wie: Was/Warum')], album="Album*",
                  artist="AC/DC")
    target = build_target(tmp_path, "{albumartist}/{album}/{track:02d} {title}", info, info.tracks[0], "mp3")
    assert target == tmp_path / "AC_DC" / "Album_" / "03 Wer_ Wie_ Was_Warum.mp3"
    assert sanitize("CON") == "_CON"
