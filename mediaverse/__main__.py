"""``python -m mediaverse`` startet das Backend (die Oberfläche ist die Electron-App)."""

import sys

from mediaverse.server.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
