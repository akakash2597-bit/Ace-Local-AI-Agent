"""Self-correcting Verifier checking tool execution, output relevance, confidence, and safety."""

from __future__ import annotations

import re
from dataclasses import dataclass

from tools.base import TOOL_UNAVAILABLE_MESSAGE


@dataclass
class VerificationResult:
    passed: bool
    confidence: str  # "high" | "medium" | "low"
    confidence_score: float
    tool_executed: bool
    output_exists: bool
    relevant: bool
    reason: str
    fallback_tool: str | None = None
    retry_hint: str | None = None
    needs_clarification: bool = False


class ResponseVerifier:
    """Validates tool outputs and Supervisor replies with numeric confidence scoring."""

    _ERROR_MARKERS = (
        "error:",
        "python error",
        "database error",
        "database protection error",
        "vision error",
        "search error",
        "weather error",
        "currency error",
        "datetime error",
        "memory error",
        "execution failed",
        "tool execution error",
        "no matching chunks found",
        "not found in 'documents'",
        "not found.",
        "does not exist.",
        "image generation error",
        "video generation error",
        "could not fetch",
        "unavailable",
        "failed to",
    )

    _STOP = {"the", "is", "in", "at", "of", "for", "and", "or", "to", "a", "an", "what", "show", "me", "please", "use", "get", "current"}

    def _relevance_score(self, query: str, output: str) -> float:
        q_tokens = {t for t in re.findall(r"[a-z0-9]+", (query or "").lower()) if len(t) >= 3 and t not in self._STOP}
        if not q_tokens:
            return 0.85
        out_lower = (output or "").lower()
        hits = sum(1 for t in q_tokens if t in out_lower)
        ratio = hits / len(q_tokens)
        return round(max(0.35 if len(output.strip()) > 25 else 0.15, min(1.0, 0.4 + 0.6 * ratio)), 3)

    def check_clarification_needed(self, query: str, intent_name: str, args: dict | None = None) -> str | None:
        q = (query or "").strip()
        if not q:
            return "Could you share a bit more detail about what you would like me to do?"
        if intent_name == "math" and args is not None and not str(args.get("expression", "")).strip():
            return "Please provide the math expression you want me to calculate."
        if intent_name == "python_exec" and args is not None and not str(args.get("code", "")).strip():
            return "What Python code or task would you like me to run?"
        if intent_name == "database" and args is not None and not str(args.get("sql_query", "")).strip():
            return "Which SQLite table or SQL query would you like to inspect?"
        return None

    def verify_tool_output(self, tool_name: str, query: str, output: str) -> VerificationResult:
        text = (output or "").strip()
        lower = text.lower()
        output_exists = bool(text) and lower != "(empty response)" and lower != "none"

        if not output_exists:
            fb = "internet_search" if tool_name in ("get_weather", "get_currency_rate", "search_documents") else None
            return VerificationResult(
                passed=False,
                confidence="low",
                confidence_score=0.1,
                tool_executed=True,
                output_exists=False,
                relevant=False,
                reason=f"Tool '{tool_name}' returned empty or null output.",
                fallback_tool=fb,
                retry_hint="Retry once or fall back to an alternate tool.",
            )

        if text == TOOL_UNAVAILABLE_MESSAGE or any(marker in lower for marker in self._ERROR_MARKERS):
            fb = None
            if tool_name in ("get_weather", "get_currency_rate"):
                fb = "internet_search"
            elif tool_name == "search_documents":
                fb = "workspace_indexer" if "no matching chunks" in lower else "internet_search"
            elif tool_name == "codebase_rag":
                fb = "workspace_indexer"
            return VerificationResult(
                passed=False,
                confidence="low",
                confidence_score=0.25,
                tool_executed=True,
                output_exists=True,
                relevant=False,
                reason=f"Tool '{tool_name}' reported an error or unavailable condition.",
                fallback_tool=fb,
                retry_hint="Retry with adjusted arguments or use fallback tool.",
            )

        rel_score = self._relevance_score(query, text)
        if len(text) < 12 and tool_name in ("search_documents", "internet_search"):
            return VerificationResult(
                passed=False,
                confidence="medium",
                confidence_score=0.45,
                tool_executed=True,
                output_exists=True,
                relevant=rel_score >= 0.4,
                reason=f"Tool '{tool_name}' output was unexpectedly brief.",
                fallback_tool="internet_search" if tool_name != "internet_search" else None,
                retry_hint="Expand search terms or synthesize carefully.",
            )

        conf_score = round(min(1.0, 0.55 + 0.45 * rel_score), 3)
        conf_label = "high" if conf_score >= 0.72 else ("medium" if conf_score >= 0.52 else "low")
        return VerificationResult(
            passed=conf_score >= 0.5,
            confidence=conf_label,
            confidence_score=conf_score,
            tool_executed=True,
            output_exists=True,
            relevant=rel_score >= 0.35,
            reason=f"Tool '{tool_name}' succeeded with verified output.",
        )

    def verify_final_reply(
        self,
        query: str,
        reply: str,
        tools_used: list[str],
        knowledge_mode: str = "STATIC_KNOWLEDGE",
    ) -> VerificationResult:
        text = (reply or "").strip()
        output_exists = bool(text) and text.lower() not in ("(empty response)", "none", "null")
        if not output_exists:
            return VerificationResult(
                passed=False,
                confidence="low",
                confidence_score=0.0,
                tool_executed=bool(tools_used),
                output_exists=False,
                relevant=False,
                reason="Model returned an empty reply.",
                retry_hint="Produce a clear, direct, non-empty answer.",
            )

        refusal_markers = (
            "i don't have access to your local files",
            "i cannot access local files",
            "i do not have access to local files",
            "as an ai language model, i don't have real-time",
            "my knowledge cutoff",
        )
        if tools_used and any(m in text.lower() for m in refusal_markers):
            return VerificationResult(
                passed=False,
                confidence="low",
                confidence_score=0.3,
                tool_executed=True,
                output_exists=True,
                relevant=False,
                reason="Model emitted an invalid refusal despite verified tool output.",
                retry_hint="Present the verified tool output directly without refusing.",
            )

        if knowledge_mode == "LIVE_KNOWLEDGE" and not tools_used:
            return VerificationResult(
                passed=False,
                confidence="low",
                confidence_score=0.25,
                tool_executed=False,
                output_exists=True,
                relevant=False,
                reason="LIVE_KNOWLEDGE query attempted to answer without tool verification.",
                fallback_tool="internet_search",
                retry_hint="Verify live facts with internet_search before responding.",
            )

        rel = self._relevance_score(query, text)
        conf = round(min(1.0, (0.65 if tools_used else 0.58) + 0.35 * rel), 3)
        return VerificationResult(
            passed=conf >= 0.5,
            confidence="high" if conf >= 0.72 else "medium",
            confidence_score=conf,
            tool_executed=bool(tools_used),
            output_exists=True,
            relevant=rel >= 0.35,
            reason="Verified final response.",
        )
