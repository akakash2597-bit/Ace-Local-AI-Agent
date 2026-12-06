# Ace AI OS — Performance Report

## Startup & Persistent Cache Optimization

- **Container Cold Boot (`AppContainer`):** `37.3ms` – `40.9ms` (measured with SQLite `workspace_index_cache` warm load + change-detection signature; target `< 2000ms`).
- **Workspace Index Persistence:** `rag/workspace_index.py` scans file mtimes/sizes once, builds the tree and AST dependency graph (`77` files, `397` edges), persists them into `workspace_index_cache`, and skips rebuilding when `has_changes()` is `False`.
- **Embedding & Prompt Caching:** `memory/semantic.py` memoizes `embed_text()` with `@lru_cache(maxsize=2048)` alongside `CacheManager.embeddings`, `CacheManager.prompts`, `CacheManager.responses`, `CacheManager.documents`, and `CacheManager.sqlite` (`core/cache.py`).
- **Ollama Keep-Alive & Model Pinning:** `agents/pipeline.py` (`call_ollama_chat`) and `tools/web_vision.py` pass `keep_alive="15m"` so loaded local models stay warm in system RAM without repeated cold model reloads.
- **Parallel Tool Execution:** Independent read-only tools in multi-step `ExecutionPlan` plans execute concurrently via `ThreadPoolExecutor` (`run_parallel_plan_tools` in `agents/pipeline.py`).

## 400-Query Automated Benchmark (`benchmarks/run_benchmarks.py`)

Measured end-to-end across `AgentManager.process_sync()` (with deterministic tool/Ollama mocks for controlled orchestration & routing measurement, `0` skipped queries):

| Category | Queries | Routing / Task Accuracy | Avg Latency (ms) | P95 Latency (ms) | Failure Rate |
| --- | ---: | ---: | ---: | ---: | ---: |
| `factual_live` (CM, news, stocks, sports, elections, flights, currency, clock) | 100 | 100.0% | 32.938 ms | 41.926 ms | 0.0% |
| `coding` (Python, Flask, AST codebase RAG, SQL debug) | 100 | 100.0% | 58.374 ms | 82.492 ms | 0.0% |
| `weather` (10 cities × 10 natural phrasings) | 100 | 100.0% | 32.954 ms | 40.332 ms | 0.0% |
| `workspace` (project tree, structure, imports, DB schema, symbols) | 100 | 100.0% | 2.482 ms | 21.116 ms | 0.0% |
| **Overall** | **400** | **100.0%** | **31.687 ms** | **72.588 ms** | **0.0%** |

> Note: Orchestration latencies above isolate Ace's routing, workspace index, verification, reflection, SQLite logging, and quality scoring overhead (with mocked local LLM generation). Real local Ollama inference adds model token generation time on Ryzen 5 7520U (`qwen2.5:3b` / `ace:latest`), while `workspace_intel` tree & dependency queries bypass Ollama entirely (`2.482 ms` avg).
