"""Einstiegspunkt für das mit PyInstaller gebaute Backend."""

import sys

from mediaverse.server.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
