# Ace AI OS — Routing & Execution Architecture

## End-to-End Request Pipeline

```text
User Query (+ optional inline attachment)
  │
  ▼
1. Dynamic Knowledge Router (planner/knowledge_router.py)
  ├─ LIVE_KNOWLEDGE   ──▶ Enforces real-time tool (never answers from parametric LLM weights)
  │     ├─ weather    ──▶ get_weather (wttr.in API) ──▶ fallback: internet_search
  │     ├─ datetime   ──▶ get_current_datetime (system clock)
  │     ├─ currency   ──▶ get_currency_rate (ExchangeRate API) ──▶ fallback: internet_search
  │     └─ news / government / stocks / sports / elections / flights
  │                   ──▶ internet_search (DuckDuckGo + HTML extraction)
  └─ STATIC_KNOWLEDGE ──▶ Semantic + Hybrid IntentClassifier (planner/classifier.py)
  │
  ▼
2. Semantic Intent Classifier & Multi-Model Router
  ├─ WeatherAgent (ResearchAgent)    ──▶ qwen2.5:3b (fast_chat)
  ├─ WorkspaceAgent (CodingAgent)    ──▶ Direct cached WorkspaceIndexer (tree / AST / DB / imports)
  ├─ DocumentAgent                   ──▶ BM25 + Exam RAG over PDF/TXT/DOCX (qwen2.5:3b)
  ├─ CodingAgent / PythonAgent       ──▶ CodebaseRAG / run_python / calculator (coding model)
  ├─ DatabaseAgent                   ──▶ Protected SQLite query_database
  ├─ VisionAgent                     ──▶ Moondream (vision) or zero-VRAM media gen
  └─ MemoryAgent                     ──▶ SemanticMemoryManager + SQLite chat_history recall
  │
  ▼
3. TaskPlanner + Verified Worker Execution (agents/base.py, agents/supervisor.py)
  ├─ Simple tasks skip multi-step planner overhead
  ├─ Complex plans execute independent tools concurrently (ThreadPoolExecutor)
  └─ ToolExecutionEnvelope: SUCCESS | FAILED
        ├─ FAILED ──▶ Automatic retry once
        ├─ Still FAILED ──▶ Alternate fallback tool (e.g., internet_search / workspace_indexer)
        └─ Still unavailable ──▶ "I couldn't retrieve that information because the tool is unavailable."
  │
  ▼
4. Supervisor Validation + Self-Reflection (planner/verifier.py, planner/reflector.py)
  ├─ Verifies tool_executed, output_exists, relevance_score, confidence_score
  ├─ SelfReflector checks uncertainty / time-sensitive answers -> triggers internet_search
  └─ Non-empty guard prevents "", None, or "(Empty response)" from reaching UI
  │
  ▼
5. QualityScorer & SQLite Observability (planner/quality.py, memory/store.py)
  └─ Logs intent, agent, tool, latency_ms, model, tokens, retries, success & quality score
```

## Multi-Model Routing Policy (`models/registry.json` & `models/router.py`)

| Task Category | Preferred Model Priority Order | Currently Resolved Model |
| --- | --- | --- |
| `fast_chat` | `qwen2.5:1.5b` → `qwen2.5:3b` → `ace:latest` | `qwen2.5:3b` |
| `coding` | `deepseek-coder:6.7b` → `deepseek-coder:1.3b` → `qwen2.5-coder:7b` → `qwen2.5-coder:3b` → `qwen2.5:3b` → `ace:latest` | `qwen2.5:3b` |
| `reasoning` | `qwen2.5:14b` → `qwen2.5:7b` → `ace:latest` → `qwen2.5:3b` | `ace:latest` |
| `vision` | `moondream:latest` → `moondream` → `llava:latest` → `llava` | `moondream:latest` |
| `summarization` | `qwen2.5:1.5b` → `qwen2.5:3b` → `ace:latest` | `qwen2.5:3b` |

## Exception & Safety Containment

- `core/exceptions.py` logs full stack traces internally to `logs/ace.log` while Flask global handlers and `api/chat_routes.py` sanitize API errors via `format_safe_error()` so Python tracebacks are never exposed in HTTP JSON or SSE streams.
