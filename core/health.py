"""Background Health Monitor tracking models, RAM, CPU, VRAM, DB, tools, and indexes."""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from datetime import datetime, timezone
from typing import Any

import ollama
import psutil


class HealthMonitor:
    """Periodically inspects Ace OS subsystems and classifies status as Healthy, Warning, or Offline."""

    def __init__(
        self,
        *,
        db_path: str,
        model_router: Any,
        workspace_indexer: Any,
        semantic_memory: Any,
        store: Any,
        interval_seconds: float = 30.0,
    ) -> None:
        self.db_path = db_path
        self.model_router = model_router
        self.workspace_indexer = workspace_indexer
        self.semantic_memory = semantic_memory
        self.store = store
        self.interval_seconds = interval_seconds
        self._lock = threading.Lock()
        self._latest: dict[str, Any] = {}
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="ace_health_monitor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()

    def _loop(self) -> None:
        self.run_check_now()
        while not self._stop_evt.wait(self.interval_seconds):
            self.run_check_now()

    @staticmethod
    def _status_rank(status: str) -> int:
        return {"Healthy": 0, "Warning": 1, "Offline": 2}.get(status, 1)

    @staticmethod
    def _inspect_vram(loaded_models_info: list[dict[str, Any]]) -> dict[str, Any]:
        total_vram_mb = 0.0
        for m in loaded_models_info:
            total_vram_mb += float(m.get("size_vram_mb", 0.0))
        # On AMD Ryzen 5 7520U integrated graphics (~486 MB UMA), local Ollama typically uses CPU + LPDDR5 RAM.
        return {
            "status": "Healthy",
            "mode": "CPU + Shared System RAM" if total_vram_mb == 0 else "GPU/UMA + RAM",
            "ollama_vram_used_mb": round(total_vram_mb, 1),
        }

    def run_check_now(self) -> dict[str, Any]:
        vm = psutil.virtual_memory()
        cpu_pct = psutil.cpu_percent(interval=None)
        ram_status = "Healthy" if vm.percent < 90.0 else "Warning"
        cpu_status = "Healthy" if cpu_pct < 90.0 else "Warning"

        # 1. Ollama installed & loaded models
        installed: list[str] = []
        loaded_models: list[str] = []
        loaded_info: list[dict[str, Any]] = []
        ollama_status = "Offline"
        ollama_error = None
        try:
            raw_list = ollama.list()
            raw_models = getattr(raw_list, "models", None) or (raw_list.get("models", []) if isinstance(raw_list, dict) else [])
            for item in raw_models or []:
                m_name = getattr(item, "model", None) or (item.get("model") or item.get("name") if isinstance(item, dict) else None)
                if m_name:
                    installed.append(str(m_name))
            ps_fn = getattr(ollama, "ps", None)
            if callable(ps_fn):
                ps_res = ps_fn()
                raw = getattr(ps_res, "models", None) or (ps_res.get("models", []) if isinstance(ps_res, dict) else [])
                for item in raw or []:
                    m_name = getattr(item, "model", None) or (item.get("model") or item.get("name") if isinstance(item, dict) else None)
                    sz_vram = getattr(item, "size_vram", 0) if not isinstance(item, dict) else item.get("size_vram", 0)
                    if m_name:
                        loaded_models.append(str(m_name))
                        loaded_info.append({"name": str(m_name), "size_vram_mb": round(float(sz_vram or 0) / (1024 * 1024), 1)})
            ollama_status = "Healthy" if installed else "Warning"
        except Exception as exc:
            ollama_status = "Offline"
            ollama_error = str(exc)

        # 2. Database & Embedding DB
        db_status = "Offline"
        db_stats: dict[str, int] = {}
        try:
            db_stats = self.store.get_db_stats()
            db_status = "Healthy"
        except Exception:
            try:
                conn = sqlite3.connect(self.db_path)
                conn.execute("SELECT 1").fetchone()
                conn.close()
                db_status = "Healthy"
            except Exception:
                db_status = "Offline"

        embed_count = int(db_stats.get("semantic_memories", 0)) + int(db_stats.get("code_chunks", 0))
        embed_status = "Healthy" if db_status == "Healthy" else "Offline"

        # 3. Workspace Index
        ws_graph = self.workspace_indexer.get_graph()
        ws_files = int(ws_graph.get("total_files", 0))
        ws_status = "Healthy" if ws_files > 0 else "Warning"

        # 4. Weather & Search Tools availability
        weather_status = "Healthy"
        search_status = "Healthy"
        try:
            import requests  # noqa: F401
        except Exception:
            weather_status = "Offline"
        try:
            from ddgs import DDGS  # noqa: F401
        except Exception:
            search_status = "Offline"

        vram_info = self._inspect_vram(loaded_info)
        components = {
            "ollama": {"status": ollama_status, "installed_models": installed, "loaded_models": loaded_models, "error": ollama_error},
            "memory": {"status": ram_status, "used_gb": round(vm.used / (1024 ** 3), 2), "total_gb": round(vm.total / (1024 ** 3), 2), "percent": vm.percent},
            "cpu": {"status": cpu_status, "percent": cpu_pct},
            "vram": vram_info,
            "database": {"status": db_status, "path": os.path.basename(self.db_path), "tables": db_stats},
            "weather_tool": {"status": weather_status, "provider": "wttr.in"},
            "search_tool": {"status": search_status, "provider": "DuckDuckGo (ddgs)"},
            "workspace_index": {"status": ws_status, "files": ws_files, "edges": int(ws_graph.get("total_edges", 0)), "cached": bool(ws_graph.get("cached", False))},
            "embedding_db": {"status": embed_status, "total_vectors": embed_count, "semantic_memories": db_stats.get("semantic_memories", 0), "code_chunks": db_stats.get("code_chunks", 0)},
        }

        worst_rank = max(self._status_rank(c["status"]) for c in components.values())
        overall = "Offline" if worst_rank >= 2 else ("Warning" if worst_rank == 1 else "Healthy")

        report = {
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "overall_status": overall,
            "loaded_models": loaded_models,
            "installed_models": installed,
            "components": components,
        }
        with self._lock:
            self._latest = report
        return report

    def get_snapshot(self, refresh_if_empty: bool = True) -> dict[str, Any]:
        with self._lock:
            has = bool(self._latest)
            snap = dict(self._latest)
        if not has and refresh_if_empty:
            return self.run_check_now()
        return snap
