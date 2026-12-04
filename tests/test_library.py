"""Tests for the media library (scan, queries, playlists, pruning)."""

import os
from pathlib import Path

from mediaverse.core.library import Library


def test_scan_and_query(tmp_path, make_audio):
    music = tmp_path / "music"
    make_audio("music/a/01.mp3", tags={"title": "Eins", "artist": "Band", "album": "Debüt",
                                       "track": "1/2", "date": "2001"})
    make_audio("music/a/02.mp3", tags={"title": "Zwei", "artist": "Band", "album": "Debüt",
                                       "track": "2/2", "date": "2001"})
    make_audio("music/b/lied.flac", tags={"title": "Solo", "artist": "Andere"})
    make_audio("music/video.mkv", codec_args=("-f", "matroska"))

    lib = Library(tmp_path / "lib.db", tmp_path / "covers")
    assert lib.scan([music]) == 4
    assert lib.stats() == {"audio": 3, "video": 1}

    tracks = lib.tracks()
    assert [t.title for t in tracks] == ["Solo", "Eins", "Zwei"]
    assert tracks[1].track_no == 1 and tracks[1].year == 2001
    assert tracks[1].duration and tracks[1].duration > 0.5

    albums = lib.albums()
    assert len(albums) == 1 and albums[0].name == "Debüt" and albums[0].track_count == 2
    assert [a for a, _ in lib.artists()] == ["Andere", "Band"]
    assert len(lib.tracks(search="zwei")) == 1

    pl = lib.create_playlist("Favoriten")
    lib.add_to_playlist(pl, [tracks[2].id, tracks[0].id])
    assert [t.title for t in lib.playlist_tracks(pl)] == ["Zwei", "Solo"]
    lib.remove_from_playlist(pl, [0])
    assert [t.title for t in lib.playlist_tracks(pl)] == ["Solo"]

    # Deleted files are removed during the next scan
    (music / "b" / "lied.flac").unlink()
    lib.scan([music])
    assert lib.stats()["audio"] == 2


def _paths(lib: Library) -> set[str]:
    return {row[0] for row in lib._conn().execute("SELECT path FROM media")}


def _insert(lib: Library, *paths: str) -> None:
    conn = lib._conn()
    for p in paths:
        conn.execute("INSERT INTO media (path, kind) VALUES (?, 'audio')", (p,))
    conn.commit()


def test_prune_keeps_files_of_unreachable_drives(tmp_path: Path):
    lib = Library(tmp_path / "db.sqlite")
    root = tmp_path / "music"
    (root / "album").mkdir(parents=True)
    kept = root / "album" / "present.mp3"
    kept.write_bytes(b"x")
    gone_drive = tmp_path / "unplugged-drive"          # does not exist (drive disconnected)
    _insert(lib, str(kept), str(root / "album" / "deleted.mp3"),
            str(root / "deleted-folder" / "track.mp3"), str(gone_drive / "track.mp3"))

    removed = lib.prune_missing([root, gone_drive])

    assert removed == 2
    assert _paths(lib) == {str(kept), str(gone_drive / "track.mp3")}


def test_remove_folder_matches_exact_prefix_only(tmp_path: Path):
    lib = Library(tmp_path / "db.sqlite")
    # Paths as the scanner stores them (native separators, i.e. backslashes on Windows)
    p1, p2, p3, p4 = (str(tmp_path / d / f) for d, f in
                      (("a_b", "1.mp3"), ("a%b", "2.mp3"), ("aXb", "3.mp3"), ("a_bc", "4.mp3")))
    # "%" and "_" must not act as wildcards, and "a_b" must not remove "a_bc"
    _insert(lib, p1, p2, p3, p4)

    lib.remove_folder(tmp_path / "a_b")
    assert _paths(lib) == {p2, p3, p4}

    lib.remove_folder(f"{tmp_path / 'a%b'}{os.sep}")   # trailing separator is ignored
    assert _paths(lib) == {p3, p4}
