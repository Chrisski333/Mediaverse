"""Programmstart."""

from __future__ import annotations

import argparse
import locale
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from mediaverse import APP_ID, APP_NAME, __version__
from mediaverse.core.library import Library
from mediaverse.paths import cover_cache_dir, data_dir
from mediaverse.settings import Settings


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    parser = argparse.ArgumentParser(prog="mediaverse", description=APP_NAME)
    parser.add_argument("paths", nargs="*", help="Dateien, Ordner, Wiedergabelisten oder URLs zum Abspielen")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    args, qt_args = parser.parse_known_args(argv[1:])

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication([argv[0], *qt_args])
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_ID)
    app.setApplicationVersion(__version__)
    app.setDesktopFileName("mediaverse")
    # libmpv erwartet das numerische C-Gebietsschema (sonst Absturz bei Dezimalwerten)
    locale.setlocale(locale.LC_NUMERIC, "C")

    from mediaverse.ui import icons, theme
    from mediaverse.ui.main_window import MainWindow

    settings = Settings()
    theme.apply(app, settings.get("theme"))
    app.setWindowIcon(QIcon(icons.placeholder_cover(256, "play", theme.current().dark)))
    library = Library(data_dir() / "library.db", cover_cache_dir())
    window = MainWindow(settings, library)
    window.show()
    if args.paths:
        window.open_paths(args.paths)
    code = app.exec()
    library.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
