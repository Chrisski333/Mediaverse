"""Entry point for the backend built with PyInstaller.

PyInstaller needs a script file as entry point; it simply runs the same ``main``
as ``python -m mediaverse.server``.
"""

import sys

from mediaverse.server.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
