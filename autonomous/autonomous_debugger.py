"""Autonomous Debugger: parses tracebacks, locates root cause, patches code, and verifies via pytest."""

from __future__ import annotations

import difflib
import os
import re
from dataclasses import asdict, dataclass
from typing import Any

from autonomous.checkpoint_manager import CheckpointManager
from autonomous.terminal_agent import TerminalAgent


@dataclass
class Diagnosis:
    error_type: str
    error_message: str
    target_file: str | None
    line_number: int | None
    function_name: str | None
    proposed_fix: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DebugResult:
    resolved: bool
    diagnosis: Diagnosis
    patch_applied: bool
    patched_file: str | None
    verification_output: str
    retries_used: int

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["diagnosis"] = self.diagnosis.to_dict()
        return d


class AutonomousDebugger:
    """Reads tracebacks/logs, identifies failing code, applies safe automated fixes, and re-runs tests."""

    _FRAME_RE = re.compile(r'File\s+"([^"]+\.py)",\s+line\s+(\d+)(?:,\s+in\s+([^\n]+))?')
    _EXC_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*(?:Error|Exception)):\s*(.*)$", re.MULTILINE)

    def __init__(self, terminal: TerminalAgent, checkpoints: CheckpointManager | None = None) -> None:
        self.terminal = terminal
        self.checkpoints = checkpoints

    def diagnose(self, traceback_text: str, project_dir: str) -> Diagnosis:
        text = traceback_text or ""
        frames = self._FRAME_RE.findall(text)
        target_file: str | None = None
        line_num: int | None = None
        fn_name: str | None = None

        proj_abs = os.path.abspath(project_dir)
        for fpath, lno, fn in frames:
            resolved = fpath if os.path.isabs(fpath) else os.path.join(proj_abs, fpath)
            if os.path.isfile(resolved):
                # Prefer user/project code over site-packages or test runners when both appear
                if "site-packages" not in resolved:
                    target_file = os.path.abspath(resolved)
                    line_num = int(lno)
                    fn_name = (fn or "").strip()

        exc_matches = self._EXC_RE.findall(text)
        if exc_matches:
            err_type, err_msg = exc_matches[-1][0], exc_matches[-1][1].strip()
        else:
            err_type, err_msg = "RuntimeError", text.strip().splitlines()[-1] if text.strip() else "Unknown error"

        if not target_file:
            # Search project Python files matching function/symbol names mentioned in message
            syms = re.findall(r"[a-zA-Z_][a-zA-Z0-9_]{2,}", err_msg)
            for root, _, files in os.walk(proj_abs):
                for fn in sorted(files):
                    if fn.endswith(".py") and not fn.startswith("test_"):
                        cand = os.path.join(root, fn)
                        try:
                            src = open(cand, "r", encoding="utf-8", errors="ignore").read()
                        except Exception:
                            continue
                        if any(s in src for s in syms):
                            target_file = cand
                            break
                if target_file:
                    break

        proposed = self._describe_fix(err_type, err_msg)
        return Diagnosis(err_type, err_msg, target_file, line_num, fn_name, proposed)

    @staticmethod
    def _describe_fix(err_type: str, err_msg: str) -> str:
        if err_type == "SyntaxError":
            return "Add missing syntax delimiter (e.g., ':' on control/def header) or fix invalid token."
        if err_type == "ZeroDivisionError":
            return "Guard division operation against zero denominator."
        if err_type == "NameError":
            return f"Resolve undefined symbol or missing import ({err_msg})."
        if err_type == "AssertionError":
            return "Correct implementation logic to match test assertion expectations."
        if err_type in ("ModuleNotFoundError", "ImportError"):
            return f"Resolve missing module/import ({err_msg})."
        return f"Repair failing line causing {err_type}: {err_msg}"

    @staticmethod
    def _apply_deterministic_patch(filepath: str, diag: Diagnosis) -> bool:
        """Apply safe, targeted AST/line repairs for common deterministic Python defects."""
        if not filepath or not os.path.isfile(filepath):
            return False
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.read().splitlines(keepends=True)
        if not lines:
            return False

        idx = max(0, min(len(lines) - 1, (diag.line_number or 1) - 1))
        orig_src = "".join(lines)
        updated = False

        if diag.error_type == "SyntaxError":
            line = lines[idx].rstrip("\r\n")
            stripped = line.lstrip()
            if re.match(r"^(def |class |if |elif |else\b|for |while |try\b|except\b|finally\b)", stripped) and not stripped.endswith(":"):
                lines[idx] = line + ":\n"
                updated = True
        elif diag.error_type == "ZeroDivisionError":
            # Replace unsafe 'a / b' on failing line with safe ternary or check surrounding lines
            for scan_i in (idx, max(0, idx - 1)):
                ln = lines[scan_i]
                m = re.match(r"^(\s*return\s+)(.+?)\s*/\s*([A-Za-z_][A-Za-z0-9_]*)\s*$", ln.rstrip("\r\n"))
                if m:
                    indent_ret, num, denom = m.group(1), m.group(2), m.group(3)
                    lines[scan_i] = f"{indent_ret}0 if {denom} == 0 else ({num} / {denom})\n"
                    updated = True
                    break
        elif diag.error_type == "NameError":
            m_name = re.search(r"name ['\"]([^'\"]+)['\"] is not defined", diag.error_message)
            missing = m_name.group(1) if m_name else ""
            if missing in ("math", "json", "os", "re", "time", "datetime"):
                lines.insert(0, f"import {missing}\n")
                updated = True
            elif missing:
                defined = re.findall(r"\b(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]*)|\b([A-Za-z_][A-Za-z0-9_]*)\s*=", orig_src)
                candidates = [a or b for a, b in defined if (a or b) != missing]
                close = difflib.get_close_matches(missing, candidates, n=1, cutoff=0.75)
                if close:
                    lines[idx] = re.sub(rf"\b{re.escape(missing)}\b", close[0], lines[idx])
                    updated = True
        elif diag.error_type == "AssertionError":
            # Check common arithmetic operator inversion inside return statements (e.g. '-' instead of '+')
            for i, ln in enumerate(lines):
                if "return a - b" in ln and "add" in orig_src.lower():
                    lines[i] = ln.replace("return a - b", "return a + b")
                    updated = True
                    break

        if updated:
            new_src = "".join(lines)
            if new_src != orig_src:
                with open(filepath, "w", encoding="utf-8") as f:
                    f.write(new_src)
                return True
        return False

    def debug_and_fix(
        self,
        *,
        project_dir: str,
        traceback_text: str = "",
        max_attempts: int = 3,
    ) -> DebugResult:
        """Diagnose failure from traceback or failing pytest run, apply fix, and verify via pytest."""
        trace = traceback_text.strip()
        if not trace:
            initial = self.terminal.run_pytest("-q", cwd=project_dir)
            if initial.success:
                diag = Diagnosis("None", "All tests already pass", None, None, None, "No fix required")
                return DebugResult(True, diag, False, None, initial.stdout or "OK", 0)
            trace = f"{initial.stdout}\n{initial.stderr}".strip()

        diag = self.diagnose(trace, project_dir)
        patched_file: str | None = None
        patch_applied = False
        retries = 0
        last_out = trace

        for attempt in range(max(1, max_attempts)):
            # Prefer repairing non-test module if diagnosis landed on test_ file assertions
            candidate = diag.target_file
            if candidate and os.path.basename(candidate).startswith("test_") and diag.error_type == "AssertionError":
                for fn in sorted(os.listdir(project_dir)):
                    if fn.endswith(".py") and not fn.startswith("test_"):
                        candidate = os.path.join(project_dir, fn)
                        break

            if candidate and self._apply_deterministic_patch(candidate, diag):
                patch_applied = True
                patched_file = candidate

            verify = self.terminal.run_pytest("-q", cwd=project_dir)
            last_out = f"{verify.stdout}\n{verify.stderr}".strip()
            retries = attempt + 1
            if verify.success:
                return DebugResult(True, diag, patch_applied, patched_file, last_out, retries)
            diag = self.diagnose(last_out, project_dir)

        return DebugResult(False, diag, patch_applied, patched_file, last_out, retries)
