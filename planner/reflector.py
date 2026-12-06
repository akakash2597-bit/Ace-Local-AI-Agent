"""Self-Reflection engine inspecting draft answers for outdated facts or missing tool grounding."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class ReflectionDecision:
    should_search: bool
    confidence: float
    reason: str
    suggested_query: str = ""


class SelfReflector:
    """Internally evaluates draft replies and triggers automatic search if uncertain or outdated."""

    _UNCERTAINTY_MARKERS = (
        "i'm not sure",
        "i am not sure",
        "i cannot verify",
        "i don't know the current",
        "as of my knowledge",
        "knowledge cutoff",
        "check online",
        "without real-time access",
        "may have changed",
        "i don't have live",
    )

    _TIME_SENSITIVE_HINTS = re.compile(
        r"\b(?:today|currently|latest|2025|2026|2027|right now|price|score|chief minister|prime minister|election|winner|flight)\b",
        re.IGNORECASE,
    )

    def evaluate(
        self,
        user_query: str,
        draft_reply: str,
        tools_used: list[str],
        knowledge_mode: str = "STATIC_KNOWLEDGE",
    ) -> ReflectionDecision:
        reply_clean = (draft_reply or "").strip()
        lower_reply = reply_clean.lower()

        if any(m in lower_reply for m in self._UNCERTAINTY_MARKERS) and "internet_search" not in tools_used:
            return ReflectionDecision(
                should_search=True,
                confidence=0.35,
                reason="Draft answer expresses uncertainty or cutoff limitations; verifying via web search.",
                suggested_query=user_query,
            )

        if knowledge_mode == "LIVE_KNOWLEDGE" and not tools_used:
            return ReflectionDecision(
                should_search=True,
                confidence=0.25,
                reason="Live-knowledge query lacked tool verification.",
                suggested_query=user_query,
            )

        if not tools_used and self._TIME_SENSITIVE_HINTS.search(user_query or ""):
            return ReflectionDecision(
                should_search=True,
                confidence=0.45,
                reason="Time-sensitive query generated without tool check; running web verification.",
                suggested_query=user_query,
            )

        if len(reply_clean) < 10 and not tools_used:
            return ReflectionDecision(
                should_search=False,
                confidence=0.48,
                reason="Draft reply is unexpectedly brief.",
            )

        return ReflectionDecision(
            should_search=False,
            confidence=0.88 if tools_used else 0.78,
            reason="Draft response is consistent and sufficiently grounded.",
        )
