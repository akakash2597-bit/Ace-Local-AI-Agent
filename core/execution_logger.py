"""Persistent SQLite ExecutionLogger storing the last 100+ executions and computing tool analytics."""

from __future__ import annotations

import json
import sqlite3
import threading
from typing import Any


class ExecutionLogger:
    """Stores full request timelines + dev metrics in SQLite and computes live analytics."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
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
                    CREATE TABLE IF NOT EXISTS execution_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        request_id TEXT NOT NULL UNIQUE,
                        session_id INTEGER,
                        query_preview TEXT NOT NULL,
                        intent TEXT NOT NULL,
                        selected_agent TEXT NOT NULL,
                        tools_used_json TEXT NOT NULL,
                        model_used TEXT NOT NULL,
                        retries INTEGER NOT NULL DEFAULT 0,
                        total_duration_ms REAL NOT NULL DEFAULT 0.0,
                        tool_latencies_json TEXT NOT NULL,
                        confidence_score REAL NOT NULL DEFAULT 0.0,
                        success INTEGER NOT NULL DEFAULT 1,
                        error_reason TEXT,
                        details_json TEXT NOT NULL,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                conn.commit()
            finally:
                conn.close()

    def record(
        self,
        *,
        request_id: str,
        session_id: int | None,
        query: str,
        details: dict[str, Any],
        success: bool,
        error_reason: str | None = None,
    ) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO execution_history (
                        request_id, session_id, query_preview, intent, selected_agent,
                        tools_used_json, model_used, retries, total_duration_ms,
                        tool_latencies_json, confidence_score, success, error_reason, details_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(request_id) DO UPDATE SET
                        tools_used_json = excluded.tools_used_json,
                        retries = excluded.retries,
                        total_duration_ms = excluded.total_duration_ms,
                        tool_latencies_json = excluded.tool_latencies_json,
                        confidence_score = excluded.confidence_score,
                        success = excluded.success,
                        error_reason = excluded.error_reason,
                        details_json = excluded.details_json
                    """,
                    (
                        request_id,
                        session_id,
                        (query or "")[:200],
                        str(details.get("intent") or "general_chat"),
                        str(details.get("selected_agent") or "Agent"),
                        json.dumps(details.get("tools_used") or []),
                        str(details.get("model_used") or "ace:latest"),
                        int(details.get("retries") or 0),
                        round(float(details.get("total_duration_ms") or 0.0), 2),
                        json.dumps(details.get("tool_latencies") or {}),
                        round(float(details.get("confidence_score") or 0.0), 3),
                        1 if success else 0,
                        error_reason,
                        json.dumps(details, default=str),
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def get_history(self, limit: int = 100) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 100))
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT request_id, session_id, query_preview, intent, selected_agent, "
                    "tools_used_json, model_used, retries, total_duration_ms, tool_latencies_json, "
                    "confidence_score, success, error_reason, created_at "
                    "FROM execution_history ORDER BY id DESC LIMIT ?",
                    (safe_limit,),
                ).fetchall()
            finally:
                conn.close()

        items: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            item["success"] = bool(item["success"])
            item["tools_used"] = json.loads(item.pop("tools_used_json") or "[]")
            item["tool_latencies"] = json.loads(item.pop("tool_latencies_json") or "{}")
            items.append(item)
        return items

    def get_by_request_id(self, request_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM execution_history WHERE request_id = ?",
                    (request_id,),
                ).fetchone()
                if not row:
                    return None
                item = dict(row)
                item["success"] = bool(item["success"])
                item["tools_used"] = json.loads(item.pop("tools_used_json") or "[]")
                item["tool_latencies"] = json.loads(item.pop("tool_latencies_json") or "{}")
                item["details"] = json.loads(item.pop("details_json") or "{}")
                return item
            finally:
                conn.close()

    def get_analytics(self, limit: int = 100) -> dict[str, Any]:
        records = self.get_history(limit=limit)
        total = len(records)
        if total == 0:
            return {
                "total_requests": 0,
                "average_latency_ms": 0.0,
                "success_rate_percent": 100.0,
                "most_used_tools": [],
                "slowest_tool": None,
                "failed_requests": [],
            }

        avg_lat = round(sum(float(r["total_duration_ms"]) for r in records) / total, 2)
        success_cnt = sum(1 for r in records if r["success"])
        success_rate = round((success_cnt / total) * 100.0, 2)

        tool_counts: dict[str, int] = {}
        tool_lat_samples: dict[str, list[float]] = {}
        for r in records:
            for t in r["tools_used"]:
                tool_counts[t] = tool_counts.get(t, 0) + 1
            for t, ms in r["tool_latencies"].items():
                tool_lat_samples.setdefault(t, []).append(float(ms))

        most_used = [
            {"tool": t, "count": cnt}
            for t, cnt in sorted(tool_counts.items(), key=lambda x: (-x[1], x[0]))[:10]
        ]

        slowest_tool = None
        if tool_lat_samples:
            worst = max(
                (
                    {
                        "tool": t,
                        "avg_ms": round(sum(vals) / len(vals), 2),
                        "max_ms": round(max(vals), 2),
                    }
                    for t, vals in tool_lat_samples.items()
                ),
                key=lambda x: x["max_ms"],
            )
            slowest_tool = worst

        failed_requests = [
            {
                "request_id": r["request_id"],
                "query_preview": r["query_preview"],
                "intent": r["intent"],
                "error_reason": r["error_reason"] or "Tool/execution failed",
                "created_at": r["created_at"],
            }
            for r in records
            if not r["success"]
        ][:20]

        return {
            "total_requests": total,
            "average_latency_ms": avg_lat,
            "success_rate_percent": success_rate,
            "most_used_tools": most_used,
            "slowest_tool": slowest_tool,
            "failed_requests": failed_requests,
        }
