"""Loads libmpv (via python-mpv) on all platforms.

libmpv is used for playback (files, DVD, Blu-ray, CD, streams), for the live
transcoding of videos and for ripping CDs (encoding mode).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# User agent for network streams: many station CDNs reject unknown programs, so the
# app identifies itself like a current Chromium browser (the version of Electron's
# Chromium; update it together with Electron).
STREAM_USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                     "Chrome/156.0.0.0 Safari/537.36")

# Result of the (single) import attempt: the module or the error message
_mpv_module = None
_import_error: str | None = None


def _candidate_dirs() -> list[Path]:
    """Directories that may contain the libmpv library (bundle, project folder, Homebrew …)."""
    dirs: list[Path] = []
    if getattr(sys, "frozen", False):  # PyInstaller bundle: library lies next to the executable
        dirs.append(Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)))
        dirs.append(Path(sys.executable).parent)
    here = Path(__file__).resolve().parents[2]   # project root (development checkout)
    dirs += [here, here / "lib", Path.cwd()]
    if sys.platform == "darwin":
        dirs += [Path("/opt/homebrew/lib"), Path("/usr/local/lib"), Path("/opt/local/lib")]
    elif sys.platform == "win32":
        dirs += [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "mpv"]
    return [d for d in dirs if d.is_dir()]


def _prepare_search_path() -> None:
    """Makes the candidate directories visible to the dynamic loader used by python-mpv."""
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
    """Returns the python-mpv module or ``None`` if libmpv is missing (result is cached)."""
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
    """Why libmpv could not be loaded (``None`` if it is available)."""
    load_mpv()
    return _import_error


# Installation hints shown in the user interface when libmpv is missing
INSTALL_HINT = {
    "win32": "Lade libmpv-2.dll (z. B. von https://sourceforge.net/projects/mpv-player-windows/files/libmpv/) "
             "herunter und lege sie neben die Programmdatei.",
    "darwin": "Installiere mpv mit Homebrew:  brew install mpv",
    "linux": "Installiere libmpv, z. B.  sudo apt install libmpv2  bzw.  sudo dnf install mpv-libs",
}


def install_hint() -> str:
    """Installation hint for the current platform (German, shown to the user)."""
    key = "linux" if sys.platform.startswith("linux") else sys.platform
    return INSTALL_HINT.get(key, INSTALL_HINT["linux"])
