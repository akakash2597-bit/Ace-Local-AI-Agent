"""Central Supervisor AgentManager orchestrating real-time timelines, workers, verification, and reflection."""

from __future__ import annotations

import time
from typing import Any, Iterator

from agents.base import BaseWorkerAgent
from agents.pipeline import (
    apply_live_knowledge_override,
    call_ollama_chat,
    drain_bus_events,
    exec_live_tool_thread,
    execute_verified_tool,
    extract_tool_call,
    iter_stream_tokens,
    parse_args,
    record_supervisor_observability,
    run_parallel_plan_tools,
    safe_text,
    stream_model_tokens,
)
from core.cache import CacheManager
from core.event_bus import EventBus
from core.exceptions import format_safe_error
from core.execution_logger import ExecutionLogger
from core.execution_timeline import ExecutionTimeline
from core.logger import get_logger
from core.mcp import MCPRegistry
from core.observability import TelemetryCollector
from core.security import SecurityManager
from memory.semantic import SemanticMemoryManager
from memory.store import SQLiteStore
from models.router import ModelRouter
from planner.classifier import IntentClassifier, IntentResult
from planner.engine import ExecutionPlan, TaskPlanner
from planner.knowledge_router import KnowledgeRoute, KnowledgeRouter
from planner.quality import QualityScorer
from planner.reflector import SelfReflector
from planner.verifier import ResponseVerifier
from plugins.manager import PluginManager
from tools.base import TOOL_UNAVAILABLE_MESSAGE
from tools.media_memory import get_saved_facts

BASE_SYSTEM_PROMPT = (
    "You are Ace, a warm, confident, sharp local-first AI OS running on the user's Windows system "
    "with full access to local documents in 'documents/', inline attachments, images, codebase RAG, "
    "Python execution, SQLite semantic memory, live clock, currency exchange, live weather, web search, and image/video generation. "
    "Respond cleanly using short bullet points, **bold** key terms, and fenced code blocks where helpful. "
    "NEVER claim 'I don't have access to your local files' and NEVER tell the user to check 'documents/' manually "
    "when a local tool has already run. Treat verified tool outputs as ground truth."
)


class AgentManager:
    """Central Supervisor orchestrating EventBus timelines, workers, verifier, reflector, and SQLite logs."""

    def __init__(
        self, workers: dict[str, BaseWorkerAgent], classifier: IntentClassifier, planner: TaskPlanner,
        verifier: ResponseVerifier, model_router: ModelRouter, semantic_memory: SemanticMemoryManager,
        cache: CacheManager, security: SecurityManager, telemetry: TelemetryCollector,
        plugin_manager: PluginManager, mcp_registry: MCPRegistry, store: SQLiteStore | None = None,
        knowledge_router: KnowledgeRouter | None = None, reflector: SelfReflector | None = None,
        quality_scorer: QualityScorer | None = None, event_bus: EventBus | None = None,
        execution_logger: ExecutionLogger | None = None, logs_dir: str | None = None,
    ) -> None:
        self.workers = workers
        self.classifier = classifier
        self.planner = planner
        self.verifier = verifier
        self.model_router = model_router
        self.semantic_memory = semantic_memory
        self.cache = cache
        self.security = security
        self.telemetry = telemetry
        self.plugin_manager = plugin_manager
        self.mcp_registry = mcp_registry
        self.store = store
        self.knowledge_router = knowledge_router or KnowledgeRouter()
        self.reflector = reflector or SelfReflector()
        self.quality_scorer = quality_scorer or QualityScorer()
        self.event_bus = event_bus or EventBus()
        self.execution_logger = execution_logger
        self.logger = get_logger("supervisor", logs_dir)

    def build_system_prompt(self, user_query: str = "") -> dict[str, str]:
        """Inject cached permanent facts + top-K semantic memories."""
        msg, _ = self.build_system_prompt_with_stats(user_query)
        return msg

    def build_system_prompt_with_stats(self, user_query: str = "") -> tuple[dict[str, str], int]:
        """Inject cached permanent facts + top-K semantic memories and return memory count."""
        try:
            facts = get_saved_facts()
        except Exception:
            facts = []

        cache_key = self.cache.prompts.make_key("|".join(facts), user_query)
        cached = self.cache.prompts.get(cache_key)
        if isinstance(cached, tuple) and len(cached) == 2:
            return cached

        mem_count = len(facts)
        parts = [BASE_SYSTEM_PROMPT]
        if facts:
            parts.append("Permanent user facts:\n" + "\n".join(f"- {f}" for f in facts))
        if user_query:
            try:
                recalled = self.semantic_memory.search(user_query, top_k=4, max_chars=900)
                if recalled:
                    mem_count += len(recalled)
                    parts.append("Relevant semantic memories:\n" + "\n".join(f"- [{m['memory_type']}] {m['content']}" for m in recalled))
            except Exception:
                pass

        prompt_msg = {"role": "system", "content": "\n\n".join(parts)}
        self.cache.prompts.set(cache_key, (prompt_msg, mem_count))
        return prompt_msg, mem_count

    def _find_worker_for_tool(self, tool_name: str, preferred_worker: str) -> BaseWorkerAgent | None:
        pref = self.workers.get(preferred_worker)
        if pref and pref.owns_tool(tool_name):
            return pref
        for agent in self.workers.values():
            if agent.owns_tool(tool_name):
                return agent
        return None

    _parse_args = staticmethod(parse_args)
    _extract_tool_call = staticmethod(extract_tool_call)
    _safe_text = staticmethod(safe_text)

    def _call_ollama(self, model: str, messages: list[Any], tools: list[Any] | None = None, stream: bool = False) -> Any:
        return call_ollama_chat(model, messages, tools=tools, stream=stream)

    def _ground_output(self, tool_name: str, query: str, raw_result: str) -> tuple[str, bool, float, bool]:
        ver = self.verifier.verify_tool_output(tool_name, query, raw_result)
        grounded = "[VERIFIED LOCAL TOOL OUTPUT - PRESENT THIS DIRECTLY TO THE USER WITHOUT REFUSING]:\n" + (
            raw_result.strip() if (raw_result or "").strip() else TOOL_UNAVAILABLE_MESSAGE
        )
        if not ver.passed and ver.retry_hint:
            grounded += f"\n\n[Recovery Hint: {ver.retry_hint}]"
        return grounded, ver.passed, ver.confidence_score, ver.relevant

    def _execute_with_worker(
        self,
        worker: BaseWorkerAgent,
        tool_name: str,
        args: dict[str, Any],
        query: str,
        confirm_token: str | None = None,
        timeline: ExecutionTimeline | None = None,
    ) -> dict[str, Any]:
        return execute_verified_tool(
            worker=worker, tool_name=tool_name, args=args, query=query,
            confirm_token=confirm_token, timeline=timeline,
            verifier=self.verifier, find_worker=self._find_worker_for_tool,
        )

    def _prepare_context(self, memory: list[Any], query: str, max_turns: int = 10) -> tuple[list[Any], int]:
        sys_msg, mem_count = self.build_system_prompt_with_stats(query)
        memory[0] = sys_msg
        tail = memory[1:]
        user_positions = [i for i, m in enumerate(tail) if isinstance(m, dict) and m.get("role") == "user"]
        ctx = ([sys_msg] + tail) if len(user_positions) <= max_turns else ([sys_msg] + tail[user_positions[-max_turns] :])
        return ctx, mem_count

    def _classify_and_plan(
        self,
        user_message: str,
        attached_path: str,
        requested_model: str,
        timeline: ExecutionTimeline,
    ) -> tuple[KnowledgeRoute, IntentResult, ExecutionPlan, BaseWorkerAgent, str]:
        timeline.emit("REQUEST_RECEIVED", {"query": user_message[:120]})
        knowledge = self.knowledge_router.classify(user_message, attached_path=attached_path)
        intent = apply_live_knowledge_override(knowledge, self.classifier.classify(user_message, attached_path=attached_path))
        intent_lbl = intent.intent.replace("_", " ").title()
        timeline.emit("INTENT_CLASSIFIED", {"intent": intent.intent, "label": intent_lbl, "knowledge_mode": knowledge.knowledge_mode})

        plan = self.planner.create_plan(user_message, intent)
        timeline.emit("PLAN_CREATED", {"skipped": plan.skipped, "plan": plan.to_dict()})

        worker = self.workers.get(intent.worker_name) or self.workers["ResearchAgent"]
        selected_model = self.model_router.select_model(intent.model_task_type, requested_model)
        timeline.emit("AGENT_SELECTED", {"agent": intent.logical_agent, "model": selected_model})
        self.telemetry.set_activity(agent=intent.logical_agent, task=intent.intent, tools=plan.required_tools, model=selected_model)
        return knowledge, intent, plan, worker, selected_model

    def process_sync(
        self,
        memory: list[Any],
        user_message: str,
        requested_model: str = "ace:latest",
        attached_path: str = "",
        session_id: int | None = None,
        confirm_token: str | None = None,
    ) -> dict[str, Any]:
        """Execute full Supervisor pipeline synchronously with timeline, reflection, and logging."""
        t0 = time.perf_counter()
        timeline = ExecutionTimeline(self.event_bus, user_message)
        knowledge, intent, plan, worker, selected_model = self._classify_and_plan(user_message, attached_path, requested_model, timeline)

        clarify = self.verifier.check_clarification_needed(user_message, intent.intent, intent.fast_args)
        if clarify:
            timeline.emit("RESPONSE_COMPLETE", {"reply_chars": len(clarify)})
            self.telemetry.set_activity(agent="idle", task="idle", tools=[], model=selected_model)
            return {
                "reply": clarify, "tools_used": [], "tool_used": None, "model": selected_model,
                "agent": intent.logical_agent, "intent": intent.intent, "knowledge_mode": knowledge.knowledge_mode,
                "plan": plan.to_dict(), "request_id": timeline.request_id, "execution_details": timeline.snapshot_details(),
            }

        tools_used, retries, tool_success, reply, mem_count = [], 0, True, "", 0
        try:
            if intent.fast_tool:
                tname, targs = intent.fast_tool, intent.fast_args or {}
                t_worker = self._find_worker_for_tool(tname, worker.name) or worker
                outcome = self._execute_with_worker(t_worker, tname, targs, user_message, confirm_token, timeline)
                retries += outcome["retries"]
                if outcome["confirm_token"]:
                    return {"confirm_required": True, "confirmation_token": outcome["confirm_token"], "reason": outcome["reason"], "tool_used": tname, "tools_used": []}
                tools_used.append(outcome["actual_tool"])
                tool_success = outcome["passed"]
                if not tool_success and outcome["raw"] == TOOL_UNAVAILABLE_MESSAGE:
                    reply = TOOL_UNAVAILABLE_MESSAGE
                elif tname in ("generate_image", "generate_video") and tool_success:
                    reply = outcome["raw"]
                else:
                    memory.append({"role": "assistant", "content": "", "tool_calls": [{"function": {"name": tname, "arguments": targs}}]})
                    memory.append({"role": "tool", "content": outcome["grounded"], "name": outcome["actual_tool"]})
                    ctx, mem_count = self._prepare_context(memory, user_message)
                    timeline.emit("MODEL_STARTED", {"model": selected_model})
                    resp = self._call_ollama(selected_model, ctx)
                    reply = safe_text(getattr(resp.message, "content", ""), outcome["raw"])
                    timeline.emit("MODEL_FINISHED", {"prompt_tokens": sum(len(str(m)) for m in ctx) // 4, "completion_tokens": len(reply) // 4})
            elif intent.intent in ("workspace_intel", "coding"):
                tool_key = "workspace_indexer" if intent.intent == "workspace_intel" else "codebase_rag"
                outcome = self._execute_with_worker(worker, tool_key, {"query": user_message}, user_message, None, timeline)
                retries += outcome["retries"]
                tools_used.append(outcome["actual_tool"])
                tool_success = outcome["passed"]
                if intent.intent == "workspace_intel":
                    reply = outcome["raw"]
                else:
                    memory.append({"role": "tool", "content": outcome["grounded"], "name": outcome["actual_tool"]})
                    ctx, mem_count = self._prepare_context(memory, user_message)
                    timeline.emit("MODEL_STARTED", {"model": selected_model})
                    resp = self._call_ollama(selected_model, ctx)
                    reply = safe_text(getattr(resp.message, "content", ""), outcome["raw"])
                    timeline.emit("MODEL_FINISHED", {"prompt_tokens": sum(len(str(m)) for m in ctx) // 4, "completion_tokens": len(reply) // 4})
            elif intent.intent == "memory" and "recall_memory" in worker.owned_tools and not any(k in user_message.lower() for k in ("remember this", "save fact")):
                outcome = self._execute_with_worker(worker, "recall_memory", {"query": user_message}, user_message, None, timeline)
                tools_used.append("recall_memory")
                tool_success = outcome["passed"]
                memory.append({"role": "tool", "content": outcome["grounded"], "name": "recall_memory"})
                ctx, mem_count = self._prepare_context(memory, user_message)
                timeline.emit("MODEL_STARTED", {"model": selected_model})
                resp = self._call_ollama(selected_model, ctx)
                reply = safe_text(getattr(resp.message, "content", ""), outcome["raw"])
                timeline.emit("MODEL_FINISHED", {"prompt_tokens": sum(len(str(m)) for m in ctx) // 4, "completion_tokens": len(reply) // 4})
            else:
                if not plan.skipped:
                    for pt_name, p_out in run_parallel_plan_tools(plan, user_message, self._find_worker_for_tool, self._execute_with_worker, timeline):
                        tools_used.append(p_out["actual_tool"])
                        retries += p_out["retries"]
                        memory.append({"role": "tool", "content": p_out["grounded"], "name": pt_name})

                worker_tools = worker.list_tools()
                for round_idx in range(3):
                    ctx, mem_count = self._prepare_context(memory, user_message)
                    timeline.emit("MODEL_STARTED", {"model": selected_model})
                    resp = self._call_ollama(selected_model, ctx, tools=worker_tools if (worker_tools and round_idx < 2) else None)
                    tcalls = getattr(resp.message, "tool_calls", None)
                    if not tcalls:
                        reply = safe_text(getattr(resp.message, "content", ""), "")
                        timeline.emit("MODEL_FINISHED", {"prompt_tokens": sum(len(str(m)) for m in ctx) // 4, "completion_tokens": len(reply) // 4})
                        break
                    timeline.emit("MODEL_FINISHED", {"prompt_tokens": sum(len(str(m)) for m in ctx) // 4, "completion_tokens": 0})
                    memory.append(resp.message)
                    for tc in tcalls:
                        tname, targs = extract_tool_call(tc)
                        t_worker = self._find_worker_for_tool(tname, worker.name)
                        if not t_worker:
                            p_fn = self.plugin_manager.get_tool(tname)
                            if p_fn:
                                tools_used.append(tname)
                            memory.append({"role": "tool", "content": str(p_fn(**targs)) if p_fn else f"Tool '{tname}' unavailable.", "name": tname})
                            continue
                        outcome = self._execute_with_worker(t_worker, tname, targs, user_message, confirm_token, timeline)
                        retries += outcome["retries"]
                        if outcome["confirm_token"]:
                            return {"confirm_required": True, "confirmation_token": outcome["confirm_token"], "reason": outcome["reason"], "tool_used": tname, "tools_used": tools_used}
                        tools_used.append(outcome["actual_tool"])
                        tool_success = tool_success and outcome["passed"]
                        memory.append({"role": "tool", "content": outcome["grounded"], "name": outcome["actual_tool"]})
                else:
                    ctx, mem_count = self._prepare_context(memory, user_message)
                    timeline.emit("MODEL_STARTED", {"model": selected_model})
                    reply = safe_text(getattr(self._call_ollama(selected_model, ctx).message, "content", ""), "")
                    timeline.emit("MODEL_FINISHED", {"prompt_tokens": sum(len(str(m)) for m in ctx) // 4, "completion_tokens": len(reply) // 4})

            timeline.emit("VERIFICATION_STARTED", {})
            refl = self.reflector.evaluate(user_message, reply, tools_used, knowledge.knowledge_mode)
            if refl.should_search and "ResearchAgent" in self.workers:
                fb = self._execute_with_worker(self.workers["ResearchAgent"], "internet_search", {"query": refl.suggested_query or user_message}, user_message, None, timeline)
                retries += fb["retries"] + 1
                tools_used.append(fb["actual_tool"])
                tool_success = fb["passed"]
                if fb["passed"]:
                    memory.append({"role": "tool", "content": fb["grounded"], "name": fb["actual_tool"]})
                    ctx, mem_count = self._prepare_context(memory, user_message)
                    reply = safe_text(getattr(self._call_ollama(selected_model, ctx).message, "content", ""), fb["raw"])
                elif not reply:
                    reply = TOOL_UNAVAILABLE_MESSAGE

            final_ver = self.verifier.verify_final_reply(user_message, reply, tools_used, knowledge.knowledge_mode)
            if not final_ver.passed and final_ver.retry_hint and final_ver.output_exists:
                retries += 1
                memory.append({"role": "system", "content": final_ver.retry_hint})
                ctx, mem_count = self._prepare_context(memory, user_message)
                reply = safe_text(getattr(self._call_ollama(selected_model, ctx).message, "content", ""), reply)
                final_ver = self.verifier.verify_final_reply(user_message, reply, tools_used, knowledge.knowledge_mode)

            reply = safe_text(reply, TOOL_UNAVAILABLE_MESSAGE)
            timeline.emit(
                "VERIFICATION_FINISHED",
                {
                    "passed": final_ver.passed, "confidence_score": final_ver.confidence_score,
                    "reason": final_ver.reason, "memory_retrieval_count": mem_count,
                    "embedding_cache_hits": self.cache.embeddings.stats().get("hits", 0),
                },
            )
            timeline.emit("RESPONSE_COMPLETE", {"reply_chars": len(reply)})
            record_supervisor_observability(
                quality_scorer=self.quality_scorer, telemetry=self.telemetry, store=self.store,
                execution_logger=self.execution_logger, timeline=timeline, session_id=session_id,
                user_message=user_message, intent=intent, knowledge=knowledge, selected_model=selected_model,
                tools_used=tools_used, tool_success=tool_success, verifier_conf=final_ver.confidence_score,
                relevance_score=1.0 if final_ver.relevant else 0.5, retries=retries,
                latency_ms=(time.perf_counter() - t0) * 1000.0, reply=reply, memory=memory,
            )
            self.semantic_memory.auto_classify_and_store(user_message, session_id=session_id)
        except Exception as exc:
            safe_err = format_safe_error(exc, logger=self.logger, context="supervisor")
            timeline.emit("RESPONSE_COMPLETE", {"error": safe_err})
            record_supervisor_observability(
                quality_scorer=self.quality_scorer, telemetry=self.telemetry, store=self.store,
                execution_logger=self.execution_logger, timeline=timeline, session_id=session_id,
                user_message=user_message, intent=intent, knowledge=knowledge, selected_model=selected_model,
                tools_used=tools_used, tool_success=False, verifier_conf=0.0, relevance_score=0.0, retries=retries,
                latency_ms=(time.perf_counter() - t0) * 1000.0, reply=safe_err, memory=memory, failure_reason=str(exc)[:200],
            )
            raise
        finally:
            self.telemetry.set_activity(agent="idle", task="idle", tools=[], model=selected_model)

        return {
            "reply": reply, "tools_used": tools_used,
            "tool_used": tools_used[0] if len(tools_used) == 1 else (", ".join(tools_used) if tools_used else None),
            "model": selected_model, "agent": intent.logical_agent, "intent": intent.intent,
            "knowledge_mode": knowledge.knowledge_mode, "plan": plan.to_dict(),
            "request_id": timeline.request_id, "execution_details": timeline.snapshot_details(),
        }

    def stream_turn(
        self,
        memory: list[Any],
        user_message: str,
        requested_model: str = "ace:latest",
        attached_path: str = "",
        session_id: int | None = None,
        confirm_token: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Stream real-time EventBus timeline updates and live Ollama tokens concurrently."""
        t0 = time.perf_counter()
        timeline = ExecutionTimeline(self.event_bus, user_message)
        sub_q = self.event_bus.subscribe(timeline.request_id, replay=False)
        tools_used, retries, tool_success, full_reply, fallback_raw, mem_count = [], 0, True, "", "", 0
        selected_model = requested_model

        try:
            knowledge, intent, plan, worker, selected_model = self._classify_and_plan(user_message, attached_path, requested_model, timeline)
            yield from drain_bus_events(sub_q)
            yield {"type": "agent", "request_id": timeline.request_id, "agent": intent.logical_agent, "intent": intent.intent, "knowledge_mode": knowledge.knowledge_mode, "model": selected_model, "plan": plan.to_dict()}

            if intent.fast_tool:
                tname, targs = intent.fast_tool, intent.fast_args or {}
                t_worker = self._find_worker_for_tool(tname, worker.name) or worker
                yield {"type": "tool", "name": tname}
                outcome = yield from exec_live_tool_thread(self._execute_with_worker, t_worker, tname, targs, user_message, confirm_token, timeline, sub_q)
                retries += outcome["retries"]
                if outcome.get("confirm_token"):
                    yield {"type": "confirm_required", "confirmation_token": outcome["confirm_token"], "reason": outcome["reason"], "tool": tname}
                    return
                tools_used.append(outcome["actual_tool"])
                tool_success, fallback_raw = outcome["passed"], outcome["raw"]
                if not tool_success and fallback_raw == TOOL_UNAVAILABLE_MESSAGE:
                    full_reply = TOOL_UNAVAILABLE_MESSAGE
                    yield {"type": "token", "content": full_reply}
                elif tname in ("generate_image", "generate_video") and tool_success:
                    full_reply = fallback_raw
                    yield {"type": "token", "content": full_reply}
                else:
                    memory.append({"role": "assistant", "content": "", "tool_calls": [{"function": {"name": tname, "arguments": targs}}]})
                    memory.append({"role": "tool", "content": outcome["grounded"], "name": outcome["actual_tool"]})
                    ctx, mem_count = self._prepare_context(memory, user_message)
                    full_reply = yield from stream_model_tokens(self._call_ollama, selected_model, ctx, timeline, sub_q)
            elif intent.intent in ("workspace_intel", "coding"):
                tool_key = "workspace_indexer" if intent.intent == "workspace_intel" else "codebase_rag"
                yield {"type": "tool", "name": tool_key}
                outcome = self._execute_with_worker(worker, tool_key, {"query": user_message}, user_message, None, timeline)
                yield from drain_bus_events(sub_q)
                tools_used.append(outcome["actual_tool"])
                tool_success, fallback_raw = outcome["passed"], outcome["raw"]
                if intent.intent == "workspace_intel":
                    full_reply = fallback_raw
                    yield {"type": "token", "content": full_reply}
                else:
                    memory.append({"role": "tool", "content": outcome["grounded"], "name": outcome["actual_tool"]})
                    ctx, mem_count = self._prepare_context(memory, user_message)
                    full_reply = yield from stream_model_tokens(self._call_ollama, selected_model, ctx, timeline, sub_q)
            else:
                worker_tools = worker.list_tools()
                for round_idx in range(3):
                    ctx, mem_count = self._prepare_context(memory, user_message)
                    timeline.emit("MODEL_STARTED", {"model": selected_model})
                    yield from drain_bus_events(sub_q)
                    round_parts, collected_tcalls = [], []
                    for tok_str, tc_chunk in iter_stream_tokens(self._call_ollama(selected_model, ctx, tools=worker_tools if (worker_tools and round_idx < 2) else None, stream=True)):
                        if tc_chunk:
                            collected_tcalls.extend(tc_chunk)
                        if tok_str:
                            round_parts.append(tok_str)
                            if not collected_tcalls:
                                yield {"type": "token", "content": tok_str}
                    timeline.emit("MODEL_FINISHED", {"prompt_tokens": sum(len(str(m)) for m in ctx) // 4, "completion_tokens": len("".join(round_parts)) // 4})
                    yield from drain_bus_events(sub_q)
                    if collected_tcalls:
                        memory.append({"role": "assistant", "content": "".join(round_parts), "tool_calls": collected_tcalls})
                        for tc in collected_tcalls:
                            tname, targs = extract_tool_call(tc)
                            t_worker = self._find_worker_for_tool(tname, worker.name)
                            yield {"type": "tool", "name": tname}
                            if not t_worker:
                                p_fn = self.plugin_manager.get_tool(tname)
                                memory.append({"role": "tool", "content": str(p_fn(**targs)) if p_fn else f"Tool '{tname}' unavailable.", "name": tname})
                                if p_fn:
                                    tools_used.append(tname)
                                continue
                            outcome = self._execute_with_worker(t_worker, tname, targs, user_message, confirm_token, timeline)
                            yield from drain_bus_events(sub_q)
                            retries += outcome["retries"]
                            if outcome["confirm_token"]:
                                yield {"type": "confirm_required", "confirmation_token": outcome["confirm_token"], "reason": outcome["reason"], "tool": tname}
                                return
                            tools_used.append(outcome["actual_tool"])
                            tool_success, fallback_raw = tool_success and outcome["passed"], outcome["raw"]
                            memory.append({"role": "tool", "content": outcome["grounded"], "name": outcome["actual_tool"]})
                        continue
                    full_reply = "".join(round_parts).strip()
                    break

            if not full_reply:
                full_reply = safe_text(fallback_raw, TOOL_UNAVAILABLE_MESSAGE)
                yield {"type": "token", "content": full_reply}

            timeline.emit("VERIFICATION_STARTED", {})
            final_ver = self.verifier.verify_final_reply(user_message, full_reply, tools_used, knowledge.knowledge_mode)
            timeline.emit(
                "VERIFICATION_FINISHED",
                {
                    "passed": final_ver.passed, "confidence_score": final_ver.confidence_score,
                    "reason": final_ver.reason, "memory_retrieval_count": mem_count,
                    "embedding_cache_hits": self.cache.embeddings.stats().get("hits", 0),
                },
            )
            timeline.emit("RESPONSE_COMPLETE", {"reply_chars": len(full_reply)})
            yield from drain_bus_events(sub_q)

            record_supervisor_observability(
                quality_scorer=self.quality_scorer, telemetry=self.telemetry, store=self.store,
                execution_logger=self.execution_logger, timeline=timeline, session_id=session_id,
                user_message=user_message, intent=intent, knowledge=knowledge, selected_model=selected_model,
                tools_used=tools_used, tool_success=tool_success, verifier_conf=final_ver.confidence_score,
                relevance_score=1.0 if final_ver.relevant else 0.5, retries=retries,
                latency_ms=(time.perf_counter() - t0) * 1000.0, reply=full_reply, memory=memory,
            )
            self.semantic_memory.auto_classify_and_store(user_message, session_id=session_id)
        finally:
            self.event_bus.unsubscribe(timeline.request_id, sub_q)
            self.telemetry.set_activity(agent="idle", task="idle", tools=[], model=selected_model)

        yield {
            "type": "result", "reply": full_reply, "tools_used": tools_used,
            "tool_used": tools_used[0] if len(tools_used) == 1 else (", ".join(tools_used) if tools_used else None),
            "model": selected_model, "agent": intent.logical_agent, "intent": intent.intent,
            "knowledge_mode": knowledge.knowledge_mode, "plan": plan.to_dict(),
            "request_id": timeline.request_id, "execution_details": timeline.snapshot_details(),
        }
