"""Helpers for external processes (ffmpeg, ffprobe, welle-cli, cdparanoia …)."""

from __future__ import annotations

import collections
import subprocess
import sys
import threading

# On Windows, do not open a console window for helper programs (ffmpeg, ffprobe …)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


class StderrTail:
    """Continuously reads the ``stderr`` pipe of a process and keeps the last lines.

    A pipe that nobody reads fills up after about 64 KB; the child process then
    blocks on its next write. Long-running and talkative programs (welle-cli, an
    ffmpeg recording that reconnects now and then …) would simply freeze. This
    helper drains the pipe in a background thread and keeps only the most recent
    lines, which are useful for error messages.
    """

    def __init__(self, proc: subprocess.Popen, max_lines: int = 50) -> None:
        self._lines: collections.deque[str] = collections.deque(maxlen=max_lines)
        self._thread: threading.Thread | None = None
        stream = proc.stderr
        if stream is not None:
            self._thread = threading.Thread(target=self._drain, args=(stream,), daemon=True)
            self._thread.start()

    def _drain(self, stream) -> None:  # noqa: ANN001
        try:
            for raw in iter(stream.readline, b""):
                text = raw.decode("utf-8", "replace").strip() if isinstance(raw, bytes) else str(raw).strip()
                if text:
                    self._lines.append(text)
        except (OSError, ValueError):
            pass   # pipe closed

    def lines(self, wait: float = 1.0) -> list[str]:
        """The collected lines; waits up to ``wait`` seconds for the reader to finish."""
        if self._thread is not None:
            self._thread.join(wait)
        return list(self._lines)

    def last(self, wait: float = 1.0) -> str:
        """The last non-empty line (typically the actual error message) or ``""``."""
        lines = self.lines(wait)
        return lines[-1] if lines else ""
