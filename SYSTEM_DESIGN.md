# Ace AI OS — System Design

## 1. Request Lifecycle & Supervisor Pipeline

Every `/chat` and `/chat/stream` request flows deterministically through the `AgentManager`:

1. **Intent Classification (`IntentClassifier`)**: Inspects inline attachments (`uploads_temp/`), slash commands (`/calc`, `/imagine`, `/video`, etc.), direct tool mentions, pure math expressions, workspace structural questions, and multi-step indicators to emit `IntentResult(intent, complexity, worker_name, model_task_type, fast_tool)`.
2. **Task Planning (`TaskPlanner`)**:
   - *Simple requests*: Planning is skipped (`skipped=True`) to eliminate unnecessary latency.
   - *Complex requests*: Generates an `ExecutionPlan` detailing `goal`, `required_tools`, ordered `PlanStep`s, `expected_outputs`, and `risk_level`.
3. **Security Gate (`SecurityManager`)**: Evaluates tool name and arguments against `config/permissions.json`:
   - `SAFE`: Executes immediately.
   - `ASK_CONFIRMATION` / `DANGEROUS`: Issues a short-lived `confirmation_token` (`POST /api/security/confirm`) and pauses execution until the user approves in the UI.
   - `BLOCK`: Rejects destructive system actions (e.g., `shutdown /s`, `rm -rf /`).
4. **Scoped Worker Execution**: Each of the 8 Worker Agents owns only its designated tools. `CodingAgent` combines `WorkspaceIndexer` (AST imports, routes, SQL tables) and `CodebaseRAG` (top-K symbol chunks) so coding queries never load the entire repository into context.
5. **Self-Correcting Verification (`ResponseVerifier`)**: Checks every tool output for errors, emptiness, or low confidence, invoking automatic fallback (e.g., `workspace_indexer` when document chunks miss) and verifying the final LLM reply against local-access refusal regressions.

## 2. Memory & Context Window Budget

- **Recent Window**: `AgentManager._prepare_context` keeps `[system_prompt] + last 10 user turns`.
- **Semantic Memory**: `SemanticMemoryManager` embeds messages into 128-dim L2-normalized vectors in `semantic_memories` tagged by `conversation`, `preference`, `project`, `skill`, `coding_style`, `fact`, and `recent_context`, injecting only the top-4 relevant entries (`<= 900` chars) per turn.

## 3. Lazy Startup & Caching

- `AppContainer` submits workspace AST & codebase vector indexing to `BackgroundTaskQueue` on startup rather than blocking server boot, keeping startup well under 2 seconds.
- `CacheManager` maintains bounded LRU+TTL caches across responses, prompts, documents, and SQLite queries.

## 4. Extensibility (Plugins & Local MCP)

- **Plugins**: Dropping a folder into `plugins/<name>/` with `manifest.json`, `plugin.py` (`register()`), and `permissions.json` auto-registers tools with zero edits to `server.py`.
- **MCP**: `MCPRegistry` registers built-in adapters (`filesystem`, `sqlite`, `github`, `docker`, `vscode`, `notion`) and reads `config/mcp_servers.json` + `POST /api/mcp/register` dynamically.
