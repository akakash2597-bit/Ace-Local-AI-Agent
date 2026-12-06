# Ace AI OS — Automated Test Results

**Command:** `python -m pytest -v`  
**Outcome:** **13 passed, 0 failed** (`1 warning` from upstream `SpeechRecognition` / `aifc` in Python 3.13) in `5.09s`.

## Verified Test Cases (`tests/test_ace_os.py`)

| Test Function | Status | Scope Verified |
| --- | --- | --- |
| `test_startup_under_two_seconds` | PASSED | `AppContainer` cold initialization `< 2000ms` |
| `test_all_ui_and_static_routes` | PASSED | `/`, CSS, JS (`app.js`, `dashboard.js`, `line-spiral.js`), and `ak-logo.svg` HTTP 200 |
| `test_health_monitor_and_metrics` | PASSED | `/health` offline detection, component health checks (`database`, `weather_tool`, `search_tool`, `workspace_index`, `embedding_db`), `/models`, `/api/metrics` embeddings cache |
| `test_dynamic_knowledge_router_live_vs_static` | PASSED | `LIVE_KNOWLEDGE` enforcement for CM/government, weather, stocks, news, sports, elections, flights, currency, datetime vs `STATIC_KNOWLEDGE` |
| `test_empty_response_prevention_and_tool_fallback` | PASSED | Weather API failure -> auto retry -> `internet_search` fallback; total outage returns `"I couldn't retrieve that information because the tool is unavailable."` (zero empty replies) |
| `test_semantic_intent_routing_and_supervisor_isolation` | PASSED | 8 worker tool isolation, weather/workspace tree/PDF summarize/Write Python/yesterday memory classification, simple skip vs complex planning |
| `test_workspace_persistence_tree_and_codebase_rag` | PASSED | Persistent SQLite workspace cache, `has_changes()`, `Show project structure` tree, DB table & import lookup, AST method retrieval in `CodebaseRAG`, `/api/workspace/query` |
| `test_memory_yesterday_and_semantic_cache` | PASSED | SQLite `chat_history` past-question recall + typed vector `SemanticMemoryManager` + `/api/memory/search` |
| `test_self_reflection_and_exception_safety` | PASSED | `SelfReflector` search trigger on uncertain/time-sensitive drafts; HTTP 500 JSON returns safe message without Python tracebacks |
| `test_sqlite_observability_logs_and_quality_scores` | PASSED | `request_logs` persistence (`GET /api/observability/logs`) and `avg_quality_score` in `/api/metrics` |
| `test_multi_model_router` | PASSED | Optimal model selection across `vision`, `reasoning`, `fast_chat`, and explicit model pinning |
| `test_background_tasks_plugins_mcp_and_security` | PASSED | Auto-discovered `system_info` plugin, MCP servers, `/api/tasks/submit`, `block`/`ask_confirmation` policy tokens |
| `test_chat_streaming_and_tools_backward_compat` | PASSED | Inline attachments + SSE `/chat/stream` events + `calculator`, `run_python`, `query_database`, `get_current_datetime`, `generate_image`, `/clear` |
