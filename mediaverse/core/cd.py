"""Audio CD: reading the table of contents (TOC), MusicBrainz disc ID and metadata lookup.

The TOC (track start sectors and lead-out) is read with the platform's own means
(ioctl on Linux, DeviceIoControl on Windows, the .TOC.plist of the mounted volume
on macOS) and, as fallbacks, with cdparanoia or libmpv. From the TOC the
MusicBrainz disc ID is computed, which identifies the CD in the MusicBrainz
database.
"""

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
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from mediaverse import __version__
from mediaverse.core import net
from mediaverse.core.discs import Drive

SECTORS_PER_SECOND = 75   # an audio CD sector holds 1/75 s (2352 bytes of 44.1 kHz stereo PCM)
LEAD_IN = 150             # 2 seconds pre-gap before the first track
DATA_TRACK_GAP = 11400    # distance audio session → data session (Enhanced CD)

# MusicBrainz requires a meaningful user agent with contact information
# (https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting). Forks should put
# their own contact URL here.
MB_USER_AGENT = f"Mediaverse/{__version__} ( https://github.com/Chrisski333/Mediaverse )"


@dataclass
class CdTrack:
    """One audio track of a CD."""

    number: int
    offset: int                    # start LBA including the 150 lead-in sectors
    length: int                    # length in sectors
    title: str = ""
    artist: str = ""
    source_file: str | None = None  # macOS: AIFF file on the mounted volume

    @property
    def duration(self) -> float:
        """Duration in seconds."""
        return self.length / SECTORS_PER_SECOND


@dataclass
class CdInfo:
    """Table of contents plus (after a lookup) album metadata of an audio CD."""

    first: int        # number of the first audio track
    last: int         # number of the last audio track
    leadout: int      # sector after the last audio track (including lead-in)
    tracks: list[CdTrack]
    album: str = ""
    artist: str = ""
    year: int | None = None
    genre: str = ""
    cover_url: str = ""
    mb_release_id: str = ""
    extra_releases: list[dict] = field(default_factory=list)   # all MusicBrainz matches

    @property
    def disc_id(self) -> str:
        """MusicBrainz disc ID of this CD."""
        return musicbrainz_disc_id(self.first, self.last, self.leadout, [t.offset for t in self.tracks])

    @property
    def toc_string(self) -> str:
        """TOC in the form MusicBrainz expects for fuzzy matching ("first last leadout offsets…")."""
        return " ".join(str(x) for x in [self.first, self.last, self.leadout] + [t.offset for t in self.tracks])

    @property
    def total_duration(self) -> float:
        """Total playing time in seconds."""
        return sum(t.duration for t in self.tracks)


def musicbrainz_disc_id(first: int, last: int, leadout: int, offsets: list[int]) -> str:
    """Computes the MusicBrainz disc ID (https://musicbrainz.org/doc/Disc_ID_Calculation).

    SHA-1 over the hexadecimal TOC (always 99 track offsets, padded with zeros),
    encoded as base64 with the URL-safe substitutions defined by MusicBrainz.
    """
    text = f"{first:02X}{last:02X}{leadout:08X}"
    padded = list(offsets) + [0] * (99 - len(offsets))
    text += "".join(f"{o:08X}" for o in padded[:99])
    digest = hashlib.sha1(text.encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii").replace("+", ".").replace("/", "_").replace("=", "-")


def _build_info(entries: list[tuple[int, int, bool]], leadout: int) -> CdInfo:
    """Builds a ``CdInfo`` from raw TOC entries.

    ``entries`` are tuples (track number, offset including lead-in, is_data_track).
    Data tracks are not playable audio and are dropped. For an Enhanced CD (data
    session after the audio session) the audio lead-out lies DATA_TRACK_GAP sectors
    before the data track – this is also what the MusicBrainz disc ID expects.
    """
    # Exclude data tracks at the end (Enhanced CD)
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


# --------------------------------------------------------------------------- reading the TOC

def _toc_linux(device: str) -> CdInfo:
    """TOC via the Linux CD-ROM ioctls (linux/cdrom.h)."""
    import fcntl
    import struct

    CDROMREADTOCHDR, CDROMREADTOCENTRY = 0x5305, 0x5306
    CDROM_LBA, CDROM_LEADOUT, CDROM_DATA_TRACK = 0x01, 0xAA, 0x04
    # O_NONBLOCK: open even if the drive reports "not ready" (as /usr/bin/eject does)
    fd = os.open(device, os.O_RDONLY | os.O_NONBLOCK)
    try:
        hdr = fcntl.ioctl(fd, CDROMREADTOCHDR, b"\0\0")
        first, last = hdr[0], hdr[1]
        entries = []
        for num in list(range(first, last + 1)) + [CDROM_LEADOUT]:
            # struct cdrom_tocentry: track, adr:4/ctrl:4, format, union addr (int), datamode
            buf = struct.pack("BBBxixxxx", num, 0, CDROM_LBA, 0)
            res = fcntl.ioctl(fd, CDROMREADTOCENTRY, buf)
            track, adr_ctrl, _fmt, lba = struct.unpack("BBBxixxxx", res)
            ctrl = adr_ctrl >> 4
            entries.append((track, lba + LEAD_IN, bool(ctrl & CDROM_DATA_TRACK)))
    finally:
        os.close(fd)
    leadout = entries.pop()[1]   # the last entry is the lead-out
    return _build_info(entries, leadout)


def _toc_windows(device: str) -> CdInfo:
    """TOC via IOCTL_CDROM_READ_TOC (ntddcdrm.h); ``device`` is a drive letter like "D:"."""
    import ctypes
    from ctypes import wintypes

    # Structures TRACK_DATA and CDROM_TOC from ntddcdrm.h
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
    for i in range(count + 1):   # + 1: the lead-out follows the last track
        td = toc.TrackData[i]
        m, s, f = td.Address[1], td.Address[2], td.Address[3]
        lba = (m * 60 + s) * 75 + f      # MSF already contains the 150 lead-in sectors
        control = td.ControlAdr & 0x0F
        entries.append((td.TrackNumber, lba, bool(control & 0x04)))
    leadout = entries.pop()[1]
    return _build_info(entries, leadout)


def _toc_macos(mount: str) -> CdInfo:
    """TOC from the hidden .TOC.plist of the audio CD volume mounted by macOS.

    macOS also offers each track as "1 Audio Track.aiff" etc.; these files are
    assigned to the tracks (``source_file``) and used for playback and ripping.
    """
    vol = Path(mount)
    toc_file = vol / ".TOC.plist"
    # Sort numerically by the leading track number ("10 …" after "9 …")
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
    """TOC from the output of ``cdparanoia -Q`` (fallback on Linux)."""
    exe = shutil.which("cdparanoia")
    if not exe:
        raise OSError("cdparanoia nicht installiert")
    proc = subprocess.run([exe, "-Q", "-d", device], capture_output=True, text=True, timeout=30,
                          stdin=subprocess.DEVNULL)
    entries = []
    last_end = 0
    # cdparanoia prints the table to stderr, lines like
    #   "  1.    16503 [03:40.03]        0 [00:00.00]    no   no  2"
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
    """Fallback: read the chapters (= tracks) via libmpv.

    libmpv's cdda demuxer exposes each track as a chapter. Data tracks cannot be
    recognised this way, so the disc ID may differ for Enhanced CDs.
    """
    from mediaverse.core.mpv_backend import load_mpv

    mpv = load_mpv()
    if mpv is None:
        raise OSError("libmpv nicht verfügbar")
    player = mpv.MPV(vo="null", ao="null", pause=True, cdrom_device=device)
    try:
        player.play("cdda://")
        # The player stays paused, so "wait_until_playing" would never return (earlier
        # versions always ran into its timeout here). Instead wait until the file is
        # loaded, which makes the duration and the chapter list available.
        player.wait_for_property("duration", lambda value: value is not None, timeout=30)
        chapters = player.chapter_list or []
        duration = player.duration or 0
    finally:
        player.terminate()
    if not chapters:
        chapters = [{"time": 0.0}]
    entries = [(i + 1, LEAD_IN + round(c["time"] * 75), False) for i, c in enumerate(chapters)]
    return _build_info(entries, LEAD_IN + round(duration * 75))


def read_toc(drive: Drive) -> CdInfo:
    """Reads the TOC with the best method for the platform, trying fallbacks in order."""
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
    """GET request to the MusicBrainz web service (JSON)."""
    url = f"https://musicbrainz.org/ws/2/{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": MB_USER_AGENT, "Accept": "application/json"})
    with net.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read())


def _credit(credits: list | None) -> str:
    """Joins an "artist-credit" list to a name ("A feat. B")."""
    if not credits:
        return ""
    return "".join(c.get("name", "") + c.get("joinphrase", "") for c in credits).strip()


def apply_release(info: CdInfo, release: dict) -> None:
    """Applies album and track information of a MusicBrainz release to ``info``.

    A release can contain several media (double CDs): the medium containing this
    disc ID is used, else one with the same number of tracks, else the first one.
    """
    info.album = release.get("title", "") or info.album
    info.artist = _credit(release.get("artist-credit")) or info.artist
    date = release.get("date") or ""
    info.year = int(date[:4]) if date[:4].isdigit() else info.year
    info.mb_release_id = release.get("id", "")
    # Front cover from the Cover Art Archive (if the release is known to have one)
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
    """Looks the CD up at MusicBrainz; returns True if data was found.

    The TOC is sent along so that MusicBrainz can also return fuzzy matches for
    CDs whose exact disc ID is not yet known.
    """
    params = {"inc": "artist-credits+recordings", "fmt": "json"}
    try:
        data = _mb_get(f"discid/{info.disc_id}", {**params, "toc": info.toc_string})
    except urllib.error.HTTPError as exc:
        if exc.code != 404:   # 404 = disc unknown, not an error
            raise
        data = {}
    releases = data.get("releases") or []
    if not releases:
        return False
    # Prefer releases from Germany/Europe/worldwide, then the oldest one
    releases.sort(key=lambda r: (r.get("country") not in ("DE", "XE", "XW"), r.get("date") or "9999"))
    info.extra_releases = releases
    apply_release(info, releases[0])
    return True


def download_cover(url: str, target: Path) -> Path | None:
    """Downloads a cover image to ``target``; returns ``None`` on failure."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": MB_USER_AGENT})
        with net.urlopen(req, timeout=20) as resp:
            target.write_bytes(resp.read())
        return target
    except Exception:
        return None
