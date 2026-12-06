"""Thread-safe SQLite persistence for sessions, chat history, facts, and semantic/code tables."""

from __future__ import annotations

import json
import sqlite3
import threading
from typing import Any


class SQLiteStore:
    """Manages persistent Ace tables inside agent_data.db."""

    def __init__(self, db_path: str, default_model: str = "ace:latest") -> None:
        self.db_path = db_path
        self.default_model = default_model
        self.lock = threading.Lock()
        self.active_session_id = self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> int:
        with self.lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS sessions (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        title TEXT NOT NULL DEFAULT 'New Chat',
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS chat_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id INTEGER NOT NULL DEFAULT 1,
                        role TEXT NOT NULL,
                        content TEXT NOT NULL,
                        tool_used TEXT,
                        tools_used TEXT,
                        model TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                cols = [r["name"] for r in conn.execute("PRAGMA table_info(chat_history)").fetchall()]
                if "session_id" not in cols:
                    conn.execute("ALTER TABLE chat_history ADD COLUMN session_id INTEGER NOT NULL DEFAULT 1")

                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS user_facts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        fact TEXT NOT NULL UNIQUE,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS semantic_memories (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        memory_type TEXT NOT NULL,
                        content TEXT NOT NULL,
                        embedding_json TEXT NOT NULL,
                        session_id INTEGER,
                        importance REAL NOT NULL DEFAULT 1.0,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS code_chunks (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        filepath TEXT NOT NULL,
                        symbol TEXT NOT NULL,
                        start_line INTEGER NOT NULL,
                        end_line INTEGER NOT NULL,
                        content TEXT NOT NULL,
                        embedding_json TEXT NOT NULL,
                        mtime REAL NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS request_logs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id INTEGER,
                        query_preview TEXT NOT NULL,
                        intent TEXT NOT NULL,
                        knowledge_mode TEXT NOT NULL DEFAULT 'STATIC_KNOWLEDGE',
                        selected_agent TEXT NOT NULL,
                        selected_tool TEXT,
                        latency_ms REAL NOT NULL DEFAULT 0.0,
                        model_used TEXT NOT NULL,
                        tokens_est INTEGER NOT NULL DEFAULT 0,
                        retries INTEGER NOT NULL DEFAULT 0,
                        success INTEGER NOT NULL DEFAULT 1,
                        failure_reason TEXT,
                        quality_score REAL NOT NULL DEFAULT 0.0,
                        quality_json TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS workspace_index_cache (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        signature_json TEXT NOT NULL,
                        graph_json TEXT NOT NULL,
                        tree_text TEXT NOT NULL,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )

                existing = conn.execute(
                    "SELECT id FROM sessions ORDER BY updated_at DESC, id DESC LIMIT 1"
                ).fetchone()
                if existing:
                    active_id = int(existing["id"])
                else:
                    cur = conn.execute("INSERT INTO sessions (title) VALUES ('New Chat')")
                    active_id = int(cur.lastrowid)
                conn.commit()
                return active_id
            finally:
                conn.close()

    def load_history_rows(self, session_id: int | None = None) -> list[dict[str, Any]]:
        sid = session_id if session_id is not None else self.active_session_id
        with self.lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT id, session_id, role, content, tool_used, tools_used, model, created_at "
                    "FROM chat_history WHERE session_id = ? ORDER BY id ASC",
                    (sid,),
                ).fetchall()
            finally:
                conn.close()

        messages: list[dict[str, Any]] = []
        for row in rows:
            tools_list: list[str] = []
            if row["tools_used"]:
                try:
                    parsed = json.loads(row["tools_used"])
                    if isinstance(parsed, list):
                        tools_list = parsed
                except json.JSONDecodeError:
                    tools_list = []
            messages.append(
                {
                    "id": row["id"],
                    "session_id": row["session_id"],
                    "role": row["role"],
                    "content": row["content"],
                    "tool_used": row["tool_used"],
                    "tools_used": tools_list,
                    "model": row["model"] or self.default_model,
                    "created_at": row["created_at"],
                }
            )
        return messages

    def save_history_row(
        self,
        role: str,
        content: str,
        tool_used: str | None = None,
        tools_used: list[str] | None = None,
        model: str | None = None,
        session_id: int | None = None,
    ) -> int:
        sid = session_id if session_id is not None else self.active_session_id
        with self.lock:
            conn = self._connect()
            try:
                cursor = conn.execute(
                    "INSERT INTO chat_history (session_id, role, content, tool_used, tools_used, model) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (sid, role, content, tool_used, json.dumps(tools_used or []), model),
                )
                if role == "user":
                    sess = conn.execute("SELECT title FROM sessions WHERE id = ?", (sid,)).fetchone()
                    if sess and sess["title"] == "New Chat":
                        snippet = content.strip().replace("\n", " ")
                        auto_title = snippet[:42] + ("..." if len(snippet) > 42 else "")
                        conn.execute(
                            "UPDATE sessions SET title = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                            (auto_title or "New Chat", sid),
                        )
                    else:
                        conn.execute("UPDATE sessions SET updated_at = CURRENT_TIMESTAMP WHERE id = ?", (sid,))
                else:
                    conn.execute("UPDATE sessions SET updated_at = CURRENT_TIMESTAMP WHERE id = ?", (sid,))
                conn.commit()
                return int(cursor.lastrowid)
            finally:
                conn.close()

    def clear_session_history(self, session_id: int | None = None) -> None:
        sid = session_id if session_id is not None else self.active_session_id
        with self.lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM chat_history WHERE session_id = ?", (sid,))
                conn.execute(
                    "UPDATE sessions SET title = 'New Chat', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (sid,),
                )
                conn.commit()
            finally:
                conn.close()

    def pop_last_assistant(self, session_id: int | None = None) -> str | None:
        sid = session_id if session_id is not None else self.active_session_id
        with self.lock:
            conn = self._connect()
            try:
                last_row = conn.execute(
                    "SELECT id, role FROM chat_history WHERE session_id = ? ORDER BY id DESC LIMIT 1",
                    (sid,),
                ).fetchone()
                if last_row and last_row["role"] == "assistant":
                    conn.execute("DELETE FROM chat_history WHERE id = ?", (last_row["id"],))
                    conn.commit()
                user_row = conn.execute(
                    "SELECT content FROM chat_history WHERE session_id = ? AND role = 'user' ORDER BY id DESC LIMIT 1",
                    (sid,),
                ).fetchone()
                return user_row["content"] if user_row else None
            finally:
                conn.close()

    def list_sessions(self) -> list[dict[str, Any]]:
        with self.lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT s.id, s.title, s.created_at, s.updated_at, COUNT(c.id) AS message_count
                    FROM sessions s
                    LEFT JOIN chat_history c ON c.session_id = s.id
                    GROUP BY s.id
                    ORDER BY s.updated_at DESC, s.id DESC
                    """
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def get_session(self, session_id: int) -> dict[str, Any] | None:
        with self.lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT id, title, created_at, updated_at FROM sessions WHERE id = ?",
                    (session_id,),
                ).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

    def create_session(self, title: str = "New Chat") -> dict[str, Any]:
        clean_title = (title or "New Chat").strip()[:60] or "New Chat"
        with self.lock:
            conn = self._connect()
            try:
                cur = conn.execute("INSERT INTO sessions (title) VALUES (?)", (clean_title,))
                new_id = int(cur.lastrowid)
                conn.commit()
                row = conn.execute(
                    "SELECT id, title, created_at, updated_at FROM sessions WHERE id = ?",
                    (new_id,),
                ).fetchone()
                return dict(row)
            finally:
                conn.close()

    def delete_session(self, session_id: int) -> bool:
        with self.lock:
            conn = self._connect()
            try:
                existing = conn.execute("SELECT id FROM sessions WHERE id = ?", (session_id,)).fetchone()
                if not existing:
                    return False
                conn.execute("DELETE FROM chat_history WHERE session_id = ?", (session_id,))
                conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
                conn.commit()
                return True
            finally:
                conn.close()

    def log_request(
        self,
        *,
        session_id: int | None,
        query_preview: str,
        intent: str,
        knowledge_mode: str,
        selected_agent: str,
        selected_tool: str | None,
        latency_ms: float,
        model_used: str,
        tokens_est: int,
        retries: int,
        success: bool,
        failure_reason: str | None = None,
        quality_score: float = 0.0,
        quality_details: dict[str, Any] | None = None,
    ) -> int:
        with self.lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO request_logs (
                        session_id, query_preview, intent, knowledge_mode, selected_agent,
                        selected_tool, latency_ms, model_used, tokens_est, retries,
                        success, failure_reason, quality_score, quality_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        (query_preview or "")[:180],
                        intent,
                        knowledge_mode,
                        selected_agent,
                        selected_tool,
                        round(float(latency_ms), 2),
                        model_used,
                        int(tokens_est),
                        int(retries),
                        1 if success else 0,
                        failure_reason,
                        round(float(quality_score), 3),
                        json.dumps(quality_details or {}),
                    ),
                )
                conn.commit()
                return int(cur.lastrowid)
            finally:
                conn.close()

    def get_recent_logs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT id, session_id, query_preview, intent, knowledge_mode, selected_agent, "
                    "selected_tool, latency_ms, model_used, tokens_est, retries, success, "
                    "failure_reason, quality_score, quality_json, created_at "
                    "FROM request_logs ORDER BY id DESC LIMIT ?",
                    (max(1, min(limit, 500)),),
                ).fetchall()
                out: list[dict[str, Any]] = []
                for r in rows:
                    item = dict(r)
                    item["success"] = bool(item["success"])
                    try:
                        item["quality_details"] = json.loads(item.pop("quality_json") or "{}")
                    except Exception:
                        item["quality_details"] = {}
                    out.append(item)
                return out
            finally:
                conn.close()

    def search_past_questions(self, query: str = "", limit: int = 8) -> list[dict[str, Any]]:
        """Retrieve past user questions from SQLite chat_history across sessions."""
        with self.lock:
            conn = self._connect()
            try:
                if "yesterday" in (query or "").lower():
                    rows = conn.execute(
                        "SELECT content, created_at FROM chat_history "
                        "WHERE role = 'user' AND date(created_at) = date('now', '-1 day') "
                        "ORDER BY id DESC LIMIT ?",
                        (limit,),
                    ).fetchall()
                    if rows:
                        return [dict(r) for r in rows]
                rows = conn.execute(
                    "SELECT content, created_at FROM chat_history "
                    "WHERE role = 'user' ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def get_db_stats(self) -> dict[str, int]:
        with self.lock:
            conn = self._connect()
            try:
                return {
                    "sessions": int(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]),
                    "chat_history": int(conn.execute("SELECT COUNT(*) FROM chat_history").fetchone()[0]),
                    "user_facts": int(conn.execute("SELECT COUNT(*) FROM user_facts").fetchone()[0]),
                    "semantic_memories": int(conn.execute("SELECT COUNT(*) FROM semantic_memories").fetchone()[0]),
                    "code_chunks": int(conn.execute("SELECT COUNT(*) FROM code_chunks").fetchone()[0]),
                    "request_logs": int(conn.execute("SELECT COUNT(*) FROM request_logs").fetchone()[0]),
                }
            finally:
                conn.close()
