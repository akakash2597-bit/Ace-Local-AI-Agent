"""Multi-layer TTL/LRU caching for responses, prompts, documents, and SQLite."""

from __future__ import annotations

import hashlib
import threading
import time
from collections import OrderedDict
from typing import Any


class TTLCache:
    """Thread-safe bounded LRU cache with per-entry TTL expiration."""

    def __init__(self, max_entries: int = 256, ttl_seconds: int = 300) -> None:
        self.max_entries = max(1, max_entries)
        self.ttl_seconds = max(1, ttl_seconds)
        self._data: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    @staticmethod
    def make_key(*parts: Any) -> str:
        raw = "|".join(str(p) for p in parts)
        return hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()

    def get(self, key: str) -> Any | None:
        now = time.monotonic()
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                self.misses += 1
                return None
            expires_at, value = entry
            if now > expires_at:
                del self._data[key]
                self.misses += 1
                return None
            self._data.move_to_end(key)
            self.hits += 1
            return value

    def set(self, key: str, value: Any, ttl: int | None = None) -> None:
        expires_at = time.monotonic() + (ttl if ttl is not None else self.ttl_seconds)
        with self._lock:
            self._data[key] = (expires_at, value)
            self._data.move_to_end(key)
            while len(self._data) > self.max_entries:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "size": len(self._data),
                "hits": self.hits,
                "misses": self.misses,
            }


class CacheManager:
    """Central cache coordinator across response, prompt, document, embedding, and SQLite layers."""

    def __init__(self, max_entries: int = 256, ttl_seconds: int = 300) -> None:
        self.responses = TTLCache(max_entries=max_entries, ttl_seconds=ttl_seconds)
        self.prompts = TTLCache(max_entries=128, ttl_seconds=ttl_seconds * 2)
        self.documents = TTLCache(max_entries=128, ttl_seconds=ttl_seconds * 4)
        self.embeddings = TTLCache(max_entries=2048, ttl_seconds=3600)
        self.sqlite = TTLCache(max_entries=128, ttl_seconds=60)

    def invalidate_documents(self) -> None:
        self.documents.clear()
        self.responses.clear()

    def invalidate_sqlite(self) -> None:
        self.sqlite.clear()

    def clear_all(self) -> None:
        self.responses.clear()
        self.prompts.clear()
        self.documents.clear()
        self.embeddings.clear()
        self.sqlite.clear()

    def summary(self) -> dict[str, dict[str, int]]:
        return {
            "responses": self.responses.stats(),
            "prompts": self.prompts.stats(),
            "documents": self.documents.stats(),
            "embeddings": self.embeddings.stats(),
            "sqlite": self.sqlite.stats(),
        }
