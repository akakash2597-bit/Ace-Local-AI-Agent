"""Autonomous Execution Engine running Plan -> Execute -> Observe -> Verify -> Reflect -> Repair -> Continue."""

from __future__ import annotations

import os
import time
from typing import Any

from autonomous.autonomous_debugger import AutonomousDebugger
from autonomous.checkpoint_manager import CheckpointManager
from autonomous.goal_planner import GoalDAG, GoalNode, GoalPlanner
from autonomous.task_executor import NodeExecutionResult, TaskExecutor
from core.event_bus import EventBus


class AutonomousExecutionEngine:
    """Executes DAG goals with self-healing retries, SQLite checkpoints, resume, and undo."""

    def __init__(
        self,
        *,
        planner: GoalPlanner,
        executor: TaskExecutor,
        debugger: AutonomousDebugger,
        checkpoints: CheckpointManager,
        projects_root: str,
        event_bus: EventBus | None = None,
        max_retries: int = 3,
    ) -> None:
        self.planner = planner
        self.executor = executor
        self.debugger = debugger
        self.checkpoints = checkpoints
        self.projects_root = os.path.abspath(projects_root)
        self.event_bus = event_bus
        self.max_retries = max(1, int(max_retries))

    def _run_dag(
        self,
        *,
        goal_id: str,
        dag: GoalDAG,
        target_dir: str,
        completed: list[str],
        initial_retries: int = 0,
        traceback_text: str = "",
        confirm_token: str | None = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        total_nodes = max(1, len(dag.nodes))
        completed_set = set(completed)
        retries = initial_retries
        repair_attempts = 0
        repair_successes = 0
        logs: list[dict[str, Any]] = []
        last_error: str | None = None

        while len(completed_set) < len(dag.nodes):
            ready = dag.ready_nodes(completed_set)
            if not ready:
                last_error = "DAG stalled: unresolved dependencies."
                break
            node: GoalNode = ready[0]
            remaining_ids = [n.id for n in dag.nodes if n.id not in completed_set]

            res: NodeExecutionResult = self.executor.execute_node(
                node,
                target_dir=target_dir,
                traceback_text=traceback_text,
                confirm_token=confirm_token,
            )

            # Self-healing Reflect -> Repair -> Retry loop when node fails
            node_retries = 0
            while not res.success and node_retries < self.max_retries:
                node_retries += 1
                retries += 1
                repair_attempts += 1
                err_log = res.error or res.output
                dbg = self.debugger.debug_and_fix(project_dir=target_dir, traceback_text=err_log, max_attempts=1)
                if dbg.resolved:
                    repair_successes += 1
                res = self.executor.execute_node(
                    node,
                    target_dir=target_dir,
                    traceback_text=traceback_text,
                    confirm_token=confirm_token,
                )

            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            if res.success:
                completed.append(node.id)
                completed_set.add(node.id)
                remaining_after = [n.id for n in dag.nodes if n.id not in completed_set]
                pct = round((len(completed_set) / total_nodes) * 100.0, 2)
                g_status = "completed" if not remaining_after else "running"
                self.checkpoints.save_checkpoint(
                    goal_id=goal_id,
                    node_id=node.id,
                    node_status="completed",
                    goal_status=g_status,
                    completed_nodes=completed,
                    current_node=remaining_after[0] if remaining_after else None,
                    pending_nodes=remaining_after,
                    retries=retries,
                    elapsed_ms=elapsed_ms,
                    completion_percent=pct,
                    output_summary=res.output,
                    file_snapshot=res.snapshot,
                )
                logs.append({"node_id": node.id, "task": node.task, "status": "completed", "output": res.output})
            else:
                last_error = res.error or "Task failed after self-healing retries."
                pct = round((len(completed_set) / total_nodes) * 100.0, 2)
                self.checkpoints.save_checkpoint(
                    goal_id=goal_id,
                    node_id=node.id,
                    node_status="failed",
                    goal_status="failed",
                    completed_nodes=completed,
                    current_node=node.id,
                    pending_nodes=remaining_ids,
                    retries=retries,
                    elapsed_ms=elapsed_ms,
                    completion_percent=pct,
                    output_summary=last_error,
                    file_snapshot=res.snapshot,
                    last_error=last_error,
                )
                logs.append({"node_id": node.id, "task": node.task, "status": "failed", "error": last_error})
                break

        total_elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        goal_state = self.checkpoints.get_goal(goal_id) or {}
        return {
            "goal_id": goal_id,
            "goal": dag.goal,
            "project_type": dag.project_type,
            "target_dir": target_dir,
            "status": "completed" if len(completed_set) == len(dag.nodes) else "failed",
            "completed_tasks": list(completed),
            "pending_tasks": [n.id for n in dag.nodes if n.id not in completed_set],
            "retries": retries,
            "repair_attempts": repair_attempts,
            "repair_successes": repair_successes,
            "elapsed_ms": total_elapsed_ms,
            "completion_percent": goal_state.get("completion_percent", 0.0),
            "logs": logs,
            "last_error": last_error,
        }

    def execute_goal(
        self,
        goal: str,
        *,
        target_dir: str | None = None,
        traceback_text: str = "",
        confirm_token: str | None = None,
    ) -> dict[str, Any]:
        dag = self.planner.create_dag(goal, target_dir=target_dir)
        dest_dir = os.path.abspath(target_dir or os.path.join(self.projects_root, dag.project_slug))
        goal_id = self.checkpoints.create_goal(
            goal_text=goal,
            project_type=dag.project_type,
            target_dir=dest_dir,
            dag_dict=dag.to_dict(),
        )
        return self._run_dag(
            goal_id=goal_id,
            dag=dag,
            target_dir=dest_dir,
            completed=[],
            traceback_text=traceback_text,
            confirm_token=confirm_token,
        )

    def resume_goal(self, goal_id: str, confirm_token: str | None = None) -> dict[str, Any]:
        state = self.checkpoints.get_goal(goal_id)
        if not state:
            return {"status": "failed", "error": f"Goal '{goal_id}' not found."}
        dag = GoalDAG.from_dict(state["dag"])
        return self._run_dag(
            goal_id=goal_id,
            dag=dag,
            target_dir=state["target_dir"],
            completed=list(state["completed_nodes"]),
            initial_retries=int(state.get("retries") or 0),
            confirm_token=confirm_token,
        )

    def undo_last_step(self, goal_id: str) -> dict[str, Any]:
        return self.checkpoints.undo_last_step(goal_id)

    def get_status(self, goal_id: str) -> dict[str, Any] | None:
        return self.checkpoints.get_goal(goal_id)

    def list_goals(self, limit: int = 30) -> list[dict[str, Any]]:
        return self.checkpoints.list_goals(limit=limit)
