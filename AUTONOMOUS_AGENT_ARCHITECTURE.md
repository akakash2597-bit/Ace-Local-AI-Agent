# Ace AI OS — Autonomous Agent Architecture (Phase 3)

## Plan → Execute → Observe → Verify → Reflect → Repair Loop

```text
User Goal (e.g. "Create a Flask Blog Website" or /build)
  │
  ▼
1. GoalPlanner (autonomous/goal_planner.py)
  ├─ Decomposes goal into GoalDAG (GoalNode list with dependencies, priority,
  │  expected_output, verification_step, retry_strategy)
  └─ Validates acyclicity & topological execution order
  │
  ▼
2. AutonomousExecutionEngine (autonomous/execution_engine.py)
  ├─ Creates persistent goal record via CheckpointManager
  └─ For each ready GoalNode:
        ├─ TaskExecutor (autonomous/task_executor.py)
        │     ├─ Captures pre-write file snapshot for rollback
        │     ├─ Scaffolds dirs / generates multi-file project (project_generator.py)
        │     ├─ Runs compile/lint checks & commands via TerminalAgent
        │     └─ Runs pytest / verification tests
        ├─ On Failure ──▶ Self-Healing Loop (up to max_retries = 3):
        │     ├─ AutonomousDebugger reads traceback/logs
        │     ├─ Locates root cause file & line
        │     ├─ Applies targeted AST/code repair & re-runs pytest
        │     └─ Retries failed node cleanly
        └─ CheckpointManager (autonomous/checkpoint_manager.py)
              ├─ Saves node status, completed/pending lists, completion_percent, file snapshots
              └─ Supports resume_goal() and undo_last_step() rollback
```

## Safe Execution & Permission Tiers (`autonomous/terminal_agent.py`)

| Tier | Policy Behavior | Examples |
| --- | --- | --- |
| `Read` | Executed directly in scoped workspace | `pytest`, `py_compile`, `git status`, `git log`, `pip list` |
| `SafeWrite` | Allowed inside project directory with checkpoint snapshot | File generation, `mkdir`, `git init`, `git add`, `git commit`, `pip install` |
| `ConfirmationRequired` | Returns HTTP `202` + token; requires `/api/security/confirm` | `git push`, `del`, `rm`, `rmdir`, `Remove-Item`, `reg add` |
| `Blocked` | Rejected immediately (HTTP `403`) | `shutdown`, `format`, `diskpart`, `rm -rf /`, `reg delete` |

## API & Optional Dashboard Integration

- Blueprint: [autonomous_routes.py](file:///c:/Users/KEERTHI%20PRIYA/AI-Agent/api/autonomous_routes.py) exposing `/api/autonomous/run`, `/api/autonomous/goals`, `/api/autonomous/goals/<goal_id>`, `/api/autonomous/goals/<goal_id>/resume`, `/api/autonomous/goals/<goal_id>/undo`, `/api/autonomous/debug`, and `/api/autonomous/terminal`.
- Optional UI panel: [task_dashboard.js](file:///c:/Users/KEERTHI%20PRIYA/AI-Agent/static/js/task_dashboard.js) mounted inside `#devDrawer` as a collapsed `<details>` block (hidden by default; preserves chat UI and layout).
