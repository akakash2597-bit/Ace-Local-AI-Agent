# Ace AI OS — Quality & Observability Report

## Internal Quality Scoring Model (`planner/quality.py`)

Every response is scored internally across 5 normalized metrics (composite `0–100`) and stored in `request_logs` inside `agent_data.db` (`memory/store.py`) and `TelemetryCollector` (`core/observability.py`). Users receive only the clean, grounded answer.

| Dimension | Weight | Evaluation Criteria |
| --- | ---: | --- |
| Accuracy | 28% | Grounded tool outputs for `LIVE_KNOWLEDGE`; zero empty/refusal answers |
| Relevance | 24% | Keyword & contextual alignment between user query and final output |
| Confidence | 20% | `ResponseVerifier` confidence score minus retry penalties |
| Latency | 14% | Evaluated against `<2s` chat, `<4s` tool call, `<5s` RAG SLAs |
| Tool Correctness | 14% | Exact domain tool/worker match & verified execution success |

## Measured Benchmark Quality & Retry Summary (400 Queries)

From `benchmarks/run_benchmarks.py`:

| Benchmark Group | Avg Quality Score (0–100) | Failure Rate | Retries Recorded |
| --- | ---: | ---: | ---: |
| `factual_live` (100 queries) | **94.12** | 0.0% | 0 |
| `coding` (100 queries) | **93.44** | 0.0% | 52 |
| `weather` (100 queries) | **94.12** | 0.0% | 0 |
| `workspace` (100 queries) | **95.57** | 0.0% | 0 |

## SQLite Observability Schema (`request_logs`)

Every request records: `session_id`, `query_preview`, `intent`, `knowledge_mode`, `selected_agent`, `selected_tool`, `latency_ms`, `model_used`, `tokens_est`, `retries`, `success`, `failure_reason`, `quality_score`, `quality_json`, and `created_at`. Live inspection is exposed via `GET /api/observability/logs` and aggregated in `GET /api/metrics`.
