"""Erkennung optischer Laufwerke und eingelegter Medien (CD, DVD, Blu-ray)."""

from __future__ import annotations

import glob
import os
import string
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

EMPTY, AUDIO_CD, DVD, BLURAY, DATA, UNKNOWN = "empty", "audio_cd", "dvd", "bluray", "data", "unknown"

TYPE_LABELS = {
    EMPTY: "Kein Medium",
    AUDIO_CD: "Audio-CD",
    DVD: "DVD-Video",
    BLURAY: "Blu-ray",
    DATA: "Daten-Disc",
    UNKNOWN: "Unbekannt",
}


@dataclass
class Drive:
    device: str               # /dev/sr0, D:, /dev/disk2
    name: str                 # Anzeigename
    mount: str | None = None  # Einhängepunkt, falls gemountet
    disc_type: str = UNKNOWN
    label: str = ""

    @property
    def type_label(self) -> str:
        return TYPE_LABELS.get(self.disc_type, self.disc_type)

    def mpv_url(self, title: int | None = None) -> tuple[str, dict]:
        """URL und Optionen für mpv, um das eingelegte Medium abzuspielen."""
        if self.disc_type == DVD:
            dev = self.mount or self.device
            return (f"dvd://{title}" if title is not None else "dvd://"), {"dvd-device": dev}
        if self.disc_type == BLURAY:
            dev = self.mount or self.device
            return (f"bd://{title}" if title is not None else "bd://"), {"bluray-device": dev}
        if self.disc_type == AUDIO_CD:
            return "cdda://", {"cdrom-device": self.device}
        return (self.mount or self.device), {}


def _classify_mount(mount: str | None) -> str | None:
    if not mount:
        return None
    root = Path(mount)
    try:
        names = {p.name.upper() for p in root.iterdir()}
    except OSError:
        return None
    if "BDMV" in names:
        return BLURAY
    if "VIDEO_TS" in names:
        return DVD
    if any(n.endswith(".CDA") for n in names) or any(n.endswith(".AIFF") for n in names):
        return AUDIO_CD
    return DATA


# --------------------------------------------------------------------------- Linux

def _linux_mounts() -> dict[str, str]:
    mounts = {}
    try:
        with open("/proc/mounts", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 2:
                    mounts[os.path.realpath(parts[0])] = parts[1].replace("\\040", " ")
    except OSError:
        pass
    return mounts


def _linux_disc_status(device: str) -> str:
    """Nutzt ioctl CDROM_DISC_STATUS / CDROM_DRIVE_STATUS."""
    import fcntl

    CDROM_DRIVE_STATUS, CDROM_DISC_STATUS = 0x5326, 0x5327
    CDS_NO_DISC, CDS_TRAY_OPEN, CDS_DRIVE_NOT_READY = 1, 2, 3
    CDS_AUDIO, CDS_MIXED = 100, 105
    try:
        fd = os.open(device, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return UNKNOWN
    try:
        drive = fcntl.ioctl(fd, CDROM_DRIVE_STATUS, 0)
        if drive in (CDS_NO_DISC, CDS_TRAY_OPEN, CDS_DRIVE_NOT_READY):
            return EMPTY
        disc = fcntl.ioctl(fd, CDROM_DISC_STATUS, 0)
        if disc in (CDS_AUDIO, CDS_MIXED):
            return AUDIO_CD
        if disc == CDS_NO_DISC:
            return EMPTY
        return DATA
    except OSError:
        return UNKNOWN
    finally:
        os.close(fd)


def _linux_label(device: str) -> str:
    try:
        out = subprocess.run(
            ["blkid", "-s", "LABEL", "-o", "value", device],
            capture_output=True, text=True, timeout=3,
        )
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _linux_udev_props(device: str) -> dict[str, str]:
    try:
        out = subprocess.run(
            ["udevadm", "info", "--query=property", f"--name={device}"],
            capture_output=True, text=True, timeout=3,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def _linux_drives() -> list[Drive]:
    devices = sorted(set(glob.glob("/dev/sr[0-9]*")))
    if not devices and os.path.exists("/dev/cdrom"):
        devices = [os.path.realpath("/dev/cdrom")]
    mounts = _linux_mounts()
    drives = []
    for dev in devices:
        mount = mounts.get(os.path.realpath(dev))
        status = _linux_disc_status(dev)
        disc_type = status
        if status in (DATA, UNKNOWN):
            disc_type = _classify_mount(mount) or status
            if disc_type in (DATA, UNKNOWN) and not mount:
                # Nicht gemountet: Medientyp über udev ermitteln. libdvdnav bzw. libbluray
                # lesen die Disc anschließend direkt vom Gerät.
                props = _linux_udev_props(dev)
                if props.get("ID_CDROM_MEDIA_BD") == "1":
                    disc_type = BLURAY
                elif props.get("ID_CDROM_MEDIA_DVD") == "1":
                    disc_type = DVD
        label = _linux_label(dev) if disc_type not in (EMPTY, AUDIO_CD) else ""
        drives.append(Drive(dev, f"Laufwerk {Path(dev).name}", mount, disc_type, label))
    return drives


# --------------------------------------------------------------------------- macOS

def _mac_drives() -> list[Drive]:
    drives: list[Drive] = []
    volumes = Path("/Volumes")
    disk_for: dict[str, str] = {}
    try:
        out = subprocess.run(["mount"], capture_output=True, text=True, timeout=3).stdout
        for line in out.splitlines():
            if " on " in line:
                dev, rest = line.split(" on ", 1)
                mnt = rest.split(" (", 1)[0]
                disk_for[mnt] = dev
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        entries = list(volumes.iterdir())
    except OSError:
        entries = []
    for vol in entries:
        kind = None
        try:
            names = {p.name.upper() for p in vol.iterdir()}
        except OSError:
            continue
        if "BDMV" in names:
            kind = BLURAY
        elif "VIDEO_TS" in names:
            kind = DVD
        elif ".TOC.PLIST" in names or any(n.endswith(".AIFF") for n in names):
            kind = AUDIO_CD
        if kind:
            dev = disk_for.get(str(vol), str(vol))
            drives.append(Drive(dev, vol.name, str(vol), kind, vol.name))
    if not drives:
        try:
            status = subprocess.run(["drutil", "status"], capture_output=True, text=True, timeout=3).stdout
            if "Type:" in status:
                dtype = EMPTY if "No Media" in status else UNKNOWN
                drives.append(Drive("drutil", "Optisches Laufwerk", None, dtype))
        except (OSError, subprocess.SubprocessError):
            pass
    return drives


# --------------------------------------------------------------------------- Windows

def _win_drives() -> list[Drive]:
    import ctypes

    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    DRIVE_CDROM = 5
    bitmask = kernel32.GetLogicalDrives()
    drives = []
    for i, letter in enumerate(string.ascii_uppercase):
        if not bitmask & (1 << i):
            continue
        root = f"{letter}:\\"
        if kernel32.GetDriveTypeW(root) != DRIVE_CDROM:
            continue
        label_buf = ctypes.create_unicode_buffer(261)
        fs_buf = ctypes.create_unicode_buffer(261)
        has_media = kernel32.GetVolumeInformationW(
            root, label_buf, 261, None, None, None, fs_buf, 261
        )
        if not has_media:
            drives.append(Drive(f"{letter}:", f"Laufwerk {letter}:", None, EMPTY))
            continue
        kind = _classify_mount(root) or UNKNOWN
        if fs_buf.value.upper() == "CDFS" and kind == DATA:
            kind = AUDIO_CD
        drives.append(Drive(f"{letter}:", f"Laufwerk {letter}:", root, kind, label_buf.value))
    return drives


# --------------------------------------------------------------------------- Öffentliche API

def _test_drive() -> list[Drive]:
    """Simuliertes Laufwerk für automatische Tests (Ordner mit AIFF-Titeln und .TOC.plist)."""
    folder = os.environ.get("MEDIAVERSE_TEST_DRIVE")
    if not folder or not Path(folder).is_dir():
        return []
    kind = _classify_mount(folder) or UNKNOWN
    if (Path(folder) / ".TOC.plist").exists():
        kind = AUDIO_CD
    return [Drive(folder, "Testlaufwerk", folder, kind, Path(folder).name)]


def list_drives() -> list[Drive]:
    test = _test_drive()
    if test:
        return test
    try:
        if sys.platform == "win32":
            return _win_drives()
        if sys.platform == "darwin":
            return _mac_drives()
        return _linux_drives()
    except Exception:  # Laufwerkserkennung darf die App nie zum Absturz bringen
        return []


def drive_from_folder(folder: str) -> Drive | None:
    """Ermöglicht die Wiedergabe von DVD/Blu-ray-Ordnern oder ISO-Abbildern."""
    p = Path(folder)
    if p.is_file() and p.suffix.lower() == ".iso":
        # libdvdnav / libbluray erkennen ISO-Dateien selbst; BD-ISO an Größe > 9 GB raten
        kind = BLURAY if p.stat().st_size > 9_000_000_000 else DVD
        return Drive(str(p), p.stem, str(p), kind, p.stem)
    if p.name.upper() in ("VIDEO_TS", "BDMV"):
        p = p.parent
    kind = _classify_mount(str(p))
    if kind in (DVD, BLURAY):
        return Drive(str(p), p.name, str(p), kind, p.name)
    return None


def eject(drive: Drive) -> bool:
    try:
        if sys.platform == "win32":
            import ctypes

            winmm = ctypes.windll.winmm  # type: ignore[attr-defined]
            letter = drive.device.rstrip(":\\")
            alias = "mvdrive"
            winmm.mciSendStringW(f"open {letter}: type cdaudio alias {alias}", None, 0, None)
            winmm.mciSendStringW(f"set {alias} door open", None, 0, None)
            winmm.mciSendStringW(f"close {alias}", None, 0, None)
            return True
        if sys.platform == "darwin":
            if drive.mount:
                subprocess.run(["diskutil", "eject", drive.mount], timeout=20)
            else:
                subprocess.run(["drutil", "eject"], timeout=20)
            return True
        subprocess.run(["eject", drive.device], timeout=20)
        return True
    except (OSError, subprocess.SubprocessError):
        return False
