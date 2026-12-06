"""Task Planning Engine generating structured execution plans for complex requests."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from planner.classifier import IntentResult


@dataclass
class PlanStep:
    order: int
    worker: str
    tool: str | None
    action: str
    expected_output: str


@dataclass
class ExecutionPlan:
    goal: str
    skipped: bool
    required_tools: list[str] = field(default_factory=list)
    steps: list[PlanStep] = field(default_factory=list)
    expected_outputs: list[str] = field(default_factory=list)
    risk_level: str = "safe"

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "skipped": self.skipped,
            "required_tools": list(self.required_tools),
            "steps": [asdict(s) for s in self.steps],
            "expected_outputs": list(self.expected_outputs),
            "risk_level": self.risk_level,
        }


class TaskPlanner:
    """Builds structured multi-step execution plans and skips planning for simple requests."""

    _TOOL_BY_INTENT = {
        "math": ["calculator"],
        "weather": ["get_weather"],
        "web_search": ["internet_search"],
        "document_rag": ["search_documents"],
        "vision": ["analyze_image"],
        "media_gen": ["generate_image", "generate_video"],
        "database": ["query_database"],
        "python_exec": ["run_python"],
        "memory": ["remember_fact"],
        "coding": ["codebase_rag", "workspace_indexer"],
        "workspace_intel": ["workspace_indexer"],
        "browser": ["internet_search"],
    }

    def create_plan(self, message: str, intent: IntentResult) -> ExecutionPlan:
        """Skip planning automatically for simple requests; generate structured plan for complex ones."""
        if intent.complexity == "simple":
            tools = [intent.fast_tool] if intent.fast_tool else self._TOOL_BY_INTENT.get(intent.intent, [])
            return ExecutionPlan(
                goal=message[:120],
                skipped=True,
                required_tools=tools,
                steps=[],
                expected_outputs=["Direct grounded response"],
                risk_level="safe",
            )

        lower = message.lower()
        required_tools: list[str] = []
        steps: list[PlanStep] = []
        order = 1

        checks = [
            (("document", "pdf", "notes", "exam"), "DocumentAgent", "search_documents", "Retrieve relevant document chunks"),
            (("code", "file", "workspace", "function", "import"), "CodingAgent", "codebase_rag", "Retrieve relevant codebase snippets"),
            (("database", "sql", "table"), "DatabaseAgent", "query_database", "Query SQLite database"),
            (("python", "script", "compute"), "PythonAgent", "run_python", "Execute Python computation"),
            (("image", "screenshot", "picture"), "VisionAgent", "analyze_image", "Analyze visual content"),
            (("web", "news", "latest", "search"), "ResearchAgent", "internet_search", "Gather verified web sources"),
        ]
        for keywords, worker, tool, expected in checks:
            if any(k in lower for k in keywords):
                required_tools.append(tool)
                steps.append(PlanStep(order=order, worker=worker, tool=tool, action=f"Execute {tool}", expected_output=expected))
                order += 1

        if not steps:
            default_tools = self._TOOL_BY_INTENT.get(intent.intent, [])
            primary_tool = default_tools[0] if default_tools else None
            if primary_tool:
                required_tools.append(primary_tool)
            steps.append(
                PlanStep(
                    order=1,
                    worker=intent.worker_name,
                    tool=primary_tool,
                    action=f"Delegate to {intent.worker_name}",
                    expected_output="Verified domain response",
                )
            )

        steps.append(
            PlanStep(
                order=order,
                worker="Verifier",
                tool=None,
                action="Verify completeness, citations, and accuracy",
                expected_output="High-confidence final answer",
            )
        )

        risk = "ask_confirmation" if any(k in lower for k in ("delete", "drop ", "git push", "shutdown")) else "safe"
        return ExecutionPlan(
            goal=message[:160],
            skipped=False,
            required_tools=required_tools,
            steps=steps,
            expected_outputs=[s.expected_output for s in steps],
            risk_level=risk,
        )
