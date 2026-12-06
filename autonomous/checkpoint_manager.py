"""Checkpoint Manager persisting autonomous goals, step states, and file undo snapshots in SQLite."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from typing import Any


class CheckpointManager:
    """Enables resumable autonomous tasks, step undo rollback, and completed-task inspection."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS autonomous_goals (
                        goal_id TEXT PRIMARY KEY,
                        goal_text TEXT NOT NULL,
                        project_type TEXT NOT NULL,
                        target_dir TEXT NOT NULL,
                        dag_json TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'running',
                        completed_nodes_json TEXT NOT NULL DEFAULT '[]',
                        current_node TEXT,
                        pending_nodes_json TEXT NOT NULL DEFAULT '[]',
                        retries INTEGER NOT NULL DEFAULT 0,
                        elapsed_ms REAL NOT NULL DEFAULT 0.0,
                        completion_percent REAL NOT NULL DEFAULT 0.0,
                        last_error TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS autonomous_checkpoints (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        goal_id TEXT NOT NULL,
                        node_id TEXT NOT NULL,
                        status TEXT NOT NULL,
                        output_summary TEXT,
                        snapshot_json TEXT NOT NULL,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                conn.commit()
            finally:
                conn.close()

    @staticmethod
    def capture_file_snapshot(file_paths: list[str]) -> dict[str, str | None]:
        """Record previous contents (None if newly created) so any step can be cleanly undone."""
        snap: dict[str, str | None] = {}
        for fp in file_paths:
            if os.path.isfile(fp):
                try:
                    with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                        snap[fp] = f.read()
                except Exception:
                    snap[fp] = None
            else:
                snap[fp] = None
        return snap

    def create_goal(
        self,
        *,
        goal_text: str,
        project_type: str,
        target_dir: str,
        dag_dict: dict[str, Any],
        goal_id: str | None = None,
    ) -> str:
        gid = goal_id or f"goal_{uuid.uuid4().hex[:10]}"
        all_ids = [n["id"] for n in dag_dict.get("nodes", [])]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO autonomous_goals (
                        goal_id, goal_text, project_type, target_dir, dag_json,
                        status, completed_nodes_json, current_node, pending_nodes_json,
                        retries, elapsed_ms, completion_percent
                    ) VALUES (?, ?, ?, ?, ?, 'running', '[]', ?, ?, 0, 0.0, 0.0)
                    """,
                    (
                        gid,
                        goal_text,
                        project_type,
                        target_dir,
                        json.dumps(dag_dict),
                        all_ids[0] if all_ids else None,
                        json.dumps(all_ids),
                    ),
                )
                conn.commit()
                return gid
            finally:
                conn.close()

    def save_checkpoint(
        self,
        *,
        goal_id: str,
        node_id: str,
        node_status: str,
        goal_status: str,
        completed_nodes: list[str],
        current_node: str | None,
        pending_nodes: list[str],
        retries: int,
        elapsed_ms: float,
        completion_percent: float,
        output_summary: str = "",
        file_snapshot: dict[str, str | None] | None = None,
        last_error: str | None = None,
    ) -> int:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "INSERT INTO autonomous_checkpoints (goal_id, node_id, status, output_summary, snapshot_json) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (goal_id, node_id, node_status, output_summary[:1000], json.dumps(file_snapshot or {})),
                )
                conn.execute(
                    """
                    UPDATE autonomous_goals
                    SET status = ?, completed_nodes_json = ?, current_node = ?, pending_nodes_json = ?,
                        retries = ?, elapsed_ms = ?, completion_percent = ?, last_error = ?,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE goal_id = ?
                    """,
                    (
                        goal_status,
                        json.dumps(completed_nodes),
                        current_node,
                        json.dumps(pending_nodes),
                        int(retries),
                        round(float(elapsed_ms), 2),
                        round(float(completion_percent), 2),
                        last_error,
                        goal_id,
                    ),
                )
                conn.commit()
                return int(cur.lastrowid)
            finally:
                conn.close()

    def get_goal(self, goal_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM autonomous_goals WHERE goal_id = ?", (goal_id,)).fetchone()
                if not row:
                    return None
                cps = conn.execute(
                    "SELECT id, node_id, status, output_summary, created_at "
                    "FROM autonomous_checkpoints WHERE goal_id = ? ORDER BY id ASC",
                    (goal_id,),
                ).fetchall()
            finally:
                conn.close()

        item = dict(row)
        item["dag"] = json.loads(item.pop("dag_json"))
        item["completed_nodes"] = json.loads(item.pop("completed_nodes_json"))
        item["pending_nodes"] = json.loads(item.pop("pending_nodes_json"))
        item["checkpoints"] = [dict(c) for c in cps]
        return item

    def list_goals(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT goal_id, goal_text, project_type, target_dir, status, completed_nodes_json, "
                    "current_node, pending_nodes_json, retries, elapsed_ms, completion_percent, last_error, created_at "
                    "FROM autonomous_goals ORDER BY updated_at DESC LIMIT ?",
                    (max(1, min(limit, 100)),),
                ).fetchall()
            finally:
                conn.close()

        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["completed_nodes"] = json.loads(d.pop("completed_nodes_json"))
            d["pending_nodes"] = json.loads(d.pop("pending_nodes_json"))
            out.append(d)
        return out

    def undo_last_step(self, goal_id: str) -> dict[str, Any]:
        """Restore file state captured in the most recent checkpoint and roll back that completed node."""
        with self._lock:
            conn = self._connect()
            try:
                goal_row = conn.execute("SELECT * FROM autonomous_goals WHERE goal_id = ?", (goal_id,)).fetchone()
                if not goal_row:
                    return {"undone": False, "error": "Goal not found."}
                cp_row = conn.execute(
                    "SELECT * FROM autonomous_checkpoints WHERE goal_id = ? ORDER BY id DESC LIMIT 1",
                    (goal_id,),
                ).fetchone()
                if not cp_row:
                    return {"undone": False, "error": "No checkpoint available to undo."}

                snapshot: dict[str, str | None] = json.loads(cp_row["snapshot_json"] or "{}")
                restored_files: list[str] = []
                removed_files: list[str] = []
                for fpath, prev_content in snapshot.items():
                    if prev_content is None:
                        if os.path.isfile(fpath):
                            os.remove(fpath)
                            removed_files.append(fpath)
                    else:
                        os.makedirs(os.path.dirname(fpath), exist_ok=True)
                        with open(fpath, "w", encoding="utf-8") as f:
                            f.write(prev_content)
                        restored_files.append(fpath)

                node_id = cp_row["node_id"]
                completed = json.loads(goal_row["completed_nodes_json"] or "[]")
                pending = json.loads(goal_row["pending_nodes_json"] or "[]")
                dag = json.loads(goal_row["dag_json"] or "{}")
                total_nodes = max(1, len(dag.get("nodes", [])))

                if node_id in completed:
                    completed.remove(node_id)
                if node_id not in pending:
                    pending.insert(0, node_id)

                pct = round((len(completed) / total_nodes) * 100.0, 2)
                conn.execute("DELETE FROM autonomous_checkpoints WHERE id = ?", (cp_row["id"],))
                conn.execute(
                    """
                    UPDATE autonomous_goals
                    SET status = 'paused', completed_nodes_json = ?, current_node = ?,
                        pending_nodes_json = ?, completion_percent = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE goal_id = ?
                    """,
                    (json.dumps(completed), node_id, json.dumps(pending), pct, goal_id),
                )
                conn.commit()
                return {
                    "undone": True,
                    "node_id": node_id,
                    "restored_files": restored_files,
                    "removed_files": removed_files,
                    "completion_percent": pct,
                }
            finally:
                conn.close()
