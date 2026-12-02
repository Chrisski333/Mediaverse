"""Hintergrundaufgaben ohne Blockieren der Oberfläche."""

from __future__ import annotations

import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

_alive: set["_Task"] = set()


class _Signals(QObject):
    done = Signal(object)
    failed = Signal(str)
    progress = Signal(object)


class _Task(QRunnable):
    def __init__(self, fn: Callable[..., Any], with_progress: bool) -> None:
        super().__init__()
        self.fn = fn
        self.with_progress = with_progress
        self.signals = _Signals()
        self.setAutoDelete(False)

    def run(self) -> None:
        try:
            result = self.fn(self.signals.progress.emit) if self.with_progress else self.fn()
            self.signals.done.emit(result)
        except Exception as exc:  # Fehler an die GUI melden
            traceback.print_exc()
            self.signals.failed.emit(str(exc) or exc.__class__.__name__)
        finally:
            _alive.discard(self)


def run_async(
    fn: Callable[..., Any],
    on_done: Callable[[Any], None] | None = None,
    on_error: Callable[[str], None] | None = None,
    on_progress: Callable[[Any], None] | None = None,
) -> _Task:
    """Führt ``fn`` im Thread-Pool aus. Mit ``on_progress`` erhält fn einen Callback als Argument."""
    task = _Task(fn, on_progress is not None)
    if on_done:
        task.signals.done.connect(on_done)
    if on_error:
        task.signals.failed.connect(on_error)
    if on_progress:
        task.signals.progress.connect(on_progress)
    _alive.add(task)
    QThreadPool.globalInstance().start(task)
    return task
