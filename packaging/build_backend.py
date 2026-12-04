"""Builds the Python backend as a standalone program (PyInstaller) for the Electron app.

    python packaging/build_backend.py [--libmpv PATH]

Result: dist-backend/mediaverse-backend/ – electron-builder packs this folder into the
app as ``resources/backend``. libmpv is searched automatically (or given with
--libmpv) and bundled:
  * Windows: libmpv-2.dll (e.g. from the "mpv-dev" archives by shinchiro)
  * macOS:   libmpv.2.dylib from Homebrew (brew install mpv)
  * Linux:   libmpv.so.2 is usually provided by the system (package libmpv2)
"""

from __future__ import annotations

import argparse
import ctypes.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]   # project root


def find_libmpv() -> Path | None:
    """Looks for the libmpv library to bundle (project folder, Homebrew, system)."""
    names = {"win32": ["libmpv-2.dll", "mpv-2.dll"], "darwin": ["libmpv.2.dylib", "libmpv.dylib"]}
    for name in names.get(sys.platform, []):
        for d in (ROOT, ROOT / "lib", Path("/opt/homebrew/lib"), Path("/usr/local/lib")):
            if (d / name).exists():
                return d / name
    found = ctypes.util.find_library("mpv")
    return Path(found) if found and Path(found).exists() else None


def main() -> int:
    """Runs PyInstaller; returns its exit code."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--libmpv", type=Path, help="libmpv-Bibliothek, die mitgeliefert werden soll")
    args = ap.parse_args()
    sep = ";" if sys.platform == "win32" else ":"   # separator of --add-binary SOURCE<sep>DEST
    # --console: the backend talks to Electron via stdin/stdout.
    # The --collect-* options include modules that are imported dynamically (mutagen
    # formats, yt-dlp extractors), certifi's CA bundle and yt-dlp's JavaScript
    # challenge solver (yt_dlp_ejs, needed for YouTube).
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--console",
           "--name", "mediaverse-backend", "--distpath", str(ROOT / "dist-backend"),
           "--workpath", str(ROOT / "build" / "pyinstaller"), "--specpath", str(ROOT / "build"),
           "--collect-submodules", "mediaverse", "--collect-submodules", "mutagen",
           "--collect-data", "certifi", "--collect-submodules", "yt_dlp", "--collect-all", "yt_dlp_ejs",
           "--paths", str(ROOT), "--hidden-import", "mpv", "--exclude-module", "tkinter"]
    lib = args.libmpv or find_libmpv()
    # On Linux libmpv comes from the distribution (dependency of the .deb/.rpm packages)
    if lib and sys.platform in ("win32", "darwin"):
        cmd += ["--add-binary", f"{lib}{sep}."]
        print(f"libmpv wird eingebunden: {lib}")
    elif sys.platform in ("win32", "darwin"):
        print("WARNUNG: libmpv nicht gefunden – die App benötigt sie zur Laufzeit.", file=sys.stderr)
    cmd.append(str(ROOT / "packaging" / "backend_entry.py"))
    print(" ".join(cmd))
    return subprocess.call(cmd, cwd=ROOT)


if __name__ == "__main__":
    sys.exit(main())
