"""Dynamic Knowledge Router separating STATIC_KNOWLEDGE from LIVE_KNOWLEDGE queries."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class KnowledgeRoute:
    """Routing decision preventing parametric LLM hallucination on live facts."""

    knowledge_mode: str  # "STATIC_KNOWLEDGE" | "LIVE_KNOWLEDGE"
    live_category: str   # "weather" | "news" | "government" | "datetime" | "currency" | "sports" | "stocks" | "flights" | "none"
    forced_tool: str | None = None
    forced_args: dict[str, Any] = field(default_factory=dict)
    fallback_tool: str | None = "internet_search"
    reason: str = ""


class KnowledgeRouter:
    """Classifies queries into STATIC_KNOWLEDGE vs LIVE_KNOWLEDGE before LLM generation."""

    _WEATHER_CITY_RE = re.compile(
        r"(?:weather|temperature|forecast|rain|humidity|climate)\s+(?:in|at|for|of)\s+([a-zA-Z\s,.-]{2,45})",
        re.IGNORECASE,
    )
    _WEATHER_PREFIX_RE = re.compile(
        r"^([a-zA-Z\s,.-]{2,35})\s+(?:weather|temperature|forecast)\b",
        re.IGNORECASE,
    )

    def classify(self, message: str, attached_path: str = "") -> KnowledgeRoute:
        msg = (message or "").strip()
        lower = msg.lower()

        if attached_path:
            return KnowledgeRoute("STATIC_KNOWLEDGE", "none", None, {}, None, "Inline attachment present.")

        # Ignore explicit developer/code/workspace/math/document commands
        if lower.startswith(("/calc", "/python", "/db", "/docs", "/open", "/remember", "/imagine", "/video", "/image")):
            return KnowledgeRoute("STATIC_KNOWLEDGE", "none", None, {}, None, "Local tool command.")
        if any(k in lower for k in ("server.py", "tools/", "dependency graph", "project tree", "project structure", ".pdf")) or re.search(r"\bast\b", lower):
            return KnowledgeRoute("STATIC_KNOWLEDGE", "none", None, {}, None, "Local workspace/document query.")

        # 1. System Clock: current date / time / day
        datetime_patterns = (
            r"\bwhat(?:'s| is)\s+(?:the\s+)?(?:current\s+|today'?s\s+)?(?:date|time|day)\b",
            r"\btoday'?s\s+date\b",
            r"\bcurrent\s+(?:date|time)\b",
            r"\bwhat\s+time\s+is\s+it\b",
            r"\bwhat\s+day\s+is\s+(?:it|today)\b",
        )
        if any(re.search(pat, lower) for pat in datetime_patterns):
            return KnowledgeRoute(
                knowledge_mode="LIVE_KNOWLEDGE",
                live_category="datetime",
                forced_tool="get_current_datetime",
                forced_args={"query": msg},
                fallback_tool="internet_search",
                reason="Live date/time query must read exact system clock.",
            )

        # 2. Weather -> Weather API
        if any(w in lower for w in ("weather", "temperature", "forecast", "raining", "humidity")):
            city = "Chennai"
            m = self._WEATHER_CITY_RE.search(msg)
            if m:
                city = m.group(1).strip(" ?.!,").split(" right now")[0].split(" today")[0].strip()
            else:
                m2 = self._WEATHER_PREFIX_RE.search(msg)
                if m2:
                    candidate = m2.group(1).strip(" ?.!,").lower()
                    if candidate not in {"what", "check", "current", "live", "today", "todays", "the", "get", "show"}:
                        city = m2.group(1).strip(" ?!.,")
            return KnowledgeRoute(
                knowledge_mode="LIVE_KNOWLEDGE",
                live_category="weather",
                forced_tool="get_weather",
                forced_args={"city": city or "Chennai"},
                fallback_tool="internet_search",
                reason="Live weather query routed directly to Weather API.",
            )

        # 3. Currency Exchange -> Exchange API
        if any(
            k in lower
            for k in (
                "exchange rate", "currency", "usd to inr", "inr to usd", "eur to usd",
                "dollar to rupee", "rupee to dollar", "convert usd", "convert eur",
                "convert gbp", "forex",
            )
        ) or re.search(r"\b(?:usd|inr|eur|gbp|jpy|aud|cad|aed)\s+(?:to|in)\s+(?:usd|inr|eur|gbp|jpy|aud|cad|aed)\b", lower):
            return KnowledgeRoute(
                knowledge_mode="LIVE_KNOWLEDGE",
                live_category="currency",
                forced_tool="get_currency_rate",
                forced_args={"query": msg},
                fallback_tool="internet_search",
                reason="Live currency conversion routed to Exchange API.",
            )

        # 4. Current Government / Political officeholders -> Reliable Web Search
        gov_patterns = (
            r"\b(?:current|present|new)\s+(?:chief minister|cm|prime minister|pm|president|governor|mayor|ceo|minister)\b",
            r"\bwho\s+is\s+(?:the\s+)?(?:chief minister|cm|prime minister|pm|president|governor|mayor|ceo|finance minister)\b",
            r"\bchief minister of\b",
            r"\bprime minister of\b",
            r"\bpresident of\b",
        )
        if any(re.search(pat, lower) for pat in gov_patterns):
            return KnowledgeRoute(
                knowledge_mode="LIVE_KNOWLEDGE",
                live_category="government",
                forced_tool="internet_search",
                forced_args={"query": msg},
                fallback_tool="internet_search",
                reason="Current officeholder fact cannot rely on static LLM weights.",
            )

        # 5. Stock prices & crypto
        if any(
            k in lower
            for k in (
                "stock price", "share price", "nifty", "sensex", "nasdaq", "dow jones",
                "s&p 500", "bitcoin price", "btc price", "eth price", "crypto price", "market cap today",
            )
        ):
            return KnowledgeRoute(
                knowledge_mode="LIVE_KNOWLEDGE",
                live_category="stocks",
                forced_tool="internet_search",
                forced_args={"query": msg},
                fallback_tool="internet_search",
                reason="Live stock/market price requires real-time search.",
            )

        # 6. Sports scores & schedules
        if any(
            k in lower
            for k in (
                "live score", "match score", "cricket score", "ipl score", "football score",
                "who won yesterday", "who won the match", "world cup score", "nba score", "premier league score",
                "match result", "scores today",
            )
        ):
            return KnowledgeRoute(
                knowledge_mode="LIVE_KNOWLEDGE",
                live_category="sports",
                forced_tool="internet_search",
                forced_args={"query": msg},
                fallback_tool="internet_search",
                reason="Live sports scores require real-time search.",
            )

        # 7. Election results
        if any(k in lower for k in ("election result", "election results", "who won the election", "vote count", "exit poll")):
            return KnowledgeRoute(
                knowledge_mode="LIVE_KNOWLEDGE",
                live_category="elections",
                forced_tool="internet_search",
                forced_args={"query": msg},
                fallback_tool="internet_search",
                reason="Live election results require real-time search.",
            )

        # 8. Flight status
        if any(k in lower for k in ("flight status", "track flight", "flight delay", "arrival time flight")):
            return KnowledgeRoute(
                knowledge_mode="LIVE_KNOWLEDGE",
                live_category="flights",
                forced_tool="internet_search",
                forced_args={"query": msg},
                fallback_tool="internet_search",
                reason="Live flight status requires real-time search.",
            )

        # 9. Latest news & explicit current-event queries
        if any(
            k in lower
            for k in (
                "latest news", "breaking news", "today's news", "todays news", "news today",
                "headlines", "recent updates on", "current price of", "right now in",
            )
        ):
            return KnowledgeRoute(
                knowledge_mode="LIVE_KNOWLEDGE",
                live_category="news",
                forced_tool="internet_search",
                forced_args={"query": msg},
                fallback_tool="internet_search",
                reason="Latest news requires real-time web search.",
            )

        return KnowledgeRoute(
            knowledge_mode="STATIC_KNOWLEDGE",
            live_category="none",
            forced_tool=None,
            forced_args={},
            fallback_tool=None,
            reason="Static/local reasoning or specialized workspace/document request.",
        )
