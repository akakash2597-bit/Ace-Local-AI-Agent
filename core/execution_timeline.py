"""Execution Timeline engine tracking real step durations, multi-tool runs, retries, and details."""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

from core.event_bus import EventBus


_THREAD_LOCAL = threading.local()


def set_active_progress_reporter(fn: Any) -> None:
    _THREAD_LOCAL.progress_reporter = fn


def report_real_progress(stage: str, label: str, current: int, total: int) -> None:
    """Emit real progress percentages (only when genuine bounded counts exist)."""
    fn = getattr(_THREAD_LOCAL, "progress_reporter", None)
    if callable(fn):
        try:
            fn(stage, label, int(current), max(1, int(total)))
        except Exception:
            pass


@dataclass
class TimelineStep:
    step_id: str
    event: str
    label: str
    status: str = "working"  # working | running | success | warning | failed | completed
    icon: str = "⏳"
    detail: str = ""
    agent: str = ""
    tool: str = ""
    started_at: float = field(default_factory=time.perf_counter)
    finished_at: float | None = None
    duration_ms: float = 0.0
    progress_current: int | None = None
    progress_total: int | None = None
    progress_percent: int | None = None

    def complete(self, status: str = "success", icon: str = "✅", detail: str | None = None) -> None:
        self.finished_at = time.perf_counter()
        self.duration_ms = round((self.finished_at - self.started_at) * 1000.0, 2)
        self.status = status
        self.icon = icon
        if detail is not None:
            self.detail = detail

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ExecutionTimeline:
    """Per-request timeline state machine built purely from actual backend events."""

    def __init__(self, event_bus: EventBus, query: str, request_id: str | None = None) -> None:
        self.request_id = request_id or f"req_{uuid.uuid4().hex[:10]}"
        self.event_bus = event_bus
        self.query = query
        self.t0 = time.perf_counter()
        self._lock = threading.Lock()
        self.steps: list[TimelineStep] = []
        self._active_by_key: dict[str, TimelineStep] = {}
        self.tool_latencies: dict[str, float] = {}
        self.supervisor_decisions: list[str] = []
        self.metadata: dict[str, Any] = {
            "request_id": self.request_id,
            "intent": "",
            "knowledge_mode": "",
            "planner": {"skipped": True, "steps": []},
            "selected_agent": "",
            "tools_used": [],
            "model_used": "",
            "retries": 0,
            "total_duration_ms": 0.0,
            "step_durations": {},
            "confidence_score": 0.0,
            "verification_result": "",
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "token_count": 0,
            "memory_retrieval_count": 0,
            "embedding_cache_hits": 0,
            "agent_graph": [],
            "execution_tree": [],
            "supervisor_decisions": self.supervisor_decisions,
            "tool_latencies": self.tool_latencies,
        }

    def emit(self, event_type: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = dict(data or {})
        step_snapshot: dict[str, Any] | None = None

        with self._lock:
            now = time.perf_counter()
            if event_type == "REQUEST_RECEIVED":
                st = TimelineStep("understand", event_type, "Understanding your request...", "working", "⏳", started_at=now)
                self.steps.append(st)
                self._active_by_key["understand"] = st
                step_snapshot = st.to_dict()

            elif event_type == "INTENT_CLASSIFIED":
                st = self._active_by_key.get("understand")
                intent_lbl = str(payload.get("label") or payload.get("intent") or "Detected")
                self.metadata["intent"] = payload.get("intent", "")
                self.metadata["knowledge_mode"] = payload.get("knowledge_mode", "STATIC_KNOWLEDGE")
                self.supervisor_decisions.append(f"Intent={self.metadata['intent']} ({self.metadata['knowledge_mode']})")
                if st:
                    st.complete("success", "✅", f"Intent detected: {intent_lbl}")
                    self.metadata["step_durations"]["Intent Classification"] = st.duration_ms
                    step_snapshot = st.to_dict()
                else:
                    s2 = TimelineStep("understand", event_type, f"Intent detected: {intent_lbl}", "success", "✅")
                    s2.finished_at = now
                    self.steps.append(s2)
                    step_snapshot = s2.to_dict()

            elif event_type == "PLAN_CREATED":
                skipped = bool(payload.get("skipped", True))
                self.metadata["planner"] = payload.get("plan", {"skipped": skipped, "steps": []})
                self.supervisor_decisions.append("Plan skipped (fast-path)" if skipped else f"Plan generated ({len(self.metadata['planner'].get('steps', []))} steps)")
                if not skipped:
                    st = TimelineStep("plan", event_type, "Planning execution...", "success", "✅", detail="Plan generated", started_at=now)
                    st.complete("success", "✅", f"Plan generated ({len(self.metadata['planner'].get('steps', []))} steps)")
                    self.metadata["step_durations"]["Planning"] = st.duration_ms
                    self.steps.append(st)
                    step_snapshot = st.to_dict()

            elif event_type == "AGENT_SELECTED":
                agent = str(payload.get("agent") or "ResearchAgent")
                model = str(payload.get("model") or "ace:latest")
                self.metadata["selected_agent"] = agent
                self.metadata["model_used"] = model
                self.metadata["agent_graph"].append({"from": "Supervisor", "to": agent, "model": model})
                self.supervisor_decisions.append(f"Selected {agent} ({model})")
                st = TimelineStep("agent", event_type, f"Selected Agent: {agent}", "success", "🤖", detail=model, agent=agent, started_at=now)
                st.complete("success", "✅", f"{agent} ({model})")
                self.steps.append(st)
                step_snapshot = st.to_dict()

            elif event_type == "TOOL_STARTED":
                tool = str(payload.get("tool") or "tool")
                agent = str(payload.get("agent") or self.metadata["selected_agent"])
                label = str(payload.get("label") or f"Running {tool}...")
                key = f"tool:{tool}:{payload.get('call_id', len(self.steps))}"
                st = TimelineStep(key, event_type, label, "running", "⚡", agent=agent, tool=tool, started_at=now)
                self.steps.append(st)
                self._active_by_key[f"tool:{tool}"] = st
                self.metadata["agent_graph"].append({"from": agent, "to": tool})
                step_snapshot = st.to_dict()

            elif event_type == "PROGRESS_UPDATE":
                tool = str(payload.get("tool") or "")
                stage = str(payload.get("stage") or "progress")
                label = str(payload.get("label") or stage)
                cur = int(payload.get("current", 0))
                tot = max(1, int(payload.get("total", 1)))
                pct = max(0, min(100, int(round((cur / tot) * 100))))
                target = self._active_by_key.get(f"tool:{tool}") or self._active_by_key.get(f"progress:{stage}")
                if not target:
                    target = TimelineStep(f"progress:{stage}", event_type, label, "running", "⚡", tool=tool, started_at=now)
                    self.steps.append(target)
                    self._active_by_key[f"progress:{stage}"] = target
                target.progress_current = cur
                target.progress_total = tot
                target.progress_percent = pct
                target.detail = f"{label} ({cur}/{tot} • {pct}%)"
                if cur >= tot:
                    target.complete("success", "✅", target.detail)
                step_snapshot = target.to_dict()

            elif event_type == "TOOL_RETRYING":
                tool = str(payload.get("tool") or "tool")
                reason = str(payload.get("reason") or f"{tool} unavailable")
                self.metadata["retries"] = int(self.metadata["retries"]) + 1
                self.supervisor_decisions.append(f"Retrying {tool}: {reason}")
                prev = self._active_by_key.get(f"tool:{tool}")
                if prev:
                    prev.complete("warning", "⚠", f"{reason} — Retrying...")
                st = TimelineStep(f"retry:{tool}:{len(self.steps)}", event_type, f"Retrying {tool}...", "warning", "⚠", detail=reason, tool=tool, started_at=now)
                self.steps.append(st)
                self._active_by_key[f"retry:{tool}"] = st
                step_snapshot = st.to_dict()

            elif event_type == "TOOL_FINISHED":
                tool = str(payload.get("tool") or "tool")
                detail = str(payload.get("detail") or "Complete")
                is_retry = bool(payload.get("retried", False))
                st = self._active_by_key.pop(f"retry:{tool}", None) or self._active_by_key.pop(f"tool:{tool}", None)
                if st:
                    st.complete("success", "✅", "Retry successful" if is_retry else detail)
                    self.tool_latencies[tool] = st.duration_ms
                    self.metadata["step_durations"][payload.get("metric_label") or tool] = st.duration_ms
                    step_snapshot = st.to_dict()
                if tool not in self.metadata["tools_used"]:
                    self.metadata["tools_used"].append(tool)

            elif event_type == "TOOL_FAILED":
                tool = str(payload.get("tool") or "tool")
                reason = str(payload.get("reason") or f"{tool} unavailable")
                st = self._active_by_key.pop(f"retry:{tool}", None) or self._active_by_key.pop(f"tool:{tool}", None)
                if st:
                    st.complete("failed", "❌", reason)
                    self.tool_latencies[tool] = st.duration_ms
                    step_snapshot = st.to_dict()
                else:
                    s2 = TimelineStep(f"fail:{tool}", event_type, reason, "failed", "❌", detail=reason, tool=tool, started_at=now)
                    s2.complete("failed", "❌", reason)
                    self.steps.append(s2)
                    step_snapshot = s2.to_dict()

            elif event_type == "MODEL_STARTED":
                model = str(payload.get("model") or self.metadata["model_used"] or "ace:latest")
                self.metadata["model_used"] = model
                st = TimelineStep("llm", event_type, "Generating answer...", "running", "🧠", detail=f"Model: {model}", started_at=now)
                self.steps.append(st)
                self._active_by_key["llm"] = st
                step_snapshot = st.to_dict()

            elif event_type == "MODEL_STREAMING":
                st = self._active_by_key.get("llm")
                if st:
                    st.status = "running"
                    st.icon = "⚡"
                    st.detail = f"Streaming from {self.metadata['model_used']}"
                    step_snapshot = st.to_dict()

            elif event_type == "MODEL_FINISHED":
                st = self._active_by_key.pop("llm", None)
                ptok = int(payload.get("prompt_tokens", 0))
                ctok = int(payload.get("completion_tokens", 0))
                self.metadata["prompt_tokens"] = ptok
                self.metadata["completion_tokens"] = ctok
                self.metadata["token_count"] = ptok + ctok
                if st:
                    st.complete("success", "✅", f"Complete ({st.duration_ms:.0f} ms)")
                    self.metadata["step_durations"]["LLM"] = st.duration_ms
                    step_snapshot = st.to_dict()

            elif event_type == "VERIFICATION_STARTED":
                st = TimelineStep("verify", event_type, "Verifying response & grounding...", "working", "⏳", started_at=now)
                self.steps.append(st)
                self._active_by_key["verify"] = st
                step_snapshot = st.to_dict()

            elif event_type == "VERIFICATION_FINISHED":
                passed = bool(payload.get("passed", True))
                conf = float(payload.get("confidence_score", 0.9))
                reason = str(payload.get("reason") or ("Verified" if passed else "Low confidence"))
                self.metadata["confidence_score"] = round(conf, 3)
                self.metadata["verification_result"] = reason
                self.metadata["memory_retrieval_count"] = int(payload.get("memory_retrieval_count", 0))
                self.metadata["embedding_cache_hits"] = int(payload.get("embedding_cache_hits", 0))
                st = self._active_by_key.pop("verify", None)
                if st:
                    st.complete("success" if passed else "warning", "✅" if passed else "⚠", f"{reason} (score: {conf:.2f})")
                    self.metadata["step_durations"]["Verification"] = st.duration_ms
                    step_snapshot = st.to_dict()

            elif event_type == "RESPONSE_COMPLETE":
                total_ms = round((now - self.t0) * 1000.0, 2)
                self.metadata["total_duration_ms"] = total_ms
                self.metadata["execution_tree"] = [s.to_dict() for s in self.steps]
                st = TimelineStep("done", event_type, f"Complete in {total_ms / 1000.0:.2f}s", "completed", "🎉", detail=f"{total_ms:.0f} ms total", started_at=now)
                st.complete("completed", "🎉", f"{total_ms / 1000.0:.2f} seconds")
                self.steps.append(st)
                step_snapshot = st.to_dict()

        return self.event_bus.publish(
            self.request_id,
            event_type,
            {**payload, "step": step_snapshot},
        )

    def snapshot_details(self) -> dict[str, Any]:
        with self._lock:
            out = dict(self.metadata)
            out["steps"] = [s.to_dict() for s in self.steps]
            out["execution_tree"] = list(out["steps"])
            out["total_duration_ms"] = out["total_duration_ms"] or round((time.perf_counter() - self.t0) * 1000.0, 2)
            return out
