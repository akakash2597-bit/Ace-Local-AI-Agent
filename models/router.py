"""Multi-Model Router choosing the best installed Ollama model per task category."""

from __future__ import annotations

import json
import os
import threading
import time
import ollama


class ModelRouter:
    """Routes coding, vision, reasoning, fast chat, and summarization tasks dynamically."""

    def __init__(self, default_model: str = "ace:latest", registry_path: str | None = None) -> None:
        self.default_model = default_model
        self.registry_path = registry_path or os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "registry.json"
        )
        self._registry = self._load_registry()
        self._cached_models: list[str] = []
        self._cache_expires: float = 0.0
        self._lock = threading.Lock()

    def _load_registry(self) -> dict[str, list[str]]:
        fallback = {
            "fast_chat": ["qwen2.5:1.5b", "qwen2.5:3b", "ace:latest"],
            "coding": ["deepseek-coder:6.7b", "deepseek-coder:1.3b", "qwen2.5-coder:3b", "qwen2.5:3b", "ace:latest"],
            "reasoning": ["qwen2.5:14b", "qwen2.5:7b", "ace:latest", "qwen2.5:3b"],
            "vision": ["moondream:latest", "moondream", "llava:latest", "llava"],
            "summarization": ["qwen2.5:1.5b", "qwen2.5:3b", "ace:latest"],
        }
        if os.path.isfile(self.registry_path):
            try:
                with open(self.registry_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    fallback.update(loaded)
            except Exception:
                pass
        return fallback

    def get_installed_models(self, force_refresh: bool = False) -> list[str]:
        now = time.monotonic()
        with self._lock:
            if not force_refresh and self._cached_models and now < self._cache_expires:
                return list(self._cached_models)

        models: list[str] = []
        try:
            listing = ollama.list()
            raw = getattr(listing, "models", None)
            if raw is None and isinstance(listing, dict):
                raw = listing.get("models", [])
            for item in raw or []:
                name = getattr(item, "model", None) or (
                    item.get("model") or item.get("name") if isinstance(item, dict) else None
                )
                if name and name not in models:
                    models.append(name)
        except Exception:
            pass

        if self.default_model not in models:
            models.insert(0, self.default_model)

        with self._lock:
            self._cached_models = list(models)
            self._cache_expires = now + 60.0
        return models

    def select_model(self, task_type: str = "reasoning", requested_model: str | None = None) -> str:
        """Select optimal installed model for task_type unless user explicitly pinned another model."""
        req = (requested_model or "").strip()
        if req and req not in ("auto", self.default_model):
            return req

        installed = self.get_installed_models()
        candidates = self._registry.get(task_type, self._registry.get("reasoning", [self.default_model]))
        for candidate in candidates:
            if candidate in installed:
                return candidate
            prefix = candidate.split(":")[0]
            for inst in installed:
                if inst.split(":")[0] == prefix:
                    return inst
        return self.default_model

    def describe_routing(self) -> dict[str, str]:
        return {task: self.select_model(task) for task in self._registry}

    def get_loaded_models(self) -> list[str]:
        """Return currently memory-resident Ollama models via ollama.ps() when available."""
        loaded: list[str] = []
        try:
            ps_fn = getattr(ollama, "ps", None)
            if callable(ps_fn):
                res = ps_fn()
                raw = getattr(res, "models", None) or (res.get("models", []) if isinstance(res, dict) else [])
                for item in raw or []:
                    name = getattr(item, "model", None) or (
                        item.get("model") or item.get("name") if isinstance(item, dict) else None
                    )
                    if name:
                        loaded.append(str(name))
        except Exception:
            pass
        return loaded

    def warmup_model(self, model: str | None = None) -> bool:
        """Keep default Ollama model pinned in memory with keep_alive='15m'."""
        target = model or self.default_model
        try:
            ollama.chat(
                model=target,
                messages=[{"role": "user", "content": "ping"}],
                options={"num_predict": 1},
                keep_alive="15m",
            )
            return True
        except Exception:
            return False
