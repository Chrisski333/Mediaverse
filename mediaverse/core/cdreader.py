"""Direktes Auslesen von Audio-CD-Sektoren (ohne libmpv/libcdio).

Viele libmpv-Builds – insbesondere die üblichen Windows-Builds – enthalten keine
CD-Unterstützung (``cdda://`` und die Option ``cdrom-device`` fehlen). Dieses Modul
liest die Audiodaten daher selbst:

* Windows: ``DeviceIoControl(IOCTL_CDROM_RAW_READ)``
* Linux:   ``ioctl(CDROMREADAUDIO)``

Ein Sektor (Frame) enthält 2352 Byte PCM: 588 Stereo-Samples, 16 Bit, 44,1 kHz,
Little Endian – also genau den Inhalt einer WAV-Datei ohne Kopf.
"""

from __future__ import annotations

import ctypes
import os
import struct
import sys
import threading
from pathlib import Path
from typing import Callable, Iterator

SECTOR_BYTES = 2352
LEAD_IN = 150                 # TOC-Offsets enthalten 150 Sektoren Vorlauf
WAV_HEADER_BYTES = 44
_CHUNK_SECTORS = 24           # max. ~56 KB pro Lesebefehl (Windows erlaubt < 64 KB)

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def device_lock(device: str) -> threading.Lock:
    """Ein Laufwerk kann nur von einem Lesevorgang gleichzeitig genutzt werden."""
    with _locks_guard:
        return _locks.setdefault(device, threading.Lock())


def supported() -> bool:
    return sys.platform == "win32" or sys.platform.startswith("linux")


def wav_header(data_bytes: int) -> bytes:
    return struct.pack(
        "<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + data_bytes, b"WAVE", b"fmt ", 16, 1, 2, 44100,
        44100 * 4, 4, 16, b"data", data_bytes,
    )


class CdAudioReader:
    """Liest rohe Audio-Sektoren. ``lba`` ohne die 150 Sektoren Vorlauf."""

    def __init__(self, device: str) -> None:
        self.device = device
        self._handle = None
        self._fd: int | None = None
        if sys.platform == "win32":
            self._open_windows()
        elif sys.platform.startswith("linux"):
            self._fd = os.open(device, os.O_RDONLY | os.O_NONBLOCK)
        else:
            raise OSError("Direktes Lesen von CDs wird auf diesem System nicht unterstützt")

    # ------------------------------------------------------------------ Windows

    def _open_windows(self) -> None:
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        kernel32.CreateFileW.restype = wintypes.HANDLE
        letter = self.device.rstrip(":\\/")
        handle = kernel32.CreateFileW(f"\\\\.\\{letter}:", 0x80000000, 1 | 2, None, 3, 0, None)
        if handle in (None, wintypes.HANDLE(-1).value):
            raise OSError(f"Laufwerk {self.device} kann nicht geöffnet werden")
        self._handle = handle

    def _read_windows(self, lba: int, count: int) -> bytes:
        from ctypes import wintypes

        class RawReadInfo(ctypes.Structure):
            _fields_ = [("DiskOffset", ctypes.c_longlong), ("SectorCount", wintypes.ULONG),
                        ("TrackMode", ctypes.c_int)]

        IOCTL_CDROM_RAW_READ, CDDA = 0x0002403E, 2
        info = RawReadInfo(lba * 2048, count, CDDA)
        buf = ctypes.create_string_buffer(count * SECTOR_BYTES)
        returned = wintypes.DWORD()
        ok = ctypes.windll.kernel32.DeviceIoControl(  # type: ignore[attr-defined]
            self._handle, IOCTL_CDROM_RAW_READ, ctypes.byref(info), ctypes.sizeof(info),
            buf, len(buf), ctypes.byref(returned), None)
        if not ok:
            raise OSError(f"Lesefehler bei Sektor {lba} (Windows-Fehler {ctypes.GetLastError()})")
        return buf.raw[: returned.value]

    # ------------------------------------------------------------------ Linux

    class _ReadAudio(ctypes.Structure):
        # struct cdrom_read_audio { union cdrom_addr addr; __u8 addr_format; int nframes; __u8 *buf; }
        _fields_ = [("lba", ctypes.c_int), ("addr_format", ctypes.c_ubyte),
                    ("nframes", ctypes.c_int), ("buf", ctypes.c_void_p)]

    def _read_linux(self, lba: int, count: int) -> bytes:
        import fcntl

        CDROMREADAUDIO, CDROM_LBA = 0x530E, 0x01
        buf = ctypes.create_string_buffer(count * SECTOR_BYTES)
        req = self._ReadAudio(lba, CDROM_LBA, count, ctypes.addressof(buf))
        fcntl.ioctl(self._fd, CDROMREADAUDIO, req)
        return buf.raw

    # ------------------------------------------------------------------ Allgemein

    def read(self, lba: int, count: int, retries: int = 3) -> bytes:
        """Liest ``count`` Sektoren ab ``lba``; bei Fehlern mehrere Versuche, zuletzt Stille."""
        out = bytearray()
        pos, end = lba, lba + count
        while pos < end:
            n = min(_CHUNK_SECTORS, end - pos)
            for attempt in range(retries):
                try:
                    data = self._read_windows(pos, n) if self._handle is not None else self._read_linux(pos, n)
                    if len(data) < n * SECTOR_BYTES:
                        data += b"\0" * (n * SECTOR_BYTES - len(data))
                    break
                except OSError:
                    if attempt == retries - 1:
                        if n > 1:  # einzeln nachlesen, damit nur defekte Sektoren stumm bleiben
                            data = b"".join(self.read(pos + k, 1, retries) for k in range(n))
                        else:
                            data = b"\0" * SECTOR_BYTES
            out += data
            pos += n
        return bytes(out)

    def close(self) -> None:
        if self._handle is not None:
            ctypes.windll.kernel32.CloseHandle(self._handle)  # type: ignore[attr-defined]
            self._handle = None
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def __enter__(self) -> "CdAudioReader":
        return self

    def __exit__(self, *_exc) -> None:  # noqa: ANN002
        self.close()


ReaderFactory = Callable[[str], CdAudioReader]


def iter_wav(device: str, lba: int, count: int, start_byte: int = 0, end_byte: int | None = None,
             factory: ReaderFactory | None = None) -> Iterator[bytes]:
    """Liefert eine WAV-Datei (Kopf + PCM) bzw. den Byte-Bereich [start_byte, end_byte]."""
    total = WAV_HEADER_BYTES + count * SECTOR_BYTES
    end_byte = total - 1 if end_byte is None else min(end_byte, total - 1)
    pos = start_byte
    if pos < WAV_HEADER_BYTES:
        header = wav_header(count * SECTOR_BYTES)
        yield header[pos: min(WAV_HEADER_BYTES, end_byte + 1)]
        pos = WAV_HEADER_BYTES
    if pos > end_byte:
        return
    with device_lock(device), (factory or CdAudioReader)(device) as reader:
        while pos <= end_byte:
            data_pos = pos - WAV_HEADER_BYTES
            sector = data_pos // SECTOR_BYTES
            skip = data_pos % SECTOR_BYTES
            n = min(_CHUNK_SECTORS * 4, count - sector)
            chunk = reader.read(lba + sector, n)[skip:]
            chunk = chunk[: end_byte - pos + 1]
            if not chunk:
                break
            yield chunk
            pos += len(chunk)


def extract_wav(device: str, lba: int, count: int, target: Path,
                progress: Callable[[float], None] | None = None,
                cancel: threading.Event | None = None,
                factory: ReaderFactory | None = None) -> Path:
    """Schreibt einen Track als WAV-Datei (für das Rippen)."""
    done = 0
    with open(target, "wb") as fh:
        fh.write(wav_header(count * SECTOR_BYTES))
        with device_lock(device), (factory or CdAudioReader)(device) as reader:
            while done < count:
                if cancel is not None and cancel.is_set():
                    raise InterruptedError
                n = min(_CHUNK_SECTORS * 4, count - done)
                fh.write(reader.read(lba + done, n))
                done += n
                if progress:
                    progress(done / count)
    return target
