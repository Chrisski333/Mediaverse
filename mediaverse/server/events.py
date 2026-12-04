"""Distribution of events to the user interface (server-sent events).

Every connected SSE client gets its own queue; ``publish`` serialises an event
once and puts it into all queues. Events are JSON objects {"event": …, "data": …}.
"""

from __future__ import annotations

import json
import queue
import threading
from typing import Any


class EventBus:
    """Thread-safe publish/subscribe for backend events."""

    def __init__(self) -> None:
        self._subscribers: list[queue.Queue] = []
        self._lock = threading.Lock()

    def subscribe(self) -> queue.Queue:
        """Registers a client; returns its event queue."""
        q: queue.Queue = queue.Queue(maxsize=2000)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        """Removes a client (connection closed)."""
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def publish(self, event: str, data: Any = None) -> None:
        """Sends an event to all clients (``default=str`` serialises paths etc.)."""
        payload = json.dumps({"event": event, "data": data}, ensure_ascii=False, default=str)
        with self._lock:
            subscribers = list(self._subscribers)
        for q in subscribers:
            try:
                q.put_nowait(payload)
            except queue.Full:  # slow client – drop the oldest event
                try:
                    q.get_nowait()
                    q.put_nowait(payload)
                except (queue.Empty, queue.Full):   # another thread got in between
                    pass
