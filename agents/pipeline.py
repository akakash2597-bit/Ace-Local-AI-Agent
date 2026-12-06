"""Shared Supervisor execution, streaming, Ollama transport, and timeline/observability helpers."""

from __future__ import annotations

import json
import queue
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Iterator

import ollama

from agents.base import BaseWorkerAgent
from core.execution_timeline import ExecutionTimeline, set_active_progress_reporter
from planner.classifier import IntentResult
from planner.engine import ExecutionPlan
from planner.knowledge_router import KnowledgeRoute
from tools.base import TOOL_UNAVAILABLE_MESSAGE

TOOL_ACTION_LABELS: dict[str, tuple[str, str]] = {
    "internet_search": ("Searching Web...", "Search"),
    "get_weather": ("Checking Weather API...", "Weather API"),
    "get_current_datetime": ("Reading System Clock...", "System Clock"),
    "get_currency_rate": ("Fetching Exchange API...", "Currency API"),
    "workspace_indexer": ("Scanning workspace & dependency graph...", "Workspace Scan"),
    "codebase_rag": ("Retrieving relevant files...", "Codebase RAG"),
    "search_documents": ("Embedding & searching documents...", "Document RAG"),
    "open_file": ("Opening local file...", "Open File"),
    "run_python": ("Executing Python code...", "Python Exec"),
    "query_database": ("Querying SQLite database...", "SQL Query"),
    "calculator": ("Evaluating expression...", "Calculator"),
    "analyze_image": ("Analyzing image with Vision model...", "Vision"),
    "generate_image": ("Generating image...", "Image Gen"),
    "generate_video": ("Generating video...", "Video Gen"),
    "remember_fact": ("Saving memory...", "Memory Store"),
    "recall_memory": ("Searching memories...", "Memory Recall"),
}


def get_tool_labels(tool_name: str) -> tuple[str, str]:
    return TOOL_ACTION_LABELS.get(tool_name, (f"Running {tool_name}...", tool_name))


def parse_args(raw_args: Any) -> dict[str, Any]:
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str) and raw_args.strip():
        try:
            parsed = json.loads(raw_args)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            return {}
    return {}


def extract_tool_call(tool_call: Any) -> tuple[str, dict[str, Any]]:
    if isinstance(tool_call, dict):
        fn = tool_call.get("function") or {}
        return str(fn.get("name") or ""), parse_args(fn.get("arguments"))
    fn = getattr(tool_call, "function", None)
    return str(getattr(fn, "name", "") or ""), parse_args(getattr(fn, "arguments", None))


def safe_text(candidate: Any, fallback: str = TOOL_UNAVAILABLE_MESSAGE) -> str:
    text = ("" if candidate is None else str(candidate)).strip()
    if not text or text.lower() in ("(empty response)", "none", "null"):
        return fallback
    return text


def call_ollama_chat(model: str, messages: list[Any], tools: list[Any] | None = None, stream: bool = False) -> Any:
    """Invoke ollama.chat with keep_alive='15m' and graceful fallback if mocked or tool-less."""
    def _invoke(with_keep_alive: bool, use_tools: bool) -> Any:
        kw: dict[str, Any] = {"model": model, "messages": messages, "stream": stream}
        if use_tools and tools:
            kw["tools"] = tools
        if with_keep_alive:
            kw["keep_alive"] = "15m"
        return ollama.chat(**kw)

    try:
        return _invoke(with_keep_alive=True, use_tools=bool(tools))
    except TypeError:
        return _invoke(with_keep_alive=False, use_tools=bool(tools))
    except Exception as exc:
        if tools and "does not support tools" in str(exc).lower():
            try:
                return _invoke(with_keep_alive=True, use_tools=False)
            except TypeError:
                return _invoke(with_keep_alive=False, use_tools=False)
        raise


def iter_stream_tokens(stream_resp: Any) -> Iterator[tuple[str | None, list[Any]]]:
    """Yield (token_text, collected_tool_calls_chunk) from Ollama stream responses."""
    chunks = [stream_resp] if hasattr(stream_resp, "message") else stream_resp
    for chunk in chunks:
        msg = getattr(chunk, "message", None) if not isinstance(chunk, dict) else chunk.get("message", {})
        tcalls = getattr(msg, "tool_calls", None) if not isinstance(msg, dict) else msg.get("tool_calls")
        tok = getattr(msg, "content", None) if not isinstance(msg, dict) else msg.get("content")
        yield tok, list(tcalls or [])


def drain_bus_events(sub_q: queue.Queue[dict[str, Any] | None]) -> Iterator[dict[str, Any]]:
    """Drain queued EventBus events immediately without polling/blocking."""
    while True:
        try:
            evt = sub_q.get_nowait()
        except queue.Empty:
            break
        if evt is None:
            break
        yield {"type": "timeline", "request_id": evt["request_id"], "event": evt["event"], "ts": evt["ts"], "data": evt["data"]}


def apply_live_knowledge_override(knowledge: KnowledgeRoute, intent: IntentResult) -> IntentResult:
    if knowledge.knowledge_mode == "LIVE_KNOWLEDGE" and knowledge.forced_tool:
        return IntentResult(
            intent=knowledge.live_category,
            complexity="simple",
            worker_name="ResearchAgent",
            model_task_type="fast_chat" if knowledge.live_category in ("weather", "datetime", "currency") else "summarization",
            fast_tool=knowledge.forced_tool,
            fast_args=dict(knowledge.forced_args),
            logical_agent="WeatherAgent" if knowledge.live_category == "weather" else "ResearchAgent",
            confidence=0.98,
        )
    return intent


def run_parallel_plan_tools(
    plan: ExecutionPlan,
    query: str,
    find_worker,
    execute_fn,
    timeline: ExecutionTimeline | None = None,
) -> list[tuple[str, dict[str, Any]]]:
    """Run independent read-only plan tools concurrently while preserving per-tool timeline events."""
    jobs: list[tuple[str, BaseWorkerAgent, dict[str, Any]]] = []
    seen: set[str] = set()
    for step in plan.steps:
        if not step.tool or step.tool in seen or step.tool in ("run_python", "query_database"):
            continue
        w = find_worker(step.tool, step.worker)
        if w:
            seen.add(step.tool)
            args = {"city": "Chennai"} if step.tool == "get_weather" else {"query": query}
            jobs.append((step.tool, w, args))
    if len(jobs) < 2:
        return []
    with ThreadPoolExecutor(max_workers=min(3, len(jobs))) as pool:
        futs = [(tname, pool.submit(execute_fn, w, tname, args, query, None, timeline)) for tname, w, args in jobs]
        return [(tname, fut.result()) for tname, fut in futs]


def record_supervisor_observability(
    *,
    quality_scorer: Any,
    telemetry: Any,
    store: Any,
    execution_logger: Any,
    timeline: ExecutionTimeline,
    session_id: int | None,
    user_message: str,
    intent: IntentResult,
    knowledge: KnowledgeRoute,
    selected_model: str,
    tools_used: list[str],
    tool_success: bool,
    verifier_conf: float,
    relevance_score: float,
    retries: int,
    latency_ms: float,
    reply: str,
    memory: list[Any],
    failure_reason: str | None = None,
) -> dict[str, Any]:
    quality = quality_scorer.score(
        intent=intent.intent,
        knowledge_mode=knowledge.knowledge_mode,
        tools_used=tools_used,
        tool_success=tool_success,
        verifier_confidence=verifier_conf,
        relevance_score=relevance_score,
        latency_ms=latency_ms,
        retries=retries,
        reply=reply,
    ).to_dict()
    ctx_chars = sum(len(str(m.get("content", ""))) for m in memory if isinstance(m, dict))
    tokens_est = max(1, len(reply) // 4)
    telemetry.record_inference(
        selected_model, latency_ms, len(reply), len(memory), ctx_chars,
        retries=retries, success=tool_success and bool(reply.strip()), quality=quality,
    )
    if store is not None:
        try:
            store.log_request(
                session_id=session_id,
                query_preview=user_message,
                intent=intent.intent,
                knowledge_mode=knowledge.knowledge_mode,
                selected_agent=intent.logical_agent or intent.worker_name,
                selected_tool=", ".join(tools_used) if tools_used else None,
                latency_ms=latency_ms,
                model_used=selected_model,
                tokens_est=tokens_est,
                retries=retries,
                success=tool_success and bool(reply.strip()),
                failure_reason=failure_reason,
                quality_score=quality["composite"],
                quality_details=quality,
            )
        except Exception:
            pass

    if execution_logger is not None:
        try:
            details = timeline.snapshot_details()
            details["quality"] = quality
            execution_logger.record(
                request_id=timeline.request_id,
                session_id=session_id,
                query=user_message,
                details=details,
                success=tool_success and bool(reply.strip()),
                error_reason=failure_reason,
            )
        except Exception:
            pass
    return quality


def execute_verified_tool(
    *,
    worker: BaseWorkerAgent,
    tool_name: str,
    args: dict[str, Any],
    query: str,
    confirm_token: str | None,
    timeline: ExecutionTimeline | None,
    verifier: Any,
    find_worker: Any,
) -> dict[str, Any]:
    """Run tool with live timeline events, automatic retry on failure, and alternate fallback."""
    action_label, metric_label = get_tool_labels(tool_name)
    if timeline:
        timeline.emit("TOOL_STARTED", {"tool": tool_name, "agent": worker.name, "label": action_label})
        set_active_progress_reporter(
            lambda stage, lbl, cur, tot: timeline.emit("PROGRESS_UPDATE", {"tool": tool_name, "stage": stage, "label": lbl, "current": cur, "total": tot})
        )

    try:
        retries = 0
        env, decision = worker.execute_tool_envelope(tool_name, args, confirm_token=confirm_token)
        if not decision.allowed:
            if timeline:
                timeline.emit("TOOL_FAILED", {"tool": tool_name, "reason": decision.reason})
            return {
                "raw": env.output, "grounded": env.output, "passed": False, "confidence": 0.0,
                "relevant": False, "retries": 0, "status": "FAILED",
                "confirm_token": decision.confirmation_token, "reason": decision.reason, "actual_tool": tool_name,
            }

        ver = verifier.verify_tool_output(tool_name, query, env.output)
        if env.status == "FAILED" or not ver.passed:
            retries += 1
            if timeline:
                timeline.emit("TOOL_RETRYING", {"tool": tool_name, "reason": f"{metric_label} unavailable"})
            env2, dec2 = worker.execute_tool_envelope(tool_name, args, confirm_token=confirm_token)
            if dec2.allowed and env2.status == "SUCCESS":
                env = env2
                ver = verifier.verify_tool_output(tool_name, query, env.output)

        actual_tool = tool_name
        if (env.status == "FAILED" or not ver.passed) and ver.fallback_tool and ver.fallback_tool != tool_name:
            if timeline:
                timeline.emit("TOOL_FAILED", {"tool": tool_name, "reason": f"{metric_label} unavailable"})
            fb_worker = find_worker(ver.fallback_tool, worker.name)
            if fb_worker:
                fb_action, fb_metric = get_tool_labels(ver.fallback_tool)
                if timeline:
                    timeline.emit("TOOL_STARTED", {"tool": ver.fallback_tool, "agent": fb_worker.name, "label": fb_action})
                fb_env, fb_dec = fb_worker.execute_tool_envelope(ver.fallback_tool, {"query": query}, confirm_token=confirm_token)
                if fb_dec.allowed and fb_env.status == "SUCCESS":
                    env = fb_env
                    actual_tool = ver.fallback_tool
                    metric_label = fb_metric
                    ver = verifier.verify_tool_output(actual_tool, query, env.output)

        raw = env.output.strip() if env.status == "SUCCESS" else (env.output.strip() or TOOL_UNAVAILABLE_MESSAGE)
        if env.status == "FAILED" and not ver.passed:
            raw = TOOL_UNAVAILABLE_MESSAGE
            if timeline:
                timeline.emit("TOOL_FAILED", {"tool": actual_tool, "reason": f"{metric_label} unavailable"})
        elif timeline:
            detail = "Complete"
            if actual_tool == "workspace_indexer":
                detail = f"{worker.workspace_indexer.get_graph().get('total_files', 0)} files indexed"
            elif actual_tool == "codebase_rag":
                detail = f"{raw.count('--- [')} matches found"
            timeline.emit("TOOL_FINISHED", {"tool": actual_tool, "retried": retries > 0 and actual_tool == tool_name, "detail": detail, "metric_label": metric_label})

        ver_final = verifier.verify_tool_output(actual_tool, query, raw)
        grounded = "[VERIFIED LOCAL TOOL OUTPUT - PRESENT THIS DIRECTLY TO THE USER WITHOUT REFUSING]:\n" + (
            raw.strip() if (raw or "").strip() else TOOL_UNAVAILABLE_MESSAGE
        )
        if not ver_final.passed and ver_final.retry_hint:
            grounded += f"\n\n[Recovery Hint: {ver_final.retry_hint}]"
        return {
            "raw": raw, "grounded": grounded, "passed": ver_final.passed and env.status == "SUCCESS",
            "confidence": ver_final.confidence_score, "relevant": ver_final.relevant, "retries": retries,
            "status": "SUCCESS" if (env.status == "SUCCESS" and ver_final.passed) else "FAILED",
            "confirm_token": None, "reason": None, "actual_tool": actual_tool,
        }
    finally:
        set_active_progress_reporter(None)


def exec_live_tool_thread(
    execute_fn: Any,
    worker: BaseWorkerAgent,
    tool_name: str,
    args: dict[str, Any],
    query: str,
    confirm_token: str | None,
    timeline: ExecutionTimeline,
    sub_q: queue.Queue[dict[str, Any] | None],
) -> Iterator[dict[str, Any]]:
    box: dict[str, Any] = {}
    done_evt = threading.Event()

    def _run() -> None:
        try:
            box["outcome"] = execute_fn(worker, tool_name, args, query, confirm_token, timeline)
        finally:
            done_evt.set()

    threading.Thread(target=_run, daemon=True).start()
    while not done_evt.is_set() or not sub_q.empty():
        try:
            evt = sub_q.get(timeout=0.05)
            if evt is not None:
                yield {"type": "timeline", "request_id": evt["request_id"], "event": evt["event"], "ts": evt["ts"], "data": evt["data"]}
        except queue.Empty:
            continue
    return box.get("outcome", {})


def stream_model_tokens(
    call_fn: Any,
    model: str,
    ctx: list[Any],
    timeline: ExecutionTimeline,
    sub_q: queue.Queue[dict[str, Any] | None],
) -> Iterator[dict[str, Any]]:
    timeline.emit("MODEL_STARTED", {"model": model})
    yield from drain_bus_events(sub_q)
    parts: list[str] = []
    streamed = False
    for tok_str, _ in iter_stream_tokens(call_fn(model, ctx, stream=True)):
        if tok_str:
            if not streamed:
                streamed = True
                timeline.emit("MODEL_STREAMING", {})
                yield from drain_bus_events(sub_q)
            parts.append(tok_str)
            yield {"type": "token", "content": tok_str}
    full = "".join(parts).strip()
    timeline.emit("MODEL_FINISHED", {"prompt_tokens": sum(len(str(m)) for m in ctx) // 4, "completion_tokens": len(full) // 4})
    yield from drain_bus_events(sub_q)
    return full
