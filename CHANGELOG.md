# Changelog

## [2.0.0] — 2026-12-06 (AI Operating System Architecture)
### Added
- **Supervisor & Worker Agents (`agents/`)**: `AgentManager` orchestrating `ResearchAgent`, `CodingAgent`, `VisionAgent`, `DocumentAgent`, `DatabaseAgent`, `PythonAgent`, `MemoryAgent`, and `BrowserAgent`.
- **Planning & Verification (`planner/`)**: `IntentClassifier`, `TaskPlanner` (auto-skipping simple queries), and `ResponseVerifier` with self-correction & fallbacks.
- **Workspace Intelligence & Codebase RAG (`rag/`)**: AST dependency graph (`WorkspaceIndexer`) and symbol-level source chunk retrieval (`CodebaseRAG`).
- **Typed Semantic Memory (`memory/`)**: 7 memory types with deterministic 128-dim vector search in `agent_data.db`.
- **Multi-Model Router (`models/`)**: Config-driven routing across coding, vision, reasoning, fast chat, and summarization models.
- **Core OS Services (`core/`)**: Dependency injection (`AppContainer`), `BackgroundTaskQueue`, `CacheManager`, `SecurityManager` (4 permission levels), `TelemetryCollector`, `MCPRegistry`, and structured JSON logging (`logs/ace.log`).
- **Plugin System (`plugins/`)**: Auto-discovery of `manifest.json` + `plugin.py` + `permissions.json` with built-in `system_info` plugin.
- **Developer Observability Dashboard (`static/js/dashboard.js`)**: Live RAM, CPU, model latency, tokens/sec, active agent/task, queue controls, and workspace inspector.

### Changed
- Refactored monolithic `tools.py`, `server.py`, and `templates/index.html` into modular packages (`tools/`, `api/`, `ui/`, `static/css/app.css`, `static/js/app.js`, `static/js/dashboard.js`) with every file kept under ~500 lines while preserving 100% backward compatibility.

## [1.x] — 2026-12-05 / 2026-12-06
- Custom `ace:latest` (`qwen2.5:3b`) + `moondream` CPU optimization for Ryzen 5 7520U.
- Zero-VRAM `generate_image` & `generate_video`, inline `/chat/attach`, BM25 + Exam-POV RAG, WebGL2 `LineSpiral` background, and AK branding.
