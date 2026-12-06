"""Internal Response Quality Scorer for Ace developer telemetry & SQLite audit logs."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass
class QualityMetrics:
    accuracy: float
    relevance: float
    confidence: float
    latency: float
    tool_correctness: float
    composite: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class QualityScorer:
    """Computes internal 5-dimension response quality scores without cluttering user output."""

    def score(
        self,
        *,
        intent: str,
        knowledge_mode: str,
        tools_used: list[str],
        tool_success: bool,
        verifier_confidence: float,
        relevance_score: float,
        latency_ms: float,
        retries: int,
        reply: str,
    ) -> QualityMetrics:
        clean_reply = (reply or "").strip()

        # Accuracy: penalize live knowledge without tools, empty replies, or unavailable errors
        if not clean_reply or clean_reply.lower() == "(empty response)":
            acc = 0.0
        elif knowledge_mode == "LIVE_KNOWLEDGE" and not tools_used:
            acc = 0.30
        elif not tool_success:
            acc = 0.45
        else:
            acc = 0.94 if tools_used else 0.84

        # Relevance
        rel = round(max(0.0, min(1.0, relevance_score)), 3)

        # Confidence
        conf = round(max(0.0, min(1.0, verifier_confidence - 0.05 * retries)), 3)

        # Latency score vs target SLAs (<2s chat, <4s tool, <5s RAG)
        target_ms = 5000.0 if intent in ("document_rag", "coding") else (4000.0 if tools_used else 2000.0)
        if latency_ms <= target_ms:
            lat = 1.0
        elif latency_ms <= target_ms * 1.5:
            lat = 0.75
        elif latency_ms <= target_ms * 2.5:
            lat = 0.50
        else:
            lat = 0.25

        # Tool correctness
        if knowledge_mode == "LIVE_KNOWLEDGE":
            tool_ok = 1.0 if (tools_used and tool_success) else 0.2
        elif tools_used:
            tool_ok = 1.0 if tool_success else 0.4
        else:
            tool_ok = 0.9

        composite = round(
            100.0 * (0.28 * acc + 0.24 * rel + 0.20 * conf + 0.14 * lat + 0.14 * tool_ok),
            2,
        )
        return QualityMetrics(
            accuracy=round(acc, 3),
            relevance=rel,
            confidence=conf,
            latency=round(lat, 3),
            tool_correctness=round(tool_ok, 3),
            composite=composite,
        )
