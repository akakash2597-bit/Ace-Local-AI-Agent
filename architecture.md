# Ace AI Operating System — Architecture

## High-Level Topology

Ace is organized as a modular, dependency-injected local AI Operating System with strict separation of concerns and zero files exceeding ~500 lines.

```text
User Request (UI / Voice / API)
        │
        ▼
api/ Blueprints (chat, sessions, documents, voice, system)
        │
        ▼
planner/classifier.py (IntentClassifier)
        │
        ▼
planner/engine.py (TaskPlanner — skips simple, plans complex)
        │
        ▼
agents/supervisor.py (AgentManager — Supervisor)
        ├──► core/security.py (SAFE / ASK_CONFIRMATION / DANGEROUS / BLOCK)
        ├──► core/cache.py (Response, Prompt, Document, SQLite TTL/LRU)
        ├──► models/router.py (Dynamic Multi-Model Router)
        ├──► memory/semantic.py (Top-K Vector Semantic Memory)
        └──► agents/workers.py (8 Scoped Worker Agents)
                ├── ResearchAgent      (internet_search, get_weather)
                ├── CodingAgent        (WorkspaceIndexer, CodebaseRAG, run_python)
                ├── VisionAgent        (analyze_image, generate_image, generate_video)
                ├── DocumentAgent      (search_documents, open_file)
                ├── DatabaseAgent      (query_database)
                ├── PythonAgent        (run_python, calculator)
                ├── MemoryAgent        (remember_fact, SemanticMemoryManager)
                └── BrowserAgent       (internet_search / page extraction)
        │
        ▼
planner/verifier.py (ResponseVerifier — Self-Correction & Fallbacks)
        │
        ▼
core/observability.py (TelemetryCollector) ──► Developer Dashboard (/api/metrics)
```

## Package Breakdown

- **`config/`**: Central `Settings` dataclass and `permissions.json` security policy.
- **`core/`**: Dependency Injection `AppContainer`, structured JSON file/console logging (`core/logger.py`), multi-layer `CacheManager`, `SecurityManager`, `BackgroundTaskQueue`, `TelemetryCollector`, and local `MCPRegistry`. *(Note: logging lives in `core/logger.py` and writes to `logs/` to avoid PEP 420 shadowing of Python's standard library `logging` module.)*
- **`tools/`**: Backward-compatible modular tool package (`math_weather.py`, `documents.py`, `code_db.py`, `web_vision.py`, `media_memory.py`).
- **`agents/`**: `BaseWorkerAgent` enforcing tool ownership, 8 specialized Worker Agents, and the central `AgentManager` Supervisor.
- **`planner/`**: `IntentClassifier`, `TaskPlanner`, and self-correcting `ResponseVerifier`.
- **`memory/`**: `SQLiteStore` (`sessions`, `chat_history`, `user_facts`, `semantic_memories`, `code_chunks`) and `SemanticMemoryManager` with 128-dim hashed n-gram vector search.
- **`rag/`**: `WorkspaceIndexer` (AST dependency graph) and `CodebaseRAG` (symbol-level source chunking + vector retrieval).
- **`models/`**: Extensible `ModelRouter` matching task types (`coding`, `vision`, `reasoning`, `fast_chat`, `summarization`) to installed Ollama models via `models/registry.json`.
- **`plugins/`**: Zero-edit plugin auto-discovery (`manifest.json`, `plugin.py`, `permissions.json`) with built-in `system_info` plugin.
- **`api/` & `ui/`**: Modular Flask Blueprints, thin `server.py` entrypoint, `ui/presenter.py`, and split frontend assets (`static/css/app.css`, `static/js/app.js`, `static/js/dashboard.js`, `templates/index.html`).
