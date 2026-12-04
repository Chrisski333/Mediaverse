"""``python -m mediaverse`` starts the backend (the user interface is the Electron app).

This is only a convenience alias for ``python -m mediaverse.server``.
"""

import sys

from mediaverse.server.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
