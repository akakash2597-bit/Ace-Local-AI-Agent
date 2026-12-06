# Ace AI OS — Roadmap

## Completed (v2.0 — AI Operating System Architecture)
- Supervisor `AgentManager` with `IntentClassifier`, `TaskPlanner`, and `ResponseVerifier`
- 8 specialized Worker Agents with strict tool ownership
- Typed Semantic Memory (`semantic_memories` vector search)
- Workspace Intelligence AST graph + Codebase RAG (`code_chunks`)
- Multi-Model Router (`models/registry.json`)
- Asynchronous `BackgroundTaskQueue` with progress & cancellation
- Zero-edit Plugin auto-discovery (`plugins/`) + Local MCP Registry (`core/mcp.py`)
- Permission-level `SecurityManager` + Developer Observability Dashboard (`⚡ Dev`)

## Next Milestones
- **v2.1 — Streaming Multi-Step Plan Visualizer**: Render live step-by-step `PlanStep` progress cards inside the chat stream for complex multi-agent queries.
- **v2.2 — Remote MCP SSE/Stdio Bridge**: Full JSON-RPC stdio subprocess & HTTP SSE transport for external GitHub/Notion/VS Code MCP servers.
- **v2.3 — Whisper.cpp Offline STT**: Replace Google SpeechRecognition network call in `voice.py` with local `faster-whisper` for 100% offline speech-to-text.
- **v2.4 — Hybrid Dense + BM25 Reranker**: Combine optional `nomic-embed-text` Ollama embeddings with BM25 for technical PDF retrieval.
