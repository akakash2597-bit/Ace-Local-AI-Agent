"""Permission-level security gatekeeper for Ace AI OS."""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Any


class PermissionLevel(str, Enum):
    SAFE = "safe"
    ASK_CONFIRMATION = "ask_confirmation"
    DANGEROUS = "dangerous"
    BLOCK = "block"


@dataclass
class SecurityDecision:
    level: PermissionLevel
    allowed: bool
    requires_confirmation: bool
    reason: str
    confirmation_token: str | None = None


class SecurityManager:
    """Evaluates tool calls, Python scripts, SQL, and shell commands against policy rules."""

    def __init__(self, permissions_path: str | None = None) -> None:
        self._policy = self._load_policy(permissions_path)
        self._pending: dict[str, tuple[float, str, dict[str, Any]]] = {}
        self._approved: set[str] = set()
        self._lock = threading.Lock()

    @staticmethod
    def _load_policy(path: str | None) -> dict[str, Any]:
        default: dict[str, Any] = {
            "tool_levels": {},
            "dangerous_patterns": [],
            "blocked_patterns": [],
        }
        if path and os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    default.update(loaded)
            except Exception:
                pass
        return default

    def issue_confirmation(self, action_name: str, args: dict[str, Any]) -> str:
        token = uuid.uuid4().hex[:12]
        with self._lock:
            self._pending[token] = (time.monotonic() + 300, action_name, dict(args))
        return token

    def approve_token(self, token: str) -> bool:
        with self._lock:
            entry = self._pending.get(token)
            if not entry:
                return False
            expires_at, _, _ = entry
            if time.monotonic() > expires_at:
                del self._pending[token]
                return False
            self._approved.add(token)
            return True

    def consume_approved(self, token: str | None) -> bool:
        if not token:
            return False
        with self._lock:
            if token in self._approved:
                self._approved.discard(token)
                self._pending.pop(token, None)
                return True
        return False

    def evaluate(
        self,
        action_name: str,
        args: dict[str, Any] | None = None,
        confirm_token: str | None = None,
    ) -> SecurityDecision:
        args = args or {}
        serialized = f"{action_name} " + " ".join(str(v) for v in args.values())

        for pat in self._policy.get("blocked_patterns", []):
            if re.search(pat, serialized, re.IGNORECASE):
                return SecurityDecision(
                    level=PermissionLevel.BLOCK,
                    allowed=False,
                    requires_confirmation=False,
                    reason=f"Action blocked by security policy (matched '{pat}').",
                )

        if self.consume_approved(confirm_token):
            return SecurityDecision(
                level=PermissionLevel.SAFE,
                allowed=True,
                requires_confirmation=False,
                reason="User confirmation verified.",
            )

        for pat in self._policy.get("dangerous_patterns", []):
            if re.search(pat, serialized, re.IGNORECASE):
                tok = self.issue_confirmation(action_name, args)
                return SecurityDecision(
                    level=PermissionLevel.DANGEROUS,
                    allowed=False,
                    requires_confirmation=True,
                    reason=f"Potentially destructive operation detected in '{action_name}'. Confirmation required.",
                    confirmation_token=tok,
                )

        configured = self._policy.get("tool_levels", {}).get(action_name, "safe")
        level = PermissionLevel(configured) if configured in {e.value for e in PermissionLevel} else PermissionLevel.SAFE

        if level == PermissionLevel.BLOCK:
            return SecurityDecision(
                level=level,
                allowed=False,
                requires_confirmation=False,
                reason=f"Tool '{action_name}' is blocked by policy.",
            )

        if level in (PermissionLevel.ASK_CONFIRMATION, PermissionLevel.DANGEROUS):
            tok = self.issue_confirmation(action_name, args)
            return SecurityDecision(
                level=level,
                allowed=False,
                requires_confirmation=True,
                reason=f"Action '{action_name}' requires explicit user confirmation.",
                confirmation_token=tok,
            )

        return SecurityDecision(
            level=PermissionLevel.SAFE,
            allowed=True,
            requires_confirmation=False,
            reason="Safe operation.",
        )
