"""Asynchronous background task queue with progress tracking and cancellation."""

from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class TaskRecord:
    id: str
    kind: str
    title: str
    status: str = "queued"
    progress: int = 0
    message: str = "Queued"
    result: Any = None
    error: str | None = None
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    cancelled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "status": self.status,
            "progress": self.progress,
            "message": self.message,
            "result": self.result,
            "error": self.error,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "cancelled": self.cancelled,
        }


class BackgroundTaskQueue:
    """Thread-pool task queue for PDF indexing, image/video generation, web search, and Python jobs."""

    def __init__(self, max_workers: int = 3) -> None:
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="ace_task")
        self._tasks: dict[str, TaskRecord] = {}
        self._futures: dict[str, Future] = {}
        self._lock = threading.Lock()

    def submit(
        self,
        kind: str,
        title: str,
        fn: Callable[[Callable[[int, str], None], Callable[[], bool]], Any],
    ) -> TaskRecord:
        task_id = uuid.uuid4().hex[:10]
        rec = TaskRecord(id=task_id, kind=kind, title=title)

        def update_progress(pct: int, msg: str = "") -> None:
            with self._lock:
                rec.progress = max(0, min(100, int(pct)))
                if msg:
                    rec.message = msg

        def is_cancelled() -> bool:
            with self._lock:
                return rec.cancelled

        def runner() -> Any:
            with self._lock:
                if rec.cancelled:
                    rec.status = "cancelled"
                    rec.finished_at = time.time()
                    return None
                rec.status = "running"
                rec.started_at = time.time()
                rec.progress = 5
                rec.message = "Running..."
            try:
                out = fn(update_progress, is_cancelled)
                with self._lock:
                    if rec.cancelled:
                        rec.status = "cancelled"
                        rec.message = "Cancelled"
                    else:
                        rec.status = "completed"
                        rec.progress = 100
                        rec.message = "Completed"
                        rec.result = out
                    rec.finished_at = time.time()
                return out
            except Exception as exc:
                with self._lock:
                    rec.status = "failed"
                    rec.error = str(exc)
                    rec.message = f"Failed: {exc}"
                    rec.finished_at = time.time()
                return None

        with self._lock:
            self._tasks[task_id] = rec
            fut = self._executor.submit(runner)
            self._futures[task_id] = fut
        return rec

    def cancel(self, task_id: str) -> bool:
        with self._lock:
            rec = self._tasks.get(task_id)
            if not rec:
                return False
            if rec.status in ("completed", "failed", "cancelled"):
                return False
            rec.cancelled = True
            fut = self._futures.get(task_id)
            if fut and fut.cancel():
                rec.status = "cancelled"
                rec.message = "Cancelled before start"
                rec.finished_at = time.time()
            else:
                rec.message = "Cancellation requested"
            return True

    def get(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self._tasks.get(task_id)
            return rec.to_dict() if rec else None

    def list_tasks(self, limit: int = 25) -> list[dict[str, Any]]:
        with self._lock:
            ordered = sorted(self._tasks.values(), key=lambda r: r.created_at, reverse=True)
            return [r.to_dict() for r in ordered[:limit]]

    def active_count(self) -> int:
        with self._lock:
            return sum(1 for r in self._tasks.values() if r.status in ("queued", "running"))
