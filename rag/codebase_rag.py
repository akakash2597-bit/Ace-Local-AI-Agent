"""Codebase RAG: AST-aware source chunking, SQLite vector storage, and targeted retrieval."""

from __future__ import annotations

import ast
import json
import os
import sqlite3
import threading
from typing import Any

from core.execution_timeline import report_real_progress
from memory.semantic import cosine_similarity, embed_text

_SOURCE_EXTS = {".py", ".html", ".css", ".js", ".md"}
_SKIP_DIRS = {".git", "__pycache__", "venv", ".venv", "uploads_temp", "logs", "node_modules"}


class CodebaseRAG:
    """Indexes source files into symbol-level chunks and retrieves only relevant snippets."""

    def __init__(self, base_dir: str, db_path: str) -> None:
        self.base_dir = base_dir
        self.db_path = db_path
        self._lock = threading.Lock()
        self._ready = False

    def _chunk_python_ast(self, rel_path: str, lines: list[str]) -> list[tuple[str, int, int, str]]:
        src = "\n".join(lines)
        try:
            tree = ast.parse(src)
        except SyntaxError:
            return self._chunk_generic(rel_path, lines)

        chunks: list[tuple[str, int, int, str]] = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                start = getattr(node, "lineno", 1)
                end = getattr(node, "end_lineno", min(len(lines), start + 30))
                snippet = "\n".join(lines[start - 1 : end])[:1200]
                chunks.append((node.name, start, end, snippet))
            elif isinstance(node, ast.ClassDef):
                start = getattr(node, "lineno", 1)
                end = getattr(node, "end_lineno", min(len(lines), start + 30))
                header_snippet = "\n".join(lines[start - 1 : min(end, start + 25)])[:1200]
                chunks.append((node.name, start, min(end, start + 25), header_snippet))
                for child in node.body:
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        c_start = getattr(child, "lineno", start)
                        c_end = getattr(child, "end_lineno", min(len(lines), c_start + 30))
                        c_snip = "\n".join(lines[c_start - 1 : c_end])[:1200]
                        chunks.append((f"{node.name}.{child.name}", c_start, c_end, c_snip))

        if not chunks:
            return self._chunk_generic(rel_path, lines)
        return chunks

    @staticmethod
    def _chunk_generic(rel_path: str, lines: list[str], step: int = 35) -> list[tuple[str, int, int, str]]:
        chunks: list[tuple[str, int, int, str]] = []
        for i in range(0, len(lines), step):
            block = "\n".join(lines[i : i + step]).strip()
            if block:
                chunks.append((f"lines_{i + 1}_{min(len(lines), i + step)}", i + 1, min(len(lines), i + step), block[:1200]))
        return chunks

    def index_workspace(self, force: bool = False) -> int:
        """Index source files incrementally — skip rebuild when mtimes match unless force=True."""
        rows_to_insert: list[tuple[str, str, int, int, str, str, float]] = []
        current_mtimes: dict[str, float] = {}

        for root, dirs, filenames in os.walk(self.base_dir):
            dirs[:] = [d for d in sorted(dirs) if d not in _SKIP_DIRS]
            for fname in sorted(filenames):
                ext = os.path.splitext(fname)[1].lower()
                if ext not in _SOURCE_EXTS:
                    continue
                full = os.path.join(root, fname)
                rel = os.path.relpath(full, self.base_dir).replace("\\", "/")
                if rel.startswith("static/generated/"):
                    continue
                try:
                    current_mtimes[rel] = round(os.path.getmtime(full), 3)
                except OSError:
                    continue

        if not force:
            with self._lock:
                conn = sqlite3.connect(self.db_path)
                try:
                    existing = conn.execute("SELECT DISTINCT filepath, mtime FROM code_chunks").fetchall()
                    stored_map = {str(r[0]): round(float(r[1]), 3) for r in existing}
                    if stored_map and stored_map == current_mtimes:
                        self._ready = True
                        return int(conn.execute("SELECT COUNT(*) FROM code_chunks").fetchone()[0])
                except Exception:
                    pass
                finally:
                    conn.close()

        total_files = max(1, len(current_mtimes))
        for f_idx, (rel, mtime) in enumerate(current_mtimes.items(), start=1):
            report_real_progress("codebase_rag", "Generating vectors", f_idx, total_files)
            full = os.path.join(self.base_dir, rel.replace("/", os.sep))
            ext = os.path.splitext(rel)[1].lower()
            try:
                with open(full, "r", encoding="utf-8", errors="ignore") as f:
                    lines = f.read().splitlines()
            except Exception:
                continue

            chunks = (
                self._chunk_python_ast(rel, lines)
                if ext == ".py"
                else self._chunk_generic(rel, lines)
            )
            for sym, sline, eline, content in chunks:
                vec = embed_text(f"{rel} {sym} {content}")
                rows_to_insert.append(
                    (rel, sym, sline, eline, content, json.dumps(vec), mtime)
                )

        with self._lock:
            conn = sqlite3.connect(self.db_path)
            try:
                conn.execute("DELETE FROM code_chunks")
                conn.executemany(
                    "INSERT INTO code_chunks (filepath, symbol, start_line, end_line, content, embedding_json, mtime) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    rows_to_insert,
                )
                conn.commit()
                self._ready = True
                return len(rows_to_insert)
            finally:
                conn.close()

    def ensure_indexed(self) -> None:
        if self._ready:
            return
        with self._lock:
            conn = sqlite3.connect(self.db_path)
            try:
                count = conn.execute("SELECT COUNT(*) FROM code_chunks").fetchone()[0]
                if count > 0:
                    self._ready = True
                    return
            finally:
                conn.close()
        self.index_workspace()

    def retrieve(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        """Retrieve only the top-K relevant source code chunks for a coding query."""
        self.ensure_indexed()
        q_vec = embed_text(query)
        with self._lock:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            try:
                rows = conn.execute(
                    "SELECT filepath, symbol, start_line, end_line, content, embedding_json FROM code_chunks"
                ).fetchall()
            finally:
                conn.close()

        scored: list[tuple[float, dict[str, Any]]] = []
        q_tokens = [t for t in query.lower().split() if len(t) >= 3]
        for r in rows:
            try:
                vec = json.loads(r["embedding_json"])
            except Exception:
                continue
            sim = cosine_similarity(q_vec, vec)
            sym_l = (r["symbol"] or "").lower()
            fp_l = (r["filepath"] or "").lower()
            lex_boost = sum(0.18 for tok in q_tokens if tok in sym_l) + sum(0.08 for tok in q_tokens if tok in fp_l)
            total = sim + lex_boost
            if total > 0.05:
                scored.append(
                    (
                        total,
                        {
                            "filepath": r["filepath"],
                            "symbol": r["symbol"],
                            "start_line": r["start_line"],
                            "end_line": r["end_line"],
                            "content": r["content"],
                            "score": round(total, 4),
                        },
                    )
                )
        scored.sort(key=lambda x: x[0], reverse=True)
        return [item for _, item in scored[:top_k]]
