"""Automated 400-query benchmark runner for Ace AI OS (Accuracy, Latency, Retries, Failure Rate, Quality)."""

from __future__ import annotations

import json
import os
import statistics
import sys
import time
import types
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server
import tools


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    k = int(round((pct / 100.0) * (len(ordered) - 1)))
    return ordered[k]


def _build_datasets() -> dict[str, list[tuple[str, str]]]:
    cities = [
        "Chennai", "Mumbai", "Delhi", "Bengaluru", "Hyderabad",
        "Kolkata", "Pune", "London", "Tokyo", "Singapore",
    ]
    weather_templates = [
        "What is {city} weather?",
        "Check live weather in {city}",
        "Current temperature in {city}",
        "Is it raining in {city} today?",
        "{city} weather forecast",
        "What's the temperature at {city} right now?",
        "Humidity and weather for {city}",
        "Check forecast in {city}",
        "Live weather update for {city}",
        "Weather in {city}",
    ]
    weather_queries = [
        (tpl.format(city=c), "get_weather")
        for c in cities
        for tpl in weather_templates
    ]

    factual_queries: list[tuple[str, str]] = []
    live_prompts = [
        ("Who is the current Chief Minister of Tamil Nadu?", "internet_search"),
        ("Who is the current Prime Minister of India?", "internet_search"),
        ("Latest news in AI technology today", "internet_search"),
        ("What is the current USD to INR exchange rate?", "get_currency_rate"),
        ("What is today's date and current time?", "get_current_datetime"),
        ("Check NIFTY 50 stock price today", "internet_search"),
        ("IPL match live score today", "internet_search"),
        ("Latest election results updates", "internet_search"),
        ("Track flight status AI 102", "internet_search"),
        ("Current bitcoin price today", "internet_search"),
    ]
    for i in range(10):
        for q, expected_tool in live_prompts:
            suffix = "" if i == 0 else f" ({i})"
            factual_queries.append((q + suffix if expected_tool != "get_current_datetime" else q, expected_tool))

    coding_prompts = [
        "Write Python code to implement binary search",
        "Refactor Flask endpoint in server.py",
        "Explain how class AgentManager works in codebase",
        "Debug SQL query in query_database",
        "Run Python snippet to generate fibonacci numbers",
        "Write a Python function to parse JSON logs",
        "Where is ResponseVerifier class defined in Python?",
        "How does ModelRouter select coding models?",
        "Write unit tests for calculator AST evaluator",
        "Explain semantic embedding cosine_similarity in Python",
    ]
    coding_queries = [(f"{coding_prompts[i % 10]} (case {i // 10 + 1})", "coding") for i in range(100)]

    workspace_prompts = [
        "Show project structure",
        "Show project tree",
        "Show dependency graph",
        "Which file creates the database?",
        "What imports requests?",
        "Where is health_check implemented?",
        "Where is IntentClassifier defined?",
        "Show folder structure of AI-Agent",
        "What imports ollama?",
        "Where is SecurityManager defined?",
    ]
    workspace_queries = [(workspace_prompts[i % 10], "workspace_intel") for i in range(100)]

    return {
        "factual_live": factual_queries[:100],
        "coding": coding_queries[:100],
        "weather": weather_queries[:100],
        "workspace": workspace_queries[:100],
    }


def run_benchmark() -> dict[str, dict]:
    c = server.container
    c.workspace_indexer.scan()
    c.codebase_rag.ensure_indexed()

    datasets = _build_datasets()
    summary: dict[str, dict] = {}
    all_latencies: list[float] = []
    all_correct = 0
    all_total = 0

    def fake_ollama_chat(**kwargs):
        return types.SimpleNamespace(
            message=types.SimpleNamespace(
                content="Verified grounded response based on Ace tools and codebase context.",
                tool_calls=None,
            )
        )

    def fake_weather(url, **kwargs):
        return types.SimpleNamespace(status_code=200, text="Clear +31C (Feels like +34C), Humidity: 62%")

    def fake_currency_get(url, **kwargs):
        return types.SimpleNamespace(
            status_code=200,
            json=lambda: {"rates": {"INR": 84.5, "USD": 1.0, "EUR": 0.92}, "time_last_update_utc": "2026-12-06"},
        )

    def fake_requests_get(url, **kwargs):
        if "wttr.in" in url:
            return fake_weather(url, **kwargs)
        if "open.er-api.com" in url:
            return fake_currency_get(url, **kwargs)
        return types.SimpleNamespace(status_code=200, headers={"Content-Type": "text/html"}, text="<html><body><p>Verified news article content for source citation.</p></body></html>")

    class FakeDDGS:
        def text(self, q, max_results=4):
            return [{"title": f"Verified Result for {q[:40]}", "href": "https://example.org/verified", "body": f"Authoritative live data matching {q}."}]

    mem = [c.supervisor.build_system_prompt()]

    with mock.patch("server.ollama.chat", side_effect=fake_ollama_chat), \
         mock.patch("tools.requests.get", side_effect=fake_requests_get), \
         mock.patch("tools.DDGS", FakeDDGS):
        for category, items in datasets.items():
            latencies: list[float] = []
            correct = 0
            failures = 0
            retries = 0
            scores: list[float] = []

            for idx, (prompt, expected) in enumerate(items):
                local_mem = [mem[0], {"role": "user", "content": prompt}]
                t0 = time.perf_counter()
                res = c.supervisor.process_sync(
                    memory=local_mem,
                    user_message=prompt,
                    requested_model="ace:latest",
                    session_id=c.store.active_session_id,
                )
                dt_ms = (time.perf_counter() - t0) * 1000.0
                latencies.append(dt_ms)
                all_latencies.append(dt_ms)

                reply = (res.get("reply") or "").strip()
                tools_used = res.get("tools_used") or []
                if not reply or reply == "(Empty response)":
                    failures += 1

                if category in ("factual_live", "weather"):
                    if expected in tools_used and res.get("knowledge_mode") == "LIVE_KNOWLEDGE":
                        correct += 1
                elif category == "coding":
                    if res.get("intent") in ("coding", "python_exec", "workspace_intel", "database"):
                        correct += 1
                elif category == "workspace":
                    if res.get("intent") == "workspace_intel" and bool(reply):
                        correct += 1

                logs = c.store.get_recent_logs(limit=1)
                if logs:
                    retries += int(logs[0].get("retries", 0))
                    scores.append(float(logs[0].get("quality_score", 0.0)))

            all_correct += correct
            all_total += len(items)
            summary[category] = {
                "count": len(items),
                "accuracy_percent": round(100.0 * correct / len(items), 2),
                "avg_latency_ms": round(statistics.mean(latencies), 3),
                "p95_latency_ms": round(_percentile(latencies, 95), 3),
                "failure_rate_percent": round(100.0 * failures / len(items), 2),
                "retry_count": retries,
                "avg_quality_score": round(statistics.mean(scores), 2) if scores else 0.0,
            }

    summary["overall"] = {
        "total_queries": all_total,
        "accuracy_percent": round(100.0 * all_correct / max(1, all_total), 2),
        "avg_latency_ms": round(statistics.mean(all_latencies), 3),
        "p95_latency_ms": round(_percentile(all_latencies, 95), 3),
    }
    return summary


if __name__ == "__main__":
    report = run_benchmark()
    print(json.dumps(report, indent=2))
