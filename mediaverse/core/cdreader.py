"""Direct reading of audio CD sectors (without libmpv/libcdio).

Many libmpv builds – in particular the common Windows builds – lack CD support
(``cdda://`` and the ``cdrom-device`` option are missing). This module therefore
reads the audio data itself:

* Windows: ``DeviceIoControl(IOCTL_CDROM_RAW_READ)``
* Linux:   ``ioctl(CDROMREADAUDIO)``

A sector (frame) holds 2352 bytes of PCM: 588 stereo samples, 16 bit, 44.1 kHz,
little endian – exactly the content of a WAV file without its header.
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
LEAD_IN = 150                 # TOC offsets include 150 sectors of lead-in
WAV_HEADER_BYTES = 44
_CHUNK_SECTORS = 24           # max. ~56 KB per read command (Windows allows < 64 KB)

# One lock per drive (see device_lock)
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def device_lock(device: str) -> threading.Lock:
    """Lock for a drive: it can serve only one read operation at a time.

    Simultaneous reads (e.g. playback and ripping) would make the drive seek back
    and forth constantly and fail with read errors.
    """
    with _locks_guard:
        return _locks.setdefault(device, threading.Lock())


def supported() -> bool:
    """True on the platforms for which direct sector reading is implemented."""
    return sys.platform == "win32" or sys.platform.startswith("linux")


def wav_header(data_bytes: int) -> bytes:
    """44-byte RIFF/WAVE header for 16-bit stereo PCM at 44.1 kHz with ``data_bytes`` of data."""
    return struct.pack(
        "<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + data_bytes, b"WAVE", b"fmt ", 16, 1, 2, 44100,
        44100 * 4, 4, 16, b"data", data_bytes,
    )


class CdAudioReader:
    """Reads raw audio sectors. ``lba`` is given *without* the 150 lead-in sectors."""

    def __init__(self, device: str) -> None:
        self.device = device
        self._handle = None
        self._fd: int | None = None
        if sys.platform == "win32":
            self._open_windows()
        elif sys.platform.startswith("linux"):
            # O_NONBLOCK: open even if the drive reports "not ready" for a moment
            self._fd = os.open(device, os.O_RDONLY | os.O_NONBLOCK)
        else:
            raise OSError("Direktes Lesen von CDs wird auf diesem System nicht unterstützt")

    # ------------------------------------------------------------------ Windows

    def _open_windows(self) -> None:
        """Opens the drive "\\\\.\\X:" with GENERIC_READ and shared read/write access."""
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        kernel32.CreateFileW.restype = wintypes.HANDLE
        letter = self.device.rstrip(":\\/")
        handle = kernel32.CreateFileW(f"\\\\.\\{letter}:", 0x80000000, 1 | 2, None, 3, 0, None)
        if handle in (None, wintypes.HANDLE(-1).value):
            raise OSError(f"Laufwerk {self.device} kann nicht geöffnet werden")
        self._handle = handle

    def _read_windows(self, lba: int, count: int) -> bytes:
        """Reads ``count`` sectors via IOCTL_CDROM_RAW_READ (structure RAW_READ_INFO)."""
        from ctypes import wintypes

        class RawReadInfo(ctypes.Structure):
            _fields_ = [("DiskOffset", ctypes.c_longlong), ("SectorCount", wintypes.ULONG),
                        ("TrackMode", ctypes.c_int)]

        IOCTL_CDROM_RAW_READ, CDDA = 0x0002403E, 2
        # DiskOffset is counted in 2048-byte "cooked" sectors, even for raw audio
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
        """Reads ``count`` sectors via the CDROMREADAUDIO ioctl."""
        import fcntl

        CDROMREADAUDIO, CDROM_LBA = 0x530E, 0x01
        buf = ctypes.create_string_buffer(count * SECTOR_BYTES)
        req = self._ReadAudio(lba, CDROM_LBA, count, ctypes.addressof(buf))
        fcntl.ioctl(self._fd, CDROMREADAUDIO, req)
        return buf.raw

    # ------------------------------------------------------------------ common

    def read(self, lba: int, count: int, retries: int = 3) -> bytes:
        """Reads ``count`` sectors starting at ``lba``.

        Failed reads are retried; if a chunk keeps failing, its sectors are read one
        by one so that only the actually defective sectors become silence.
        """
        out = bytearray()
        pos, end = lba, lba + count
        while pos < end:
            n = min(_CHUNK_SECTORS, end - pos)
            for attempt in range(retries):
                try:
                    data = self._read_windows(pos, n) if self._handle is not None else self._read_linux(pos, n)
                    if len(data) < n * SECTOR_BYTES:   # short read: pad with silence
                        data += b"\0" * (n * SECTOR_BYTES - len(data))
                    break
                except OSError:
                    if attempt == retries - 1:
                        if n > 1:  # re-read one by one so that only defective sectors stay silent
                            data = b"".join(self.read(pos + k, 1, retries) for k in range(n))
                        else:
                            data = b"\0" * SECTOR_BYTES
            out += data
            pos += n
        return bytes(out)

    def close(self) -> None:
        """Closes the drive handle/file descriptor (may be called more than once)."""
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


# Creates a reader for a device (replaceable in tests)
ReaderFactory = Callable[[str], CdAudioReader]


def iter_wav(device: str, lba: int, count: int, start_byte: int = 0, end_byte: int | None = None,
             factory: ReaderFactory | None = None) -> Iterator[bytes]:
    """Yields a track as WAV file (header + PCM), or the byte range [start_byte, end_byte] of it.

    Used to stream CD tracks over HTTP; byte ranges allow seeking in the player.
    """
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
            # Map the byte position in the WAV file to sector and offset within it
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
    """Writes a track as WAV file (for ripping); ``progress`` receives 0…1.

    Raises ``InterruptedError`` when ``cancel`` is set.
    """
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
