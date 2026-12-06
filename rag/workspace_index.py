"""Persistent Workspace Intelligence: file tree, AST dependency graph, and change-aware caching."""

from __future__ import annotations

import ast
import json
import os
import re
import sqlite3
import threading
import time
from typing import Any

from core.execution_timeline import report_real_progress

_IGNORE_DIRS = {".git", ".pytest_cache", "__pycache__", "venv", ".venv", "uploads_temp", "logs", "node_modules"}
_CATEGORY_MAP = {
    ".py": "python",
    ".html": "html",
    ".css": "css",
    ".js": "javascript",
    ".md": "markdown",
    ".db": "sqlite",
    ".sqlite": "sqlite",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".webp": "image",
    ".svg": "image",
    ".pdf": "pdf",
    ".json": "config",
}


class WorkspaceIndexer:
    """Indexes the Ace workspace once, persists to SQLite, and rebuilds only on file changes or explicit refresh."""

    def __init__(self, base_dir: str, db_path: str | None = None) -> None:
        self.base_dir = base_dir
        self.db_path = db_path or os.path.join(base_dir, "agent_data.db")
        self._lock = threading.Lock()
        self._files: dict[str, dict[str, Any]] = {}
        self._edges: list[dict[str, str]] = []
        self._signature: dict[str, list[Any]] = {}
        self._tree_text: str = ""
        self._indexed = False
        self._last_scan_ms: float = 0.0
        self._load_cached_from_db()

    def _compute_signature(self) -> dict[str, list[Any]]:
        sig: dict[str, list[Any]] = {}
        for root, dirs, filenames in os.walk(self.base_dir):
            dirs[:] = [d for d in sorted(dirs) if d not in _IGNORE_DIRS]
            for fname in sorted(filenames):
                full = os.path.join(root, fname)
                rel = os.path.relpath(full, self.base_dir).replace("\\", "/")
                if rel.startswith("static/generated/") or rel.endswith((".db", ".db-journal")):
                    continue
                try:
                    st = os.stat(full)
                    sig[rel] = [round(st.st_mtime, 3), int(st.st_size)]
                except OSError:
                    continue
        return sig

    def has_changes(self) -> bool:
        if not self._indexed:
            return True
        current = self._compute_signature()
        with self._lock:
            return current != self._signature

    def _load_cached_from_db(self) -> bool:
        if not os.path.isfile(self.db_path):
            return False
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            try:
                tbl = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='workspace_index_cache'"
                ).fetchone()
                if not tbl:
                    return False
                row = conn.execute(
                    "SELECT signature_json, graph_json, tree_text FROM workspace_index_cache WHERE id = 1"
                ).fetchone()
                if not row:
                    return False
                sig = json.loads(row["signature_json"])
                graph = json.loads(row["graph_json"])
                nodes = graph.get("nodes", [])
                with self._lock:
                    self._signature = sig
                    self._files = {n["path"]: n for n in nodes if isinstance(n, dict) and "path" in n}
                    self._edges = graph.get("edges", [])
                    self._tree_text = row["tree_text"] or ""
                    self._indexed = bool(self._files)
                return self._indexed
            finally:
                conn.close()
        except Exception:
            return False

    def _save_cache_to_db(self, sig: dict[str, list[Any]], graph: dict[str, Any], tree_text: str) -> None:
        try:
            conn = sqlite3.connect(self.db_path)
            try:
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
                conn.execute(
                    """
                    INSERT INTO workspace_index_cache (id, signature_json, graph_json, tree_text, updated_at)
                    VALUES (1, ?, ?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(id) DO UPDATE SET
                        signature_json = excluded.signature_json,
                        graph_json = excluded.graph_json,
                        tree_text = excluded.tree_text,
                        updated_at = CURRENT_TIMESTAMP
                    """,
                    (json.dumps(sig), json.dumps(graph), tree_text),
                )
                conn.commit()
            finally:
                conn.close()
        except Exception:
            pass

    @staticmethod
    def _build_tree_text(rel_paths: list[str]) -> str:
        tree: dict[str, Any] = {}
        for rel in sorted(rel_paths):
            cur = tree
            parts = rel.split("/")
            for part in parts[:-1]:
                cur = cur.setdefault(part, {})
            cur.setdefault(parts[-1], None)

        lines: list[str] = ["AI-Agent/"]

        def walk(node: dict[str, Any], prefix: str = "") -> None:
            keys = sorted(node.keys(), key=lambda k: (node[k] is None, k.lower()))
            for idx, key in enumerate(keys):
                is_last = idx == len(keys) - 1
                branch = "└── " if is_last else "├── "
                sub = node[key]
                lines.append(f"{prefix}{branch}{key}{'/' if isinstance(sub, dict) else ''}")
                if isinstance(sub, dict):
                    walk(sub, prefix + ("    " if is_last else "│   "))

        walk(tree)
        return "\n".join(lines)

    def scan(self, force: bool = False) -> dict[str, Any]:
        """Scan project files and AST graph only when changed or force=True."""
        t0 = time.perf_counter()
        if not force and self._indexed and not self.has_changes():
            return self.get_graph()

        files_map: dict[str, dict[str, Any]] = {}
        edges: list[dict[str, str]] = []
        sig: dict[str, list[Any]] = {}

        for root, dirs, filenames in os.walk(self.base_dir):
            dirs[:] = [d for d in sorted(dirs) if d not in _IGNORE_DIRS]
            for fname in sorted(filenames):
                full = os.path.join(root, fname)
                rel = os.path.relpath(full, self.base_dir).replace("\\", "/")
                if rel.startswith("static/generated/") or rel.endswith((".db", ".db-journal")):
                    continue
                try:
                    st = os.stat(full)
                    sig[rel] = [round(st.st_mtime, 3), int(st.st_size)]
                except OSError:
                    continue
                ext = os.path.splitext(fname)[1].lower()
                category = _CATEGORY_MAP.get(ext, "other")
                meta: dict[str, Any] = {
                    "path": rel,
                    "category": category,
                    "size": int(st.st_size),
                    "imports": [],
                    "symbols": [],
                    "routes": [],
                    "tables": [],
                }
                if category == "python":
                    self._inspect_python(full, rel, meta, edges)
                elif category in ("html", "javascript"):
                    self._inspect_web(full, rel, meta, edges)
                files_map[rel] = meta

        tree_text = self._build_tree_text(list(files_map.keys()))
        report_real_progress("workspace_indexer", f"Indexed {len(files_map)} files & {len(edges)} edges", len(files_map), max(1, len(files_map)))
        with self._lock:
            self._files = files_map
            self._edges = edges
            self._signature = sig
            self._tree_text = tree_text
            self._indexed = True
            self._last_scan_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        graph = self.get_graph()
        self._save_cache_to_db(sig, graph, tree_text)
        return graph

    def _inspect_python(self, full_path: str, rel: str, meta: dict[str, Any], edges: list[dict[str, str]]) -> None:
        try:
            with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                src = f.read()
        except Exception:
            return
        for tbl_match in re.finditer(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-zA-Z0-9_]+)", src, re.IGNORECASE):
            tbl = tbl_match.group(1)
            if tbl not in meta["tables"]:
                meta["tables"].append(tbl)
        for r_match in re.finditer(r"@\w+\.(?:get|post|put|delete|route)\(\s*['\"]([^'\"]+)['\"]", src):
            meta["routes"].append(r_match.group(1))
        try:
            tree = ast.parse(src)
        except SyntaxError:
            return
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    meta["imports"].append(alias.name)
                    edges.append({"from": rel, "to": alias.name, "kind": "import"})
            elif isinstance(node, ast.ImportFrom) and node.module:
                meta["imports"].append(node.module)
                edges.append({"from": rel, "to": node.module, "kind": "import"})
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                meta["symbols"].append({"name": node.name, "line": node.lineno, "kind": type(node).__name__})

    def _inspect_web(self, full_path: str, rel: str, meta: dict[str, Any], edges: list[dict[str, str]]) -> None:
        try:
            with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                src = f.read()
        except Exception:
            return
        for match in re.finditer(r"(?:fetch|src|href)\s*[=(]\s*['\"]([^'\"]+)['\"]", src):
            ref = match.group(1)
            if ref.startswith(("/", "static/")):
                edges.append({"from": rel, "to": ref, "kind": "web_ref"})

    def ensure_indexed(self) -> None:
        if not self._indexed:
            self.scan()

    def get_tree(self) -> str:
        self.ensure_indexed()
        with self._lock:
            return self._tree_text or self._build_tree_text(list(self._files.keys()))

    def get_graph(self) -> dict[str, Any]:
        self.ensure_indexed()
        with self._lock:
            by_cat: dict[str, int] = {}
            for info in self._files.values():
                cat = info["category"]
                by_cat[cat] = by_cat.get(cat, 0) + 1
            return {
                "total_files": len(self._files),
                "total_edges": len(self._edges),
                "categories": by_cat,
                "nodes": list(self._files.values()),
                "edges": list(self._edges),
                "tree": self._tree_text,
                "cached": self._indexed,
                "last_scan_ms": self._last_scan_ms,
            }

    def answer_query(self, question: str = "", **kwargs: Any) -> str:
        """Answer structural queries, tree requests, and refresh commands directly from index."""
        q = (question or str(kwargs.get("query", "")) or "").strip()
        lower = q.lower()

        if any(k in lower for k in ("refresh index", "refresh project", "rebuild index", "reindex")):
            graph = self.scan(force=True)
            return f"Workspace index refreshed cleanly ({graph['total_files']} files, {graph['total_edges']} dependency edges)."

        self.ensure_indexed()
        with self._lock:
            files = dict(self._files)
            edges = list(self._edges)

        if any(k in lower for k in ("project tree", "project structure", "folder structure", "directory tree", "show structure")):
            tree = self.get_tree()
            return f"**Indexed Workspace Structure** ({len(files)} files):\n```\n{tree}\n```"

        if "dependency graph" in lower or "project graph" in lower:
            internal_edges = [f"- `{e['from']}` → `{e['to']}` ({e['kind']})" for e in edges[:35]]
            return (
                f"**Workspace Dependency Graph** ({len(files)} files, {len(edges)} edges):\n"
                + ("\n".join(internal_edges) if internal_edges else "No edges recorded.")
            )

        imp_match = re.search(r"imports?\s+([a-zA-Z0-9_\.]+)", lower)
        if imp_match:
            target = imp_match.group(1).strip("?.,")
            hits = [
                f"- `{rel}`"
                for rel, meta in files.items()
                if any(imp == target or imp.startswith(target + ".") or target in imp.lower() for imp in meta["imports"])
            ]
            return (
                f"Files importing **`{target}`**:\n" + "\n".join(hits)
                if hits
                else f"No Python files in the workspace import `{target}`."
            )

        if "database" in lower and ("create" in lower or "which file" in lower or "table" in lower):
            hits = [f"- `{rel}` (tables: {', '.join(meta['tables'])})" for rel, meta in files.items() if meta["tables"]]
            return "Files creating SQLite tables in `agent_data.db`:\n" + "\n".join(hits) if hits else "No `CREATE TABLE` definitions found."

        tokens = [
            t for t in re.findall(r"[a-z0-9_]+", lower)
            if t not in {"where", "is", "are", "implemented", "defined", "located", "file", "which", "in", "the", "a", "an", "find", "show"}
        ]
        matches: list[str] = []
        for rel, meta in files.items():
            matched_syms = [f"{s['name']} (L{s['line']})" for s in meta["symbols"] if any(tok in s["name"].lower() for tok in tokens)]
            matched_routes = [r for r in meta["routes"] if any(tok in r.lower() for tok in tokens)]
            if matched_syms or matched_routes or any(tok in rel.lower() for tok in tokens):
                detail = []
                if matched_syms:
                    detail.append("symbols: " + ", ".join(matched_syms[:5]))
                if matched_routes:
                    detail.append("routes: " + ", ".join(matched_routes[:5]))
                matches.append(f"- `{rel}`" + (f" ({'; '.join(detail)})" if detail else ""))

        if matches:
            return f"Workspace matches for `{' '.join(tokens)}`:\n" + "\n".join(matches[:12])
        return f"No exact workspace symbols matched '{q}'. Indexed {len(files)} project files."
