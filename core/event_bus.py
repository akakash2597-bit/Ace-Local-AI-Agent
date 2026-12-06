"""Thread-safe EventBus for real-time execution timeline events without polling."""

from __future__ import annotations

import queue
import threading
import time
from typing import Any, Iterator


CANONICAL_EVENTS = frozenset(
    {
        "REQUEST_RECEIVED",
        "INTENT_CLASSIFIED",
        "PLAN_CREATED",
        "AGENT_SELECTED",
        "TOOL_STARTED",
        "TOOL_RETRYING",
        "TOOL_FINISHED",
        "TOOL_FAILED",
        "PROGRESS_UPDATE",
        "MODEL_STARTED",
        "MODEL_STREAMING",
        "MODEL_FINISHED",
        "VERIFICATION_STARTED",
        "VERIFICATION_FINISHED",
        "RESPONSE_COMPLETE",
    }
)


class EventBus:
    """Per-request and global thread-safe pub/sub bus backed by Queue objects."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: dict[str, list[queue.Queue[dict[str, Any] | None]]] = {}
        self._history: dict[str, list[dict[str, Any]]] = {}

    def subscribe(self, request_id: str, replay: bool = True) -> queue.Queue[dict[str, Any] | None]:
        q: queue.Queue[dict[str, Any] | None] = queue.Queue()
        with self._lock:
            if replay:
                for past in self._history.get(request_id, []):
                    q.put(past)
            self._subscribers.setdefault(request_id, []).append(q)
        return q

    def unsubscribe(self, request_id: str, q: queue.Queue[dict[str, Any] | None]) -> None:
        with self._lock:
            lst = self._subscribers.get(request_id, [])
            if q in lst:
                lst.remove(q)
            if not lst and request_id in self._subscribers:
                del self._subscribers[request_id]

    def publish(self, request_id: str, event_type: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "request_id": request_id,
            "event": event_type,
            "ts": time.time(),
            "data": dict(data or {}),
        }
        with self._lock:
            hist = self._history.setdefault(request_id, [])
            hist.append(payload)
            if len(self._history) > 150:
                oldest = next(iter(self._history))
                if oldest != request_id:
                    self._history.pop(oldest, None)
            targets = list(self._subscribers.get(request_id, []))

        for q in targets:
            q.put(payload)
            if event_type == "RESPONSE_COMPLETE":
                q.put(None)
        return payload

    def stream(self, request_id: str, timeout: float = 30.0) -> Iterator[dict[str, Any]]:
        q = self.subscribe(request_id, replay=True)
        try:
            while True:
                try:
                    item = q.get(timeout=timeout)
                except queue.Empty:
                    break
                if item is None:
                    break
                yield item
                if item.get("event") == "RESPONSE_COMPLETE":
                    break
        finally:
            self.unsubscribe(request_id, q)

    def get_events(self, request_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._history.get(request_id, []))
