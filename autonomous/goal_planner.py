"""Goal Planner converting autonomous engineering goals into validated Directed Acyclic Graphs (DAGs)."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class GoalNode:
    """Single executable node inside an autonomous GoalDAG."""

    id: str
    task: str
    kind: str  # "scaffold" | "write_code" | "modify_code" | "run_command" | "verify_test" | "debug" | "docs"
    dependencies: list[str] = field(default_factory=list)
    priority: int = 1
    expected_output: str = ""
    verification_step: str = ""
    retry_strategy: str = "self_heal_repair"
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class GoalDAG:
    """Directed Acyclic Graph representing a decomposed autonomous goal."""

    goal: str
    project_type: str
    project_slug: str
    nodes: list[GoalNode] = field(default_factory=list)

    def validate_acyclic(self) -> None:
        """Verify there are no missing dependencies or cycles (raises ValueError on invalid DAG)."""
        by_id = {n.id: n for n in self.nodes}
        for n in self.nodes:
            for dep in n.dependencies:
                if dep not in by_id:
                    raise ValueError(f"Node '{n.id}' references unknown dependency '{dep}'.")

        visiting: set[str] = set()
        visited: set[str] = set()

        def dfs(nid: str) -> None:
            if nid in visited:
                return
            if nid in visiting:
                raise ValueError(f"Cycle detected involving node '{nid}'.")
            visiting.add(nid)
            for dep in by_id[nid].dependencies:
                dfs(dep)
            visiting.remove(nid)
            visited.add(nid)

        for n in self.nodes:
            dfs(n.id)

    def topological_order(self) -> list[GoalNode]:
        """Return nodes in deterministic dependency + priority order."""
        self.validate_acyclic()
        by_id = {n.id: n for n in self.nodes}
        completed: set[str] = set()
        ordered: list[GoalNode] = []
        while len(ordered) < len(self.nodes):
            ready = [
                n for n in self.nodes
                if n.id not in completed and all(d in completed for d in n.dependencies)
            ]
            ready.sort(key=lambda x: (x.priority, x.id))
            if not ready:
                raise ValueError("Unable to resolve topological order.")
            nxt = ready[0]
            ordered.append(nxt)
            completed.add(nxt.id)
        return ordered

    def ready_nodes(self, completed_ids: set[str]) -> list[GoalNode]:
        """Return uncompleted nodes whose dependencies are all satisfied, sorted by priority."""
        ready = [
            n for n in self.nodes
            if n.id not in completed_ids and all(d in completed_ids for d in n.dependencies)
        ]
        ready.sort(key=lambda x: (x.priority, x.id))
        return ready

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "project_type": self.project_type,
            "project_slug": self.project_slug,
            "nodes": [n.to_dict() for n in self.nodes],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GoalDAG:
        return cls(
            goal=str(data.get("goal") or ""),
            project_type=str(data.get("project_type") or "python_app"),
            project_slug=str(data.get("project_slug") or "ace_project"),
            nodes=[GoalNode(**n) for n in data.get("nodes", [])],
        )


class GoalPlanner:
    """Decomposes high-level engineering goals into structured executable DAGs."""

    @staticmethod
    def _slugify(text: str) -> str:
        words = re.findall(r"[a-z0-9]+", (text or "").lower())
        stop = {"create", "build", "generate", "make", "a", "an", "the", "with", "for", "autonomous", "project"}
        kept = [w for w in words if w not in stop][:4]
        return "_".join(kept) or "ace_app"

    @staticmethod
    def detect_project_type(goal: str) -> str:
        low = (goal or "").lower()
        if any(k in low for k in ("stack trace", "traceback", "debug ", "fix bug", "failing test")):
            return "debug_fix"
        if "blog" in low and ("flask" in low or "website" in low or "web" in low):
            return "flask_blog"
        if any(k in low for k in ("rest api", "api service", "fastapi", "flask api", "crud api")):
            return "rest_api"
        if "portfolio" in low:
            return "portfolio"
        if "react" in low and ("dashboard" in low or "app" in low or "ui" in low):
            return "react_dashboard"
        if "inventory" in low:
            return "inventory_system"
        if any(k in low for k in ("refactor", "add module", "modify ", "lint", "existing repo")):
            return "code_modification"
        return "python_app"

    def create_dag(self, goal: str, target_dir: str | None = None) -> GoalDAG:
        ptype = self.detect_project_type(goal)
        slug = self._slugify(goal)
        base_payload = {"target_dir": target_dir or "", "project_type": ptype, "goal": goal}

        if ptype == "debug_fix":
            nodes = [
                GoalNode(
                    id="n1_analyze",
                    task="Inspect traceback and locate root cause",
                    kind="debug",
                    dependencies=[],
                    priority=1,
                    expected_output="Root cause file path and diagnosis",
                    verification_step="Verify diagnosis contains target file and error type",
                    retry_strategy="self_heal_repair",
                    payload={**base_payload, "mode": "diagnose_and_fix"},
                ),
                GoalNode(
                    id="n2_verify_tests",
                    task="Run pytest to verify issue resolved",
                    kind="verify_test",
                    dependencies=["n1_analyze"],
                    priority=2,
                    expected_output="All tests pass cleanly",
                    verification_step="pytest exit code == 0",
                    retry_strategy="self_heal_repair",
                    payload={**base_payload, "command": "python -m pytest -q"},
                ),
            ]
        else:
            nodes = [
                GoalNode(
                    id="n1_scaffold",
                    task=f"Create directory structure for {slug}",
                    kind="scaffold",
                    dependencies=[],
                    priority=1,
                    expected_output="Project directories created on disk",
                    verification_step="Target directory exists",
                    retry_strategy="recreate_directory",
                    payload=dict(base_payload),
                ),
                GoalNode(
                    id="n2_generate_code",
                    task=f"Generate {ptype} application modules & tests",
                    kind="write_code",
                    dependencies=["n1_scaffold"],
                    priority=2,
                    expected_output="Runnable application files and unit tests written",
                    verification_step="Generated files exist and compile cleanly",
                    retry_strategy="regenerate_module",
                    payload=dict(base_payload),
                ),
                GoalNode(
                    id="n3_compile_check",
                    task="Syntax & lint check generated Python code",
                    kind="run_command",
                    dependencies=["n2_generate_code"],
                    priority=3,
                    expected_output="Zero syntax or import errors",
                    verification_step="py_compile succeeds with exit code 0",
                    retry_strategy="self_heal_repair",
                    payload={**base_payload, "action": "compile_check"},
                ),
                GoalNode(
                    id="n4_run_tests",
                    task="Execute project automated test suite",
                    kind="verify_test",
                    dependencies=["n3_compile_check"],
                    priority=4,
                    expected_output="All generated unit tests pass",
                    verification_step="pytest passes with 0 failures",
                    retry_strategy="self_heal_repair",
                    payload={**base_payload, "action": "run_tests"},
                ),
                GoalNode(
                    id="n5_docs",
                    task="Generate README and project delivery summary",
                    kind="docs",
                    dependencies=["n4_run_tests"],
                    priority=5,
                    expected_output="README.md written and verified",
                    verification_step="README.md exists and is non-empty",
                    retry_strategy="regenerate_module",
                    payload=dict(base_payload),
                ),
            ]

        dag = GoalDAG(goal=goal, project_type=ptype, project_slug=slug, nodes=nodes)
        dag.validate_acyclic()
        return dag
