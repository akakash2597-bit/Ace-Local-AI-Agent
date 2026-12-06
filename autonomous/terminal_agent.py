"""Secure Terminal Agent with 4-level permissions, stdout/stderr capture, and failure classification."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any

from core.security import SecurityManager


class TerminalPermissionTier(str, Enum):
    READ = "Read"
    SAFE_WRITE = "SafeWrite"
    CONFIRMATION_REQUIRED = "ConfirmationRequired"
    BLOCKED = "Blocked"


@dataclass
class TerminalResult:
    command: str
    cwd: str
    permission_tier: str
    allowed: bool
    requires_confirmation: bool
    confirmation_token: str | None
    returncode: int
    stdout: str
    stderr: str
    duration_ms: float
    failure_kind: str = ""
    suggested_fix: str = ""

    @property
    def success(self) -> bool:
        return self.allowed and self.returncode == 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class TerminalAgent:
    """Executes Python, Git, npm, pip, pytest, and shell commands safely inside a scoped workspace."""

    _BLOCKED_PATTERNS = (
        r"\bformat\s+[a-zA-Z]:",
        r"\bdiskpart\b",
        r"\bshutdown\b",
        r"\brm\s+-rf\s+[/\\]",
        r"\bdel\s+/[sqf]+\s+[a-zA-Z]:\\",
        r"\breg\s+delete\b",
        r"\bmkfs\b",
    )

    _CONFIRM_PATTERNS = (
        r"\bgit\s+push\b",
        r"\bgit\s+reset\s+--hard\b",
        r"\bRemove-Item\b",
        r"\brmdir\b",
        r"\bdel\s+",
        r"\brm\s+",
        r"\breg\s+add\b",
        r"\bnet\s+user\b",
        r"\bsc\s+(?:config|stop|delete)\b",
    )

    _SAFE_WRITE_PREFIXES = (
        "pip install",
        "npm install",
        "git init",
        "git add",
        "git commit",
        "mkdir",
        "touch",
    )

    def __init__(self, security: SecurityManager, workspace_root: str) -> None:
        self.security = security
        self.workspace_root = os.path.abspath(workspace_root)

    def classify_permission(self, command: str) -> TerminalPermissionTier:
        cmd = (command or "").strip()
        for pat in self._BLOCKED_PATTERNS:
            if re.search(pat, cmd, re.IGNORECASE):
                return TerminalPermissionTier.BLOCKED
        for pat in self._CONFIRM_PATTERNS:
            if re.search(pat, cmd, re.IGNORECASE):
                return TerminalPermissionTier.CONFIRMATION_REQUIRED
        low = cmd.lower()
        if any(low.startswith(p) for p in self._SAFE_WRITE_PREFIXES):
            return TerminalPermissionTier.SAFE_WRITE
        if re.match(r"^(?:python(?:\s+-m)?\s+(?:pytest|py_compile|unittest)|git\s+(?:status|log|diff)|dir\b|ls\b|pip\s+list|npm\s+-v)", low):
            return TerminalPermissionTier.READ
        return TerminalPermissionTier.SAFE_WRITE

    @staticmethod
    def classify_failure(stdout: str, stderr: str, returncode: int) -> tuple[str, str]:
        if returncode == 0:
            return "", ""
        combined = f"{stderr}\n{stdout}"
        if "SyntaxError" in combined:
            return "syntax_error", "Check the reported file and line for a missing colon, bracket, or invalid syntax."
        if "IndentationError" in combined:
            return "indentation_error", "Normalize 4-space indentation around the failing block."
        if "ModuleNotFoundError" in combined or "ImportError" in combined:
            m = re.search(r"No module named ['\"]([^'\"]+)['\"]", combined)
            pkg = m.group(1) if m else "missing dependency"
            return "import_error", f"Install '{pkg}' or correct the local module import path."
        if "NameError" in combined:
            return "name_error", "Define or import the missing symbol before referencing it."
        if "ZeroDivisionError" in combined:
            return "zero_division", "Add a guard checking denominator != 0 before dividing."
        if "AssertionError" in combined or "FAILED" in combined:
            return "assertion_error", "Inspect the failing assertion in the test output and fix the implementation logic."
        if "TypeError" in combined:
            return "type_error", "Check function signature and argument types at the failing call site."
        if "PermissionError" in combined or "Access is denied" in combined:
            return "permission_denied", "Ensure target files are inside the writable project workspace and not locked."
        if "is not recognized" in combined or "not found" in combined.lower():
            return "command_not_found", "Verify the requested binary/tool is installed and on PATH."
        return "nonzero_exit", "Inspect stderr output and repair the failing statement."

    def run_command(
        self,
        command: str,
        *,
        cwd: str | None = None,
        timeout: int = 30,
        confirm_token: str | None = None,
    ) -> TerminalResult:
        t0 = time.perf_counter()
        target_cwd = os.path.abspath(cwd or self.workspace_root)
        os.makedirs(target_cwd, exist_ok=True)
        tier = self.classify_permission(command)

        if tier == TerminalPermissionTier.BLOCKED:
            return TerminalResult(
                command=command, cwd=target_cwd, permission_tier=tier.value,
                allowed=False, requires_confirmation=False, confirmation_token=None,
                returncode=-1, stdout="", stderr="Command blocked by Ace safe execution policy.",
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                failure_kind="blocked", suggested_fix="Remove destructive OS/disk command.",
            )

        if tier == TerminalPermissionTier.CONFIRMATION_REQUIRED:
            if not self.security.consume_approved(confirm_token):
                tok = self.security.issue_confirmation("terminal_command", {"command": command, "cwd": target_cwd})
                return TerminalResult(
                    command=command, cwd=target_cwd, permission_tier=tier.value,
                    allowed=False, requires_confirmation=True, confirmation_token=tok,
                    returncode=-1, stdout="",
                    stderr=f"Confirmation required before executing destructive command: {command}",
                    duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    failure_kind="confirmation_required", suggested_fix="Approve confirmation token to continue.",
                )

        try:
            args = shlex.split(command, posix=(os.name != "nt"))
            # Rewrite bare 'python' or 'pytest' to the active interpreter for virtualenv portability
            if args:
                head = args[0].lower()
                if head == "python":
                    args[0] = sys.executable
                elif head == "pytest":
                    args = [sys.executable, "-m", "pytest", *args[1:]]
                elif head == "pip":
                    args = [sys.executable, "-m", "pip", *args[1:]]

            proc = subprocess.run(
                args,
                cwd=target_cwd,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            dur = round((time.perf_counter() - t0) * 1000.0, 2)
            fkind, fix = self.classify_failure(proc.stdout, proc.stderr, proc.returncode)
            return TerminalResult(
                command=command, cwd=target_cwd, permission_tier=tier.value,
                allowed=True, requires_confirmation=False, confirmation_token=None,
                returncode=proc.returncode, stdout=proc.stdout.strip(), stderr=proc.stderr.strip(),
                duration_ms=dur, failure_kind=fkind, suggested_fix=fix,
            )
        except Exception as exc:
            dur = round((time.perf_counter() - t0) * 1000.0, 2)
            return TerminalResult(
                command=command, cwd=target_cwd, permission_tier=tier.value,
                allowed=True, requires_confirmation=False, confirmation_token=None,
                returncode=1, stdout="", stderr=str(exc), duration_ms=dur,
                failure_kind="execution_exception", suggested_fix="Check command syntax and executable availability.",
            )

    def run_python(self, script_or_args: str, cwd: str | None = None, is_inline: bool = False) -> TerminalResult:
        if is_inline:
            t0 = time.perf_counter()
            target_cwd = os.path.abspath(cwd or self.workspace_root)
            os.makedirs(target_cwd, exist_ok=True)
            proc = subprocess.run([sys.executable, "-c", script_or_args], cwd=target_cwd, capture_output=True, text=True, timeout=20)
            dur = round((time.perf_counter() - t0) * 1000.0, 2)
            fkind, fix = self.classify_failure(proc.stdout, proc.stderr, proc.returncode)
            return TerminalResult(
                command=f"{sys.executable} -c ...", cwd=target_cwd, permission_tier=TerminalPermissionTier.READ.value,
                allowed=True, requires_confirmation=False, confirmation_token=None,
                returncode=proc.returncode, stdout=proc.stdout.strip(), stderr=proc.stderr.strip(),
                duration_ms=dur, failure_kind=fkind, suggested_fix=fix,
            )
        return self.run_command(f"python {script_or_args}", cwd=cwd)

    def run_pytest(self, extra_args: str = "-q", cwd: str | None = None) -> TerminalResult:
        return self.run_command(f"python -m pytest {extra_args}".strip(), cwd=cwd)

    def run_git(self, git_args: str, cwd: str | None = None, confirm_token: str | None = None) -> TerminalResult:
        return self.run_command(f"git {git_args}", cwd=cwd, confirm_token=confirm_token)

    def run_pip(self, pip_args: str, cwd: str | None = None) -> TerminalResult:
        return self.run_command(f"pip {pip_args}", cwd=cwd)

    def run_npm(self, npm_args: str, cwd: str | None = None) -> TerminalResult:
        return self.run_command(f"npm {npm_args}", cwd=cwd)
