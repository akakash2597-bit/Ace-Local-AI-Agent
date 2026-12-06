"""Action Recorder persisting every Computer Use action with timestamp, app, input, result, and screenshot."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
from typing import Any, Callable


class ActionRecorder:
    """Records computer/browser actions in SQLite and supports deterministic workflow replay."""

    def __init__(self, db_path: str, screenshots_dir: str) -> None:
        self.db_path = db_path
        self.screenshots_dir = screenshots_dir
        os.makedirs(self.screenshots_dir, exist_ok=True)
        self._lock = threading.Lock()
        self._init_table()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_table(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS computer_actions (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        workflow_id TEXT,
                        action_type TEXT NOT NULL,
                        application TEXT,
                        mouse_x INTEGER,
                        mouse_y INTEGER,
                        keyboard_input TEXT,
                        result_status TEXT NOT NULL,
                        result_message TEXT,
                        screenshot_path TEXT,
                        metadata_json TEXT,
                        created_at REAL NOT NULL
                    )
                    """
                )
                conn.commit()
            finally:
                conn.close()

    @staticmethod
    def _redact_input(text: str | None) -> str | None:
        if not text:
            return text
        if re.search(r"(password|secret|token|otp|api[_-]?key)", text, re.IGNORECASE):
            return "[REDACTED]"
        return text[:400]

    def record(
        self,
        *,
        action_type: str,
        application: str = "",
        mouse_x: int | None = None,
        mouse_y: int | None = None,
        keyboard_input: str | None = None,
        result_status: str = "SUCCESS",
        result_message: str = "",
        screenshot_path: str | None = None,
        workflow_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> int:
        ts = time.time()
        safe_kbd = self._redact_input(keyboard_input)
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO computer_actions (
                        workflow_id, action_type, application, mouse_x, mouse_y,
                        keyboard_input, result_status, result_message, screenshot_path,
                        metadata_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        workflow_id,
                        action_type,
                        (application or "")[:160],
                        mouse_x,
                        mouse_y,
                        safe_kbd,
                        result_status,
                        (result_message or "")[:500],
                        screenshot_path,
                        json.dumps(metadata or {}, default=str),
                        ts,
                    ),
                )
                conn.commit()
                return int(cur.lastrowid)
            finally:
                conn.close()

    def get_history(self, limit: int = 100, workflow_id: str | None = None) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 500))
        with self._lock:
            conn = self._connect()
            try:
                if workflow_id:
                    rows = conn.execute(
                        "SELECT * FROM computer_actions WHERE workflow_id = ? ORDER BY id ASC LIMIT ?",
                        (workflow_id, safe_limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM computer_actions ORDER BY id DESC LIMIT ?",
                        (safe_limit,),
                    ).fetchall()
            finally:
                conn.close()

        items: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            try:
                d["metadata"] = json.loads(d.pop("metadata_json") or "{}")
            except Exception:
                d["metadata"] = {}
            items.append(d)
        return items

    def replay(
        self,
        *,
        workflow_id: str | None = None,
        action_ids: list[int] | None = None,
        executor_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Replay recorded actions either cleanly in dry_run inspection mode or via executor_fn."""
        actions = self.get_history(limit=200, workflow_id=workflow_id)
        if action_ids:
            wanted = set(action_ids)
            actions = [a for a in reversed(actions) if a["id"] in wanted]
        elif not workflow_id:
            actions = list(reversed(actions[:25]))

        replayed: list[dict[str, Any]] = []
        for act in actions:
            if dry_run or executor_fn is None:
                replayed.append(
                    {
                        "id": act["id"],
                        "action_type": act["action_type"],
                        "application": act["application"],
                        "mouse": [act["mouse_x"], act["mouse_y"]],
                        "status": "DRY_RUN_READY",
                    }
                )
            else:
                res = executor_fn(act)
                replayed.append({"id": act["id"], "action_type": act["action_type"], "result": res})

        return {"count": len(replayed), "dry_run": dry_run, "steps": replayed}
