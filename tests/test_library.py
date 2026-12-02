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

    # Gelöschte Dateien werden beim nächsten Scan entfernt
    (music / "b" / "lied.flac").unlink()
    lib.scan([music])
    assert lib.stats()["audio"] == 2
