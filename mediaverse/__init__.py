"""Mediaverse – a cross-platform media player.

This package contains the Python backend of the app. The user interface is an
Electron application (see ``electron/`` and ``renderer/``) that starts this backend
as a child process and talks to it over a local HTTP API.
"""

# Single source of truth for the backend version. Keep it in sync with
# ``package.json`` (Electron app) and ``pyproject.toml`` (Python package).
__version__ = "0.6.0"

# Human-readable product name (window titles, log messages, HTTP user agent).
APP_NAME = "Mediaverse"

# Identifier used for the per-user data directory (see ``mediaverse.paths``).
APP_ID = "Mediaverse"
