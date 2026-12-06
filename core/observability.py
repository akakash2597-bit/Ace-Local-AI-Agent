"""System observability and runtime telemetry collector for Ace AI OS."""

from __future__ import annotations

import os
import threading
import time
from typing import Any

import psutil


class TelemetryCollector:
    """Collects live hardware, model latency, tokens/sec, agent, and queue metrics."""

    def __init__(self, boot_start_monotonic: float) -> None:
        self.boot_start = boot_start_monotonic
        self.startup_duration_ms: float = 0.0
        self._process = psutil.Process(os.getpid())
        self._lock = threading.Lock()
        self._active_model: str = "ace:latest"
        self._current_agent: str = "idle"
        self._current_task: str = "idle"
        self._current_tools: list[str] = []
        self._last_latency_ms: float = 0.0
        self._last_tokens_per_sec: float = 0.0
        self._avg_latency_ms: float = 0.0
        self._request_count: int = 0
        self._failure_count: int = 0
        self._retry_total: int = 0
        self._avg_quality_score: float = 0.0
        self._last_quality: dict[str, Any] = {}
        self._conversation_size: int = 0
        self._context_tokens_est: int = 0

    def mark_startup_complete(self) -> float:
        self.startup_duration_ms = round((time.perf_counter() - self.boot_start) * 1000.0, 2)
        return self.startup_duration_ms

    def set_activity(
        self,
        agent: str = "idle",
        task: str = "idle",
        tools: list[str] | None = None,
        model: str | None = None,
    ) -> None:
        with self._lock:
            self._current_agent = agent
            self._current_task = task
            self._current_tools = list(tools or [])
            if model:
                self._active_model = model

    def record_inference(
        self,
        model: str,
        latency_ms: float,
        output_chars: int,
        conversation_size: int,
        context_chars: int,
        retries: int = 0,
        success: bool = True,
        quality: dict[str, Any] | None = None,
    ) -> None:
        est_tokens = max(1.0, output_chars / 4.0)
        tps = est_tokens / max(0.001, latency_ms / 1000.0)
        q_composite = float((quality or {}).get("composite", 0.0))
        with self._lock:
            self._active_model = model
            self._last_latency_ms = round(latency_ms, 2)
            self._last_tokens_per_sec = round(tps, 2)
            self._request_count += 1
            if not success:
                self._failure_count += 1
            self._retry_total += max(0, int(retries))
            n = self._request_count
            self._avg_latency_ms = round(
                ((self._avg_latency_ms * (n - 1)) + latency_ms) / n, 2
            )
            if quality:
                self._avg_quality_score = round(
                    ((self._avg_quality_score * (n - 1)) + q_composite) / n, 2
                )
                self._last_quality = dict(quality)
            self._conversation_size = conversation_size
            self._context_tokens_est = int(context_chars / 4)

    def snapshot(self, queue_length: int = 0, cache_stats: dict[str, Any] | None = None) -> dict[str, Any]:
        vm = psutil.virtual_memory()
        proc_mem_mb = round(self._process.memory_info().rss / (1024 * 1024), 1)
        cpu_pct = psutil.cpu_percent(interval=None)
        with self._lock:
            failure_rate = round((self._failure_count / self._request_count) * 100.0, 2) if self._request_count else 0.0
            return {
                "ram_used_gb": round(vm.used / (1024 ** 3), 2),
                "ram_total_gb": round(vm.total / (1024 ** 3), 2),
                "ram_percent": vm.percent,
                "process_rss_mb": proc_mem_mb,
                "cpu_percent": cpu_pct,
                "startup_ms": self.startup_duration_ms,
                "active_model": self._active_model,
                "inference_speed_tps": self._last_tokens_per_sec,
                "model_latency_ms": self._last_latency_ms,
                "avg_latency_ms": self._avg_latency_ms,
                "current_agent": self._current_agent,
                "current_task": self._current_task,
                "current_tools": list(self._current_tools),
                "queue_length": queue_length,
                "conversation_size": self._conversation_size,
                "context_size_tokens": self._context_tokens_est,
                "requests_served": self._request_count,
                "failure_count": self._failure_count,
                "failure_rate_percent": failure_rate,
                "retry_total": self._retry_total,
                "avg_quality_score": self._avg_quality_score,
                "last_quality": dict(self._last_quality),
                "caches": cache_stats or {},
            }
