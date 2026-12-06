"""Title table of a video DVD, read directly from its IFO files.

libmpv (from version 0.36 on) no longer reports the titles of a DVD, and when it is
asked for the longest title (``dvd://``) it has to open every title to measure it.
On copy-protected discs with dozens of dummy titles this takes minutes and was the
main cause of timeouts when starting a DVD. The IFO files are small (a few KB),
so reading them is fast even on a slowly spinning drive.

Layout (all numbers big endian, sectors of 2048 bytes):

* ``VIDEO_TS.IFO`` (VMGI): at 0xC4 the sector of the title table (TT_SRPT). Each
  12-byte entry describes a title: angles, chapters (PTTs), titleset (VTS) and the
  title's number inside its titleset.
* ``VTS_nn_0.IFO`` (VTSI): at 0xC8 the chapter table (VTS_PTT_SRPT, chapter →
  program chain), at 0xCC the program chains (VTS_PGCIT) with their playback
  time; at 0x200 the audio streams, at 0x254 the subpicture (subtitle) streams.

Only folder structures can be read (a mounted disc, a VIDEO_TS folder). For
unmounted drives and ISO images ``read_titles`` returns ``None`` and libmpv picks
the main title itself.
"""

from __future__ import annotations

import struct
from dataclasses import asdict, dataclass, field
from pathlib import Path

SECTOR = 2048

# Audio coding modes of the VTS audio attributes (bits 7–5 of the first byte)
AUDIO_CODINGS = {0: "ac3", 2: "mpeg1", 3: "mpeg2", 4: "lpcm", 6: "dts"}


@dataclass
class DvdTitle:
    """One title of a DVD (``index`` is 0-based, as in mpv's ``dvd://<index>``)."""

    index: int
    length: float                 # seconds
    chapters: int
    angles: int
    titleset: int
    audio: list[dict] = field(default_factory=list)       # [{"lang", "codec", "channels"}]
    subtitles: list[str] = field(default_factory=list)    # language codes ("" = unknown)

    def to_dict(self) -> dict:
        return asdict(self)


def _u16(data: bytes, pos: int) -> int:
    return struct.unpack_from(">H", data, pos)[0]


def _u32(data: bytes, pos: int) -> int:
    return struct.unpack_from(">I", data, pos)[0]


def _bcd(value: int) -> int:
    """Decodes one BCD byte (0x59 → 59)."""
    return (value >> 4) * 10 + (value & 0x0F)


def playback_time(raw: bytes) -> float:
    """Seconds of a 4-byte DVD playback time (hh mm ss ff, BCD; frame-rate bits in ff)."""
    hours, minutes, seconds, frames = raw[0], raw[1], raw[2], raw[3]
    fps = 30.0 if (frames >> 6) == 3 else 25.0
    return _bcd(hours) * 3600 + _bcd(minutes) * 60 + _bcd(seconds) + _bcd(frames & 0x3F) / fps


def _lang(data: bytes, pos: int) -> str:
    """Two-letter language code at ``pos`` ("" if not set or not printable)."""
    code = data[pos:pos + 2]
    if len(code) == 2 and all(0x61 <= c <= 0x7A for c in code.lower()):
        return code.decode("ascii").lower()
    return ""


def _audio_streams(vtsi: bytes) -> list[dict]:
    """Audio streams of a titleset (VTSI 0x200: count, then 8 bytes per stream)."""
    count = min(_u16(vtsi, 0x200), 8)
    streams = []
    for i in range(count):
        pos = 0x204 + i * 8
        attr = vtsi[pos:pos + 8]
        if not any(attr):
            continue   # unused entry (some authoring tools always declare 8 streams)
        streams.append({
            "lang": _lang(attr, 2) if (attr[0] >> 2) & 0x03 == 1 else "",
            "codec": AUDIO_CODINGS.get(attr[0] >> 5, ""),
            "channels": (attr[1] & 0x07) + 1,
        })
    return streams


def _subtitle_streams(vtsi: bytes) -> list[str]:
    """Languages of the subpicture streams (VTSI 0x254: count, then 6 bytes per stream)."""
    count = min(_u16(vtsi, 0x254), 32)
    langs = []
    for i in range(count):
        pos = 0x256 + i * 6
        attr = vtsi[pos:pos + 6]
        if not any(attr):
            continue   # unused entry
        langs.append(_lang(attr, 2) if attr[0] & 0x03 == 1 else "")
    return langs


def _pgc_times(vtsi: bytes) -> list[float]:
    """Playback time of every program chain of a titleset (index = PGC number - 1)."""
    base = _u32(vtsi, 0xCC) * SECTOR
    count = _u16(vtsi, base)
    times = []
    for i in range(count):
        offset = _u32(vtsi, base + 8 + i * 8 + 4)
        times.append(playback_time(vtsi[base + offset + 4: base + offset + 8]))
    return times


def _title_pgcs(vtsi: bytes, vts_title: int) -> list[int]:
    """Program chain numbers (1-based) used by the chapters of a titleset title."""
    base = _u32(vtsi, 0xC8) * SECTOR
    count = _u16(vtsi, base)
    if not 1 <= vts_title <= count:
        return []
    end = _u32(vtsi, base + 4) + 1            # last byte of the table (relative) + 1
    start = _u32(vtsi, base + 8 + (vts_title - 1) * 4)
    stop = _u32(vtsi, base + 8 + vts_title * 4) if vts_title < count else end
    pgcs: list[int] = []
    for pos in range(base + start, base + stop - 3, 4):
        pgcn = _u16(vtsi, pos)
        if pgcn not in pgcs:
            pgcs.append(pgcn)
    return pgcs


def _find(folder: Path, name: str) -> Path | None:
    """File in ``folder``, ignoring case (discs on case-sensitive systems may differ)."""
    direct = folder / name
    if direct.is_file():
        return direct
    try:
        return next((p for p in folder.iterdir() if p.name.upper() == name), None)
    except OSError:
        return None


def video_ts_folder(root: str | Path) -> Path | None:
    """The VIDEO_TS folder below ``root`` (or ``root`` itself), ``None`` if absent."""
    root = Path(root)
    if root.name.upper() == "VIDEO_TS" and root.is_dir():
        return root
    try:
        return _find(root, "VIDEO_TS") if root.is_dir() else None
    except OSError:
        return None


def read_titles(root: str | Path) -> list[DvdTitle] | None:
    """All titles of the DVD at ``root`` (mount point or folder), ``None`` if unreadable."""
    folder = video_ts_folder(root)
    vmg_file = _find(folder, "VIDEO_TS.IFO") if folder else None
    if vmg_file is None:
        return None
    try:
        vmgi = vmg_file.read_bytes()
        if not vmgi.startswith(b"DVDVIDEO-VMG"):
            return None
        base = _u32(vmgi, 0xC4) * SECTOR
        count = _u16(vmgi, base)
        titlesets: dict[int, bytes | None] = {}
        titles = []
        for i in range(count):
            entry = vmgi[base + 8 + i * 12: base + 20 + i * 12]
            angles, chapters, vts, vts_title = entry[1], _u16(entry, 2), entry[6], entry[7]
            if vts not in titlesets:
                vts_file = _find(folder, f"VTS_{vts:02d}_0.IFO")
                try:
                    data = vts_file.read_bytes() if vts_file else None
                except OSError:
                    data = None
                titlesets[vts] = data if data and data.startswith(b"DVDVIDEO-VTS") else None
            vtsi = titlesets[vts]
            length, audio, subs = 0.0, [], []
            if vtsi is not None:
                try:
                    times = _pgc_times(vtsi)
                    length = sum(times[n - 1] for n in _title_pgcs(vtsi, vts_title) if 0 < n <= len(times))
                    audio, subs = _audio_streams(vtsi), _subtitle_streams(vtsi)
                except (struct.error, IndexError):
                    pass   # damaged titleset: keep the title without details
            titles.append(DvdTitle(i, round(length, 2), chapters, max(1, angles), vts, audio, subs))
        return titles
    except (OSError, struct.error, IndexError):
        return None


def main_title(titles: list[DvdTitle]) -> DvdTitle | None:
    """The main feature: the longest title (the first one if several are equally long)."""
    return max(titles, key=lambda t: (t.length, -t.index)) if titles else None
