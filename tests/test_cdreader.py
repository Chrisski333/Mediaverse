"""Direktes Lesen von Audio-CDs – mit einem Testleser statt eines echten Laufwerks."""

import ctypes
import json
import threading
import urllib.request

import pytest

from mediaverse.core import cdreader
from mediaverse.core.cd import CdInfo, CdTrack
from mediaverse.core.discs import Drive
from mediaverse.core.mpv_backend import load_mpv

SECTORS = 75 * 4  # 4 Sekunden


class FakeReader:
    """Liefert Sektoren aus einer PCM-Datei, deren Pfad als „Gerät“ übergeben wird."""

    def __init__(self, device):
        self.data = open(device, "rb").read()

    def read(self, lba, count, retries=3):
        a = lba * cdreader.SECTOR_BYTES
        return self.data[a: a + count * cdreader.SECTOR_BYTES].ljust(count * cdreader.SECTOR_BYTES, b"\0")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass


@pytest.fixture
def pcm(tmp_path):
    # erkennbares Muster: jeder Sektor beginnt mit seiner Nummer
    data = b"".join(i.to_bytes(4, "little") * (cdreader.SECTOR_BYTES // 4) for i in range(SECTORS))
    path = tmp_path / "disc.pcm"
    path.write_bytes(data)
    return path


def test_linux_ioctl_struct_layout():
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        assert ctypes.sizeof(cdreader.CdAudioReader._ReadAudio) == 24   # wie struct cdrom_read_audio


def test_wav_stream_and_ranges(pcm):
    data = pcm.read_bytes()
    full = b"".join(cdreader.iter_wav(str(pcm), 75, 150, factory=FakeReader))
    assert full[:4] == b"RIFF" and full[8:12] == b"WAVE"
    assert len(full) == 44 + 150 * cdreader.SECTOR_BYTES
    assert full[44:] == data[75 * 2352: 225 * 2352]
    part = b"".join(cdreader.iter_wav(str(pcm), 75, 150, 10_000, 20_000, factory=FakeReader))
    assert part == full[10_000:20_001]


def test_extract_wav(pcm, tmp_path):
    out = cdreader.extract_wav(str(pcm), 0, SECTORS, tmp_path / "t.wav", factory=FakeReader)
    assert out.read_bytes()[44:] == pcm.read_bytes()


@pytest.fixture
def backend(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDIAVERSE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MEDIAVERSE_MPV_OPTS", "ao=null")
    from mediaverse.core.library import Library
    from mediaverse.server.api import Api
    from mediaverse.server.httpserver import Server
    from mediaverse.settings import Settings

    (tmp_path / "home").mkdir()
    api = Api(Settings(tmp_path / "home" / "s.json"), Library(tmp_path / "home" / "l.db"))
    server = Server(api, "tok")
    server.cd_reader_factory = FakeReader
    # direktes Lesen auch auf Systemen simulieren, die es sonst nicht nutzen (macOS liest AIFF-Dateien)
    monkeypatch.setattr(cdreader, "supported", lambda: True)
    api.base_url, api.token = f"http://127.0.0.1:{server.port}", "tok"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield api
    server.shutdown()
    api.shutdown()


def test_cd_items_use_direct_reader_without_cdda(backend, pcm):
    info = CdInfo(1, 2, 150 + SECTORS, [CdTrack(1, 150, 150, "Eins"), CdTrack(2, 300, SECTORS - 150, "Zwei")])
    backend.cds[str(pcm)] = (info, Drive(str(pcm), "Laufwerk", None, "audio_cd"))
    backend.audio.cdda_supported = False
    items = backend.cd_items(str(pcm))
    assert items[1]["url"].startswith(backend.base_url + "/cd/audio.wav?")
    assert "lba=150" in items[1]["url"] and "count=150" in items[1]["url"]
    req = urllib.request.Request(items[1]["url"], headers={"Range": "bytes=44-2395"})
    with urllib.request.urlopen(req) as resp:
        assert resp.status == 206
        body = resp.read()
    assert body == pcm.read_bytes()[150 * 2352: 151 * 2352]   # erster Sektor von Titel 2


@pytest.mark.skipif(load_mpv() is None, reason="libmpv nicht installiert")
def test_cd_track_plays_through_audio_engine(backend, pcm):
    info = CdInfo(1, 1, 150 + SECTORS, [CdTrack(1, 150, SECTORS, "Ganz")])
    backend.cds[str(pcm)] = (info, Drive(str(pcm), "Laufwerk", None, "audio_cd"))
    backend.audio.cdda_supported = False
    q = backend.bus.subscribe()
    item = backend.cd_items(str(pcm))[0]
    token = backend.audio.load(item["url"])
    durations, ended = [], False
    while not ended:
        ev = json.loads(q.get(timeout=20))
        if ev["event"] == "audio.duration":
            durations.append(ev["data"])
        ended = ev["event"] == "audio.ended" and ev["data"]["token"] == token
    assert durations and abs(durations[-1] - 4.0) < 0.1


@pytest.mark.skipif(load_mpv() is None, reason="libmpv nicht installiert")
def test_rip_with_direct_read(pcm, tmp_path, monkeypatch):
    import mutagen

    from mediaverse.core.ripper import rip_track

    monkeypatch.setattr(cdreader, "CdAudioReader", FakeReader)
    track = CdTrack(1, 150, SECTORS, "Direkt gelesen")
    info = CdInfo(1, 1, 150 + SECTORS, [track], album="A", artist="B")
    progress = []
    out = rip_track(info, track, str(pcm), tmp_path / "o" / "01.mp3", "mp3", direct_read=True,
                    use_paranoia=False, progress=progress.append)
    audio = mutagen.File(str(out), easy=True)
    assert audio["title"] == ["Direkt gelesen"] and 3.8 < audio.info.length < 4.3
    assert progress == sorted(progress) and progress[-1] == 1.0
