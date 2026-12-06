"""Task & Code Executor running DAG nodes, repo edits, compile/lint checks, and tests safely."""

from __future__ import annotations

import os
import py_compile
from dataclasses import dataclass, field
from typing import Any

from autonomous.autonomous_debugger import AutonomousDebugger
from autonomous.checkpoint_manager import CheckpointManager
from autonomous.goal_planner import GoalNode
from autonomous.project_generator import build_readme, generate_project_files
from autonomous.terminal_agent import TerminalAgent


@dataclass
class NodeExecutionResult:
    node_id: str
    success: bool
    output: str
    error: str = ""
    snapshot: dict[str, str | None] = field(default_factory=dict)
    touched_files: list[str] = field(default_factory=list)


class TaskExecutor:
    """Executes individual DAG nodes with pre-write snapshots and real verification."""

    def __init__(
        self,
        terminal: TerminalAgent,
        debugger: AutonomousDebugger,
        checkpoints: CheckpointManager,
    ) -> None:
        self.terminal = terminal
        self.debugger = debugger
        self.checkpoints = checkpoints

    @staticmethod
    def read_repository(repo_dir: str, max_files: int = 120) -> dict[str, str]:
        """Code Agent capability: read repository structure & file summaries safely."""
        out: dict[str, str] = {}
        for root, dirs, files in os.walk(repo_dir):
            dirs[:] = [d for d in sorted(dirs) if d not in {".git", "__pycache__", ".pytest_cache", "node_modules", "venv"}]
            for fn in sorted(files):
                if fn.endswith((".py", ".js", ".jsx", ".html", ".css", ".json", ".md", ".txt")):
                    full = os.path.join(root, fn)
                    rel = os.path.relpath(full, repo_dir).replace("\\", "/")
                    try:
                        with open(full, "r", encoding="utf-8", errors="ignore") as f:
                            out[rel] = f.read(6000)
                    except Exception:
                        continue
                    if len(out) >= max_files:
                        return out
        return out

    @staticmethod
    def lint_and_compile_dir(target_dir: str) -> tuple[bool, list[str]]:
        """Compile all Python files in target_dir to catch syntax errors cleanly."""
        errors: list[str] = []
        for root, dirs, files in os.walk(target_dir):
            dirs[:] = [d for d in dirs if d not in {".git", "__pycache__", ".pytest_cache"}]
            for fn in sorted(files):
                if fn.endswith(".py"):
                    full = os.path.join(root, fn)
                    try:
                        py_compile.compile(full, doraise=True)
                    except py_compile.PyCompileError as exc:
                        errors.append(str(exc))
        return (len(errors) == 0), errors

    def execute_node(
        self,
        node: GoalNode,
        *,
        target_dir: str,
        traceback_text: str = "",
        confirm_token: str | None = None,
    ) -> NodeExecutionResult:
        os.makedirs(target_dir, exist_ok=True)
        kind = node.kind

        if kind == "scaffold":
            for sub in ("tests", "templates", "static", "src"):
                if node.payload.get("project_type") in ("flask_blog", "portfolio", "react_dashboard") or sub == "tests":
                    os.makedirs(os.path.join(target_dir, sub), exist_ok=True)
            return NodeExecutionResult(node.id, True, f"Scaffolded project directory at '{target_dir}'.")

        if kind in ("write_code", "modify_code"):
            ptype = str(node.payload.get("project_type") or "python_app")
            goal = str(node.payload.get("goal") or node.task)
            slug = str(node.payload.get("slug") or "ace_app")
            files_map = generate_project_files(ptype, goal, slug)
            abs_targets = [os.path.join(target_dir, rel.replace("/", os.sep)) for rel in files_map]
            snap = self.checkpoints.capture_file_snapshot(abs_targets)
            written: list[str] = []
            for rel, content in files_map.items():
                dest = os.path.join(target_dir, rel.replace("/", os.sep))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, "w", encoding="utf-8") as f:
                    f.write(content)
                written.append(rel)
            return NodeExecutionResult(
                node.id,
                True,
                f"Generated {len(written)} files ({', '.join(written)}).",
                snapshot=snap,
                touched_files=abs_targets,
            )

        if kind == "run_command":
            if node.payload.get("action") == "compile_check":
                ok, errs = self.lint_and_compile_dir(target_dir)
                if ok:
                    return NodeExecutionResult(node.id, True, "All Python modules compiled cleanly with 0 errors.")
                return NodeExecutionResult(node.id, False, "", error="\n".join(errs))

            cmd = str(node.payload.get("command") or "python --version")
            res = self.terminal.run_command(cmd, cwd=target_dir, confirm_token=confirm_token)
            if not res.allowed:
                return NodeExecutionResult(node.id, False, "", error=res.stderr)
            if res.success:
                return NodeExecutionResult(node.id, True, res.stdout or "Command succeeded.")
            return NodeExecutionResult(node.id, False, res.stdout, error=res.stderr or res.failure_kind)

        if kind == "verify_test":
            res = self.terminal.run_pytest("-q", cwd=target_dir)
            combined = f"{res.stdout}\n{res.stderr}".strip()
            if res.success:
                return NodeExecutionResult(node.id, True, combined or "All tests passed.")
            return NodeExecutionResult(node.id, False, res.stdout, error=combined or "Tests failed.")

        if kind == "debug":
            dbg = self.debugger.debug_and_fix(project_dir=target_dir, traceback_text=traceback_text, max_attempts=2)
            if dbg.resolved:
                return NodeExecutionResult(
                    node.id,
                    True,
                    f"Resolved ({dbg.diagnosis.error_type}): {dbg.verification_output}",
                    touched_files=[dbg.patched_file] if dbg.patched_file else [],
                )
            return NodeExecutionResult(
                node.id,
                False,
                dbg.verification_output,
                error=f"{dbg.diagnosis.error_type}: {dbg.diagnosis.error_message}",
            )

        if kind == "docs":
            ptype = str(node.payload.get("project_type") or "python_app")
            goal = str(node.payload.get("goal") or node.task)
            repo_files = list(self.read_repository(target_dir).keys())
            readme_path = os.path.join(target_dir, "README.md")
            snap = self.checkpoints.capture_file_snapshot([readme_path])
            with open(readme_path, "w", encoding="utf-8") as f:
                f.write(build_readme(ptype, goal, repo_files))
            return NodeExecutionResult(
                node.id,
                True,
                f"Generated README.md covering {len(repo_files)} repository files.",
                snapshot=snap,
                touched_files=[readme_path],
            )

        return NodeExecutionResult(node.id, False, "", error=f"Unsupported node kind '{kind}'.")
