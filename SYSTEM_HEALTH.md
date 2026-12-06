# Ace AI OS — System Health Report

Captured live from `GET /api/health/detailed` (`core/health.py` / `HealthMonitor`):

- **Overall Status:** `Healthy`
- **Checked At:** `2026-12-06T14:30:20.830190+00:00`
- **Container Cold Boot Time:** `37.3ms` (`AppContainer`)

## Component Matrix

| Component | Status | Live Telemetry / Details |
| --- | --- | --- |
| Ollama Engine | **Healthy** | Installed models: `moondream:latest`, `ace:latest`, `qwen2.5:3b` (`loaded_models: []` at idle prior to first turn; kept resident 15m during active use) |
| System Memory (RAM) | **Healthy** | `13.34 GB` / `15.28 GB` (`87.3%`) |
| CPU | **Healthy** | `42.7%` utilization |
| VRAM / Accelerator | **Healthy** | `CPU + Shared System RAM` (`ollama_vram_used_mb: 0.0`) |
| Database (`agent_data.db`) | **Healthy** | `sessions: 1`, `chat_history: 0`, `user_facts: 4`, `semantic_memories: 750`, `code_chunks: 383`, `request_logs: 720` |
| Weather Tool | **Healthy** | Provider: `wttr.in` |
| Search Tool | **Healthy** | Provider: `DuckDuckGo (ddgs)` |
| Workspace Index | **Healthy** | `77` indexed project files, `397` dependency edges, `cached: true` |
| Embedding DB | **Healthy** | `1133` total stored vectors (`750` semantic memories + `383` AST code chunks) |

## Monitoring Endpoints

- `GET /health` — Backward-compatible health check including `overall_status`, `loaded_models`, and component states.
- `GET /api/health/detailed` — On-demand live `HealthMonitor.run_check_now()` payload across all 9 subsystems (`Healthy` / `Warning` / `Offline`).
- `GET /api/metrics` — Real-time RAM, CPU, latency, tok/s, failure rate, retries, average quality score, cache stats, and task queue length.
