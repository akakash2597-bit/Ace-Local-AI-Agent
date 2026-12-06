# Ace AI OS — Phase 3 Roadmap (Autonomous AI Engineer)

## Delivered in Phase 3

- **DAG Goal Planning (`autonomous/goal_planner.py`):** Structured task decomposition (`GoalNode`, `GoalDAG`) with cycle detection and priority scheduling.
- **Self-Healing Execution Loop (`autonomous/execution_engine.py`, `autonomous/task_executor.py`):** Automatic Plan → Execute → Observe → Verify → Reflect → Repair → Continue loop with configurable `max_retries`.
- **Secure Terminal Agent (`autonomous/terminal_agent.py`):** 4-tier permissions (`Read`, `SafeWrite`, `ConfirmationRequired`, `Blocked`), stdout/stderr capture, and structured failure classification (`syntax_error`, `zero_division`, `name_error`, `import_error`, `assertion_error`, etc.).
- **Autonomous Debugger (`autonomous/autonomous_debugger.py`):** Stack-trace parsing, root-cause location, targeted code repair, and automated `pytest` re-verification.
- **Project Generator (`autonomous/project_generator.py`):** Complete multi-file runnable project + test generation (`flask_blog`, `rest_api`, `portfolio`, `react_dashboard`, `inventory_system`, `python_app`).
- **Checkpoints, Undo & Resume (`autonomous/checkpoint_manager.py`):** SQLite persistence + file rollback snapshots allowing resume after interruption and step-by-step undo.
- **Hidden-by-Default Task Dashboard (`static/js/task_dashboard.js`):** Collapsible goal tracker inside Dev drawer displaying Goal, Completed/Pending/Current tasks, Retries, Elapsed time, Completion %, Undo, and Resume.

## Next Engineering Milestones (Phase 4 Candidates)

1. **LLM-Assisted Patch Synthesis:** Pair `AutonomousDebugger`'s deterministic AST fixer with local DeepSeek/Qwen Coder diff proposals for arbitrary business-logic bugs when Ollama is active.
2. **Ephemeral Docker / Worktree Sandboxes:** Run long-running generated services inside isolated git worktrees or containers before merging changes into target repositories.
3. **Interactive PR Review & Diff Previews:** Expose visual diff inspection inside the optional Dev drawer before confirming `git commit` / `git push` steps.
4. **Live Server Verification:** Extend `verify_test` nodes to optionally boot generated Flask/React servers, probe HTTP routes, and verify rendered DOM responses cleanly.
