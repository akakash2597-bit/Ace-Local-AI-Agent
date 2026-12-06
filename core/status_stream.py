"""Server-Sent Events (SSE) formatting and status stream helpers for real-time timelines."""

from __future__ import annotations

import json
from typing import Any, Iterator

from flask import Response, stream_with_context

from core.event_bus import EventBus


def format_sse(payload: dict[str, Any]) -> str:
    """Format an arbitrary dict payload into an SSE data frame."""
    return f"data: {json.dumps(payload, default=str)}\n\n"


def stream_request_status(event_bus: EventBus, request_id: str) -> Response:
    """Return a Flask SSE Response pushing real EventBus events as they happen."""

    def generate() -> Iterator[str]:
        for evt in event_bus.stream(request_id):
            yield format_sse(
                {
                    "type": "timeline",
                    "request_id": evt["request_id"],
                    "event": evt["event"],
                    "ts": evt["ts"],
                    "data": evt["data"],
                }
            )

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
