"""Startet das Backend: ``python -m mediaverse.server``.

Gibt nach dem Start eine Zeile ``MEDIAVERSE_READY {"port": …, "token": …}`` aus,
die Electron ausliest. Mit ``--watch-stdin`` beendet sich der Dienst, sobald die
Standardeingabe geschlossen wird (also wenn die Electron-App beendet wird).
"""

from __future__ import annotations

import argparse
import json
import locale
import os
import secrets
import signal
import sys
import threading

from mediaverse import APP_NAME, __version__
from mediaverse.core.library import Library
from mediaverse.paths import cover_cache_dir, data_dir
from mediaverse.server.api import Api
from mediaverse.server.httpserver import Server
from mediaverse.settings import Settings


def log_path():
    return data_dir() / "mediaverse.log"


def setup_logging() -> None:
    """Fehlerprotokoll (z. B. für Probleme mit Streams); max. 2 × 1 MB."""
    import logging
    from logging.handlers import RotatingFileHandler

    handler = RotatingFileHandler(log_path(), maxBytes=1_000_000, backupCount=1, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger("mediaverse")
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    root.info("%s %s gestartet (%s, Python %s)", APP_NAME, __version__, sys.platform, sys.version.split()[0])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mediaverse-backend", description=f"{APP_NAME} – Backend")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--watch-stdin", action="store_true", help="Beenden, wenn stdin geschlossen wird")
    ap.add_argument("--no-scan", action="store_true", help="Mediathek beim Start nicht aktualisieren")
    ap.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    args = ap.parse_args(argv)

    # libmpv benötigt das numerische C-Gebietsschema
    locale.setlocale(locale.LC_NUMERIC, "C")
    setup_logging()
    token = os.environ.get("MEDIAVERSE_TOKEN") or secrets.token_urlsafe(24)
    settings = Settings()
    library = Library(data_dir() / "library.db", cover_cache_dir())
    api = Api(settings, library)
    server = Server(api, token, args.port)
    api.base_url, api.token = f"http://127.0.0.1:{server.port}", token

    def shutdown(*_args) -> None:  # noqa: ANN002
        threading.Thread(target=server.shutdown, daemon=True).start()

    if args.watch_stdin:
        def watch() -> None:
            try:
                while sys.stdin.read(1):
                    pass
            except (OSError, ValueError):
                pass
            shutdown()

        threading.Thread(target=watch, daemon=True).start()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, shutdown)
        except (ValueError, OSError):
            pass

    print("MEDIAVERSE_READY " + json.dumps({"port": server.port, "token": token}), flush=True)
    if not args.no_scan and settings.get("library_folders"):
        api.scan()
    try:
        server.serve_forever(poll_interval=0.3)
    finally:
        api.shutdown()
        server.server_close()
        library.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
