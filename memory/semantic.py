"""Typed semantic memory with lightweight local vector embeddings and top-K retrieval."""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import threading
from typing import Any

MEMORY_TYPES = (
    "conversation",
    "preference",
    "project",
    "skill",
    "coding_style",
    "fact",
    "recent_context",
)


from functools import lru_cache


@lru_cache(maxsize=2048)
def _embed_text_cached(cleaned: str, dim: int = 128) -> tuple[float, ...]:
    vec = [0.0] * dim
    words = re.findall(r"[a-z0-9_]+", cleaned)
    tokens: list[str] = list(words)
    for w in words:
        if len(w) >= 3:
            for i in range(len(w) - 2):
                tokens.append(w[i : i + 3])

    for tok in tokens:
        digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=4).digest()
        idx = int.from_bytes(digest, "little") % dim
        vec[idx] += 1.0

    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0.0:
        vec = [round(v / norm, 6) for v in vec]
    return tuple(vec)


def embed_text(text: str, dim: int = 128) -> list[float]:
    """Compute a fast, cached L2-normalized vector embedding using word + char-3-gram hashing."""
    cleaned = re.sub(r"\s+", " ", (text or "").lower()).strip()
    if not cleaned:
        return [0.0] * dim
    return list(_embed_text_cached(cleaned, dim))


def cosine_similarity(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


class SemanticMemoryManager:
    """Stores typed memories and injects only top-K relevant context into Ace."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._lock = threading.Lock()

    def add_memory(
        self,
        memory_type: str,
        content: str,
        session_id: int | None = None,
        importance: float = 1.0,
    ) -> int:
        mtype = memory_type if memory_type in MEMORY_TYPES else "conversation"
        clean = (content or "").strip()
        if not clean:
            return -1
        vec = embed_text(clean)
        with self._lock:
            conn = sqlite3.connect(self.db_path)
            try:
                cur = conn.execute(
                    "INSERT INTO semantic_memories (memory_type, content, embedding_json, session_id, importance) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (mtype, clean[:1200], json.dumps(vec), session_id, importance),
                )
                conn.commit()
                return int(cur.lastrowid)
            finally:
                conn.close()

    def auto_classify_and_store(self, user_msg: str, session_id: int | None = None) -> None:
        """Heuristically extract preferences, projects, skills, coding style, and recent context."""
        text = (user_msg or "").strip()
        if not text:
            return
        lower = text.lower()
        if any(k in lower for k in ("i prefer", "my favorite", "always ", "don't use", "never use")):
            self.add_memory("preference", text, session_id=session_id, importance=1.4)
        elif any(k in lower for k in ("my project", "building ", "workspace", "repository", "ace")):
            self.add_memory("project", text, session_id=session_id, importance=1.2)
        elif any(k in lower for k in ("python", "flask", "sql", "javascript", "webgl", "docker")):
            self.add_memory("skill", text, session_id=session_id, importance=1.1)
        elif any(k in lower for k in ("type hints", "pep8", "clean code", "coding style", "modular")):
            self.add_memory("coding_style", text, session_id=session_id, importance=1.3)
        else:
            self.add_memory("recent_context", text, session_id=session_id, importance=1.0)

    def search(
        self,
        query: str,
        top_k: int = 5,
        memory_types: list[str] | None = None,
        max_chars: int = 1200,
    ) -> list[dict[str, Any]]:
        """Retrieve top-K semantically relevant memories within a strict character budget."""
        q_vec = embed_text(query)
        with self._lock:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            try:
                if memory_types:
                    placeholders = ",".join("?" for _ in memory_types)
                    rows = conn.execute(
                        f"SELECT id, memory_type, content, embedding_json, importance, created_at "
                        f"FROM semantic_memories WHERE memory_type IN ({placeholders}) ORDER BY id DESC LIMIT 250",
                        tuple(memory_types),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT id, memory_type, content, embedding_json, importance, created_at "
                        "FROM semantic_memories ORDER BY id DESC LIMIT 250"
                    ).fetchall()
            finally:
                conn.close()

        scored: list[tuple[float, dict[str, Any]]] = []
        for r in rows:
            try:
                vec = json.loads(r["embedding_json"])
            except Exception:
                continue
            sim = cosine_similarity(q_vec, vec) * float(r["importance"])
            if sim > 0.05:
                scored.append(
                    (
                        sim,
                        {
                            "id": r["id"],
                            "memory_type": r["memory_type"],
                            "content": r["content"],
                            "score": round(sim, 4),
                            "created_at": r["created_at"],
                        },
                    )
                )

        scored.sort(key=lambda x: x[0], reverse=True)
        selected: list[dict[str, Any]] = []
        used_chars = 0
        seen_content: set[str] = set()
        for _, item in scored:
            c = item["content"]
            if c in seen_content:
                continue
            if used_chars + len(c) > max_chars and selected:
                break
            seen_content.add(c)
            selected.append(item)
            used_chars += len(c)
            if len(selected) >= top_k:
                break
        return selected

    def counts_by_type(self) -> dict[str, int]:
        with self._lock:
            conn = sqlite3.connect(self.db_path)
            try:
                rows = conn.execute(
                    "SELECT memory_type, COUNT(*) FROM semantic_memories GROUP BY memory_type"
                ).fetchall()
                return {r[0]: int(r[1]) for r in rows}
            finally:
                conn.close()
