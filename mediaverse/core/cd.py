"""Audio-CD: Inhaltsverzeichnis (TOC) lesen, MusicBrainz-Disc-ID und Metadaten-Abfrage."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from mediaverse import __version__
from mediaverse.core import net
from mediaverse.core.discs import Drive

SECTORS_PER_SECOND = 75
LEAD_IN = 150             # 2 Sekunden Pre-Gap vor dem ersten Track
DATA_TRACK_GAP = 11400    # Abstand Audio-Session → Daten-Session (Enhanced CD)

# Bitte bei Weitergabe ggf. eine Kontakt-URL ergänzen (MusicBrainz-Richtlinie).
MB_USER_AGENT = f"Mediaverse/{__version__} ( https://github.com/Chrisski333/Mediaverse )"


@dataclass
class CdTrack:
    number: int
    offset: int                    # Start-LBA inkl. 150 Sektoren Lead-in
    length: int                    # Länge in Sektoren
    title: str = ""
    artist: str = ""
    source_file: str | None = None  # macOS: AIFF-Datei auf dem gemounteten Volume

    @property
    def duration(self) -> float:
        return self.length / SECTORS_PER_SECOND


@dataclass
class CdInfo:
    first: int
    last: int
    leadout: int
    tracks: list[CdTrack]
    album: str = ""
    artist: str = ""
    year: int | None = None
    genre: str = ""
    cover_url: str = ""
    mb_release_id: str = ""
    extra_releases: list[dict] = field(default_factory=list)

    @property
    def disc_id(self) -> str:
        return musicbrainz_disc_id(self.first, self.last, self.leadout, [t.offset for t in self.tracks])

    @property
    def toc_string(self) -> str:
        return " ".join(str(x) for x in [self.first, self.last, self.leadout] + [t.offset for t in self.tracks])

    @property
    def total_duration(self) -> float:
        return sum(t.duration for t in self.tracks)


def musicbrainz_disc_id(first: int, last: int, leadout: int, offsets: list[int]) -> str:
    """Berechnet die MusicBrainz-Disc-ID (https://musicbrainz.org/doc/Disc_ID_Calculation)."""
    text = f"{first:02X}{last:02X}{leadout:08X}"
    padded = list(offsets) + [0] * (99 - len(offsets))
    text += "".join(f"{o:08X}" for o in padded[:99])
    digest = hashlib.sha1(text.encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii").replace("+", ".").replace("/", "_").replace("=", "-")


def _build_info(entries: list[tuple[int, int, bool]], leadout: int) -> CdInfo:
    """entries: (Tracknummer, Offset inkl. Lead-in, ist_Datentrack)."""
    # Datentracks am Ende (Enhanced CD) ausschließen
    while entries and entries[-1][2]:
        leadout = entries[-1][1] - DATA_TRACK_GAP
        entries = entries[:-1]
    entries = [e for e in entries if not e[2]]
    if not entries:
        raise ValueError("Keine Audio-Tracks gefunden")
    tracks = []
    for i, (num, off, _data) in enumerate(entries):
        end = entries[i + 1][1] if i + 1 < len(entries) else leadout
        tracks.append(CdTrack(num, off, max(0, end - off), title=f"Titel {num}"))
    return CdInfo(entries[0][0], entries[-1][0], leadout, tracks)


# --------------------------------------------------------------------------- TOC lesen

def _toc_linux(device: str) -> CdInfo:
    import fcntl
    import struct

    CDROMREADTOCHDR, CDROMREADTOCENTRY = 0x5305, 0x5306
    CDROM_LBA, CDROM_LEADOUT, CDROM_DATA_TRACK = 0x01, 0xAA, 0x04
    fd = os.open(device, os.O_RDONLY | os.O_NONBLOCK)
    try:
        hdr = fcntl.ioctl(fd, CDROMREADTOCHDR, b"\0\0")
        first, last = hdr[0], hdr[1]
        entries = []
        for num in list(range(first, last + 1)) + [CDROM_LEADOUT]:
            buf = struct.pack("BBBxixxxx", num, 0, CDROM_LBA, 0)
            res = fcntl.ioctl(fd, CDROMREADTOCENTRY, buf)
            track, adr_ctrl, _fmt, lba = struct.unpack("BBBxixxxx", res)
            ctrl = adr_ctrl >> 4
            entries.append((track, lba + LEAD_IN, bool(ctrl & CDROM_DATA_TRACK)))
    finally:
        os.close(fd)
    leadout = entries.pop()[1]
    return _build_info(entries, leadout)


def _toc_windows(device: str) -> CdInfo:
    import ctypes
    from ctypes import wintypes

    class TrackData(ctypes.Structure):
        _fields_ = [("Reserved", ctypes.c_ubyte), ("ControlAdr", ctypes.c_ubyte),
                    ("TrackNumber", ctypes.c_ubyte), ("Reserved1", ctypes.c_ubyte),
                    ("Address", ctypes.c_ubyte * 4)]

    class CdromToc(ctypes.Structure):
        _fields_ = [("Length", ctypes.c_ubyte * 2), ("FirstTrack", ctypes.c_ubyte),
                    ("LastTrack", ctypes.c_ubyte), ("TrackData", TrackData * 100)]

    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    GENERIC_READ, FILE_SHARE_READ, FILE_SHARE_WRITE, OPEN_EXISTING = 0x80000000, 1, 2, 3
    IOCTL_CDROM_READ_TOC = 0x24000
    letter = device.rstrip(":\\")
    handle = kernel32.CreateFileW(f"\\\\.\\{letter}:", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                                  None, OPEN_EXISTING, 0, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        raise OSError(f"Laufwerk {device} kann nicht geöffnet werden")
    try:
        toc = CdromToc()
        returned = wintypes.DWORD()
        ok = kernel32.DeviceIoControl(handle, IOCTL_CDROM_READ_TOC, None, 0, ctypes.byref(toc),
                                      ctypes.sizeof(toc), ctypes.byref(returned), None)
        if not ok:
            raise OSError("TOC konnte nicht gelesen werden (keine Audio-CD?)")
    finally:
        kernel32.CloseHandle(handle)
    entries = []
    count = toc.LastTrack - toc.FirstTrack + 1
    for i in range(count + 1):
        td = toc.TrackData[i]
        m, s, f = td.Address[1], td.Address[2], td.Address[3]
        lba = (m * 60 + s) * 75 + f      # MSF enthält bereits die 150 Lead-in-Sektoren
        control = td.ControlAdr & 0x0F
        entries.append((td.TrackNumber, lba, bool(control & 0x04)))
    leadout = entries.pop()[1]
    return _build_info(entries, leadout)


def _toc_macos(mount: str) -> CdInfo:
    vol = Path(mount)
    toc_file = vol / ".TOC.plist"
    aiffs = sorted(vol.glob("*.aiff"), key=lambda p: int(re.match(r"\d+", p.name).group())
                   if re.match(r"\d+", p.name) else 0)
    data = plistlib.loads(toc_file.read_bytes())
    session = data["Sessions"][0]
    entries = []
    for t in session["Track Array"]:
        is_data = bool(t.get("Data", False))
        entries.append((int(t["Point"]), int(t["Start Block"]) + LEAD_IN, is_data))
    leadout = int(session["Leadout Block"]) + LEAD_IN
    info = _build_info(entries, leadout)
    for track in info.tracks:
        idx = track.number - 1
        if idx < len(aiffs):
            track.source_file = str(aiffs[idx])
    return info


def _toc_cdparanoia(device: str) -> CdInfo:
    exe = shutil.which("cdparanoia")
    if not exe:
        raise OSError("cdparanoia nicht installiert")
    proc = subprocess.run([exe, "-Q", "-d", device], capture_output=True, text=True, timeout=30)
    entries = []
    last_end = 0
    for line in (proc.stderr + proc.stdout).splitlines():
        m = re.match(r"^\s*(\d+)\.\s+(\d+)\s+\[[^\]]+\]\s+(\d+)", line)
        if m:
            num, length, begin = int(m[1]), int(m[2]), int(m[3])
            entries.append((num, begin + LEAD_IN, False))
            last_end = begin + length + LEAD_IN
    if not entries:
        raise OSError("cdparanoia konnte keine Tracks lesen")
    return _build_info(entries, last_end)


def _toc_mpv(device: str) -> CdInfo:
    """Fallback: Kapitel (= Tracks) über libmpv auslesen."""
    from mediaverse.core.mpv_backend import load_mpv

    mpv = load_mpv()
    if mpv is None:
        raise OSError("libmpv nicht verfügbar")
    player = mpv.MPV(vo="null", ao="null", pause=True, cdrom_device=device)
    try:
        player.play("cdda://")
        player.wait_until_playing(timeout=30) if hasattr(player, "wait_until_playing") else None
        chapters = player.chapter_list or []
        duration = player.duration or 0
    finally:
        player.terminate()
    if not chapters:
        chapters = [{"time": 0.0}]
    entries = [(i + 1, LEAD_IN + round(c["time"] * 75), False) for i, c in enumerate(chapters)]
    return _build_info(entries, LEAD_IN + round(duration * 75))


def read_toc(drive: Drive) -> CdInfo:
    errors = []
    if drive.mount and (Path(drive.mount) / ".TOC.plist").exists():
        readers = [lambda: _toc_macos(drive.mount)]
    elif sys.platform == "win32":
        readers = [lambda: _toc_windows(drive.device), lambda: _toc_mpv(drive.device)]
    else:
        readers = [lambda: _toc_linux(drive.device), lambda: _toc_cdparanoia(drive.device),
                   lambda: _toc_mpv(drive.device)]
    for reader in readers:
        try:
            return reader()
        except Exception as exc:
            errors.append(str(exc))
    raise OSError("Inhaltsverzeichnis der CD konnte nicht gelesen werden: " + "; ".join(errors))


# --------------------------------------------------------------------------- MusicBrainz

def _mb_get(path: str, params: dict) -> dict:
    url = f"https://musicbrainz.org/ws/2/{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": MB_USER_AGENT, "Accept": "application/json"})
    with net.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read())


def _credit(credits: list | None) -> str:
    if not credits:
        return ""
    return "".join(c.get("name", "") + c.get("joinphrase", "") for c in credits).strip()


def apply_release(info: CdInfo, release: dict) -> None:
    """Überträgt Album- und Titelinformationen einer MusicBrainz-Veröffentlichung."""
    info.album = release.get("title", "") or info.album
    info.artist = _credit(release.get("artist-credit")) or info.artist
    date = release.get("date") or ""
    info.year = int(date[:4]) if date[:4].isdigit() else info.year
    info.mb_release_id = release.get("id", "")
    if info.mb_release_id and release.get("cover-art-archive", {}).get("front", True):
        info.cover_url = f"https://coverartarchive.org/release/{info.mb_release_id}/front-500"
    media = release.get("media") or []
    disc_id = info.disc_id
    medium = next((m for m in media if any(d.get("id") == disc_id for d in m.get("discs", []))), None)
    if medium is None:
        medium = next((m for m in media if len(m.get("tracks", [])) == len(info.tracks)), media[0] if media else None)
    if not medium:
        return
    mb_tracks = medium.get("tracks", [])
    for track, mbt in zip(info.tracks, mb_tracks):
        track.title = mbt.get("title") or (mbt.get("recording") or {}).get("title") or track.title
        track.artist = _credit(mbt.get("artist-credit")) or info.artist


def lookup_musicbrainz(info: CdInfo) -> bool:
    """Sucht die CD bei MusicBrainz. Gibt True zurück, wenn Daten gefunden wurden."""
    params = {"inc": "artist-credits+recordings", "fmt": "json"}
    try:
        data = _mb_get(f"discid/{info.disc_id}", {**params, "toc": info.toc_string})
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        data = {}
    releases = data.get("releases") or []
    if not releases:
        return False
    # Bevorzugt Veröffentlichungen aus DE/EU, sonst die erste
    releases.sort(key=lambda r: (r.get("country") not in ("DE", "XE", "XW"), r.get("date") or "9999"))
    info.extra_releases = releases
    apply_release(info, releases[0])
    return True


def download_cover(url: str, target: Path) -> Path | None:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": MB_USER_AGENT})
        with net.urlopen(req, timeout=20) as resp:
            target.write_bytes(resp.read())
        return target
    except Exception:
        return None
