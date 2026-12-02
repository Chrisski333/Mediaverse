"""Hilfen für externe Prozesse."""

import subprocess
import sys

# Unter Windows kein Konsolenfenster für Hilfsprogramme (ffmpeg, ffprobe) öffnen
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
