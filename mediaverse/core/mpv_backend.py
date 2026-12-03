"""Lädt libmpv (über python-mpv) plattformübergreifend.

libmpv wird für Wiedergabe (Dateien, DVD, Blu-ray, CD, Streams) und für das
Rippen von CDs (Encoding-Modus) verwendet.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Kennung für Netzwerk-Streams: viele Sender-CDNs weisen unbekannte Programme ab,
# daher dieselbe Kennung wie ein aktueller Chromium-Browser.
STREAM_USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                     "Chrome/130.0.0.0 Safari/537.36")

_mpv_module = None
_import_error: str | None = None


def _candidate_dirs() -> list[Path]:
    dirs: list[Path] = []
    if getattr(sys, "frozen", False):  # PyInstaller-Bundle
        dirs.append(Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)))
        dirs.append(Path(sys.executable).parent)
    here = Path(__file__).resolve().parents[2]
    dirs += [here, here / "lib", Path.cwd()]
    if sys.platform == "darwin":
        dirs += [Path("/opt/homebrew/lib"), Path("/usr/local/lib"), Path("/opt/local/lib")]
    elif sys.platform == "win32":
        dirs += [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "mpv"]
    return [d for d in dirs if d.is_dir()]


def _prepare_search_path() -> None:
    dirs = [str(d) for d in _candidate_dirs()]
    if sys.platform == "win32":
        os.environ["PATH"] = os.pathsep.join(dirs + [os.environ.get("PATH", "")])
        for d in dirs:
            try:
                os.add_dll_directory(d)  # type: ignore[attr-defined]
            except (OSError, AttributeError):
                pass
    elif sys.platform == "darwin":
        existing = os.environ.get("DYLD_FALLBACK_LIBRARY_PATH", "")
        os.environ["DYLD_FALLBACK_LIBRARY_PATH"] = os.pathsep.join(dirs + ([existing] if existing else []))


def load_mpv():
    """Gibt das python-mpv-Modul zurück oder None, wenn libmpv fehlt."""
    global _mpv_module, _import_error
    if _mpv_module is not None or _import_error is not None:
        return _mpv_module
    _prepare_search_path()
    try:
        import mpv  # noqa: WPS433

        _mpv_module = mpv
    except (OSError, ImportError, AttributeError) as exc:
        _import_error = str(exc)
    return _mpv_module


def import_error() -> str | None:
    load_mpv()
    return _import_error


INSTALL_HINT = {
    "win32": "Lade libmpv-2.dll (z. B. von https://sourceforge.net/projects/mpv-player-windows/files/libmpv/) "
             "herunter und lege sie neben die Programmdatei.",
    "darwin": "Installiere mpv mit Homebrew:  brew install mpv",
    "linux": "Installiere libmpv, z. B.  sudo apt install libmpv2  bzw.  sudo dnf install mpv-libs",
}


def install_hint() -> str:
    key = "linux" if sys.platform.startswith("linux") else sys.platform
    return INSTALL_HINT.get(key, INSTALL_HINT["linux"])
