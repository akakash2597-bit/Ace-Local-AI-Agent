"""Permission Manager enforcing ReadOnly, Safe, AskConfirmation, and Blocked Computer Use levels."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any

from core.security import SecurityManager


class ComputerPermissionLevel(str, Enum):
    READ_ONLY = "ReadOnly"
    SAFE = "Safe"
    ASK_CONFIRMATION = "AskConfirmation"
    BLOCKED = "Blocked"


@dataclass
class ComputerPermissionDecision:
    level: ComputerPermissionLevel
    allowed: bool
    requires_confirmation: bool
    reason: str
    confirmation_token: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "level": self.level.value,
            "allowed": self.allowed,
            "requires_confirmation": self.requires_confirmation,
            "reason": self.reason,
            "confirmation_token": self.confirmation_token,
        }


class ComputerPermissionManager:
    """Enforces 4-tier OS and browser automation policies before every computer action."""

    _READ_ONLY_ACTIONS = frozenset(
        {
            "list_windows",
            "get_active_window",
            "take_screenshot",
            "analyze_screen",
            "find_target",
            "get_mouse_position",
            "get_clipboard",
            "browser_read_tables",
            "browser_extract_data",
            "detect_browsers",
        }
    )

    _SAFE_ACTIONS = frozenset(
        {
            "open_application",
            "switch_window",
            "manage_window",
            "move_mouse",
            "click",
            "visual_click",
            "type_text",
            "set_clipboard",
            "browser_open",
            "browser_click",
            "browser_download",
            "workflow_chart",
            "workflow_export_pdf",
        }
    )

    _CONFIRM_ACTIONS = frozenset(
        {
            "close_application",
            "browser_fill_sensitive",
            "browser_upload",
            "browser_login",
            "delete_file",
        }
    )

    _BLOCKED_TARGETS = (
        r"\bshutdown\b",
        r"\breboot\b",
        r"\bformat\s+[a-zA-Z]:",
        r"\bdiskpart\b",
        r"\bregedit\b",
        r"\breg\s+delete\b",
        r"\bnet\s+user\b",
        r"\bcredential",
        r"\bkeychain\b",
        r"\b1password\b",
        r"\bbitwarden\b",
    )

    _SENSITIVE_TEXT_HINTS = (
        "password",
        "passwd",
        "secret",
        "otp",
        "cvv",
        "credit card",
        "bank",
        "transfer",
        "wire",
        "delete account",
    )

    def __init__(self, security: SecurityManager) -> None:
        self.security = security

    def evaluate(
        self,
        action: str,
        target: str = "",
        args: dict[str, Any] | None = None,
        confirm_token: str | None = None,
    ) -> ComputerPermissionDecision:
        args = args or {}
        serialized = f"{action} {target} " + " ".join(str(v) for v in args.values())

        for pat in self._BLOCKED_TARGETS:
            if re.search(pat, serialized, re.IGNORECASE):
                return ComputerPermissionDecision(
                    level=ComputerPermissionLevel.BLOCKED,
                    allowed=False,
                    requires_confirmation=False,
                    reason=f"Blocked high-risk OS/credential action (matched '{pat}').",
                )

        if self.security.consume_approved(confirm_token):
            return ComputerPermissionDecision(
                level=ComputerPermissionLevel.SAFE,
                allowed=True,
                requires_confirmation=False,
                reason="Confirmed by user token.",
            )

        if action in self._CONFIRM_ACTIONS or any(h in serialized.lower() for h in self._SENSITIVE_TEXT_HINTS):
            tok = self.security.issue_confirmation(f"computer:{action}", {"target": target, **args})
            return ComputerPermissionDecision(
                level=ComputerPermissionLevel.ASK_CONFIRMATION,
                allowed=False,
                requires_confirmation=True,
                reason=f"Action '{action}' requires explicit user confirmation before execution.",
                confirmation_token=tok,
            )

        if action in self._READ_ONLY_ACTIONS:
            return ComputerPermissionDecision(
                level=ComputerPermissionLevel.READ_ONLY,
                allowed=True,
                requires_confirmation=False,
                reason="Read-only inspection permitted.",
            )

        if action in self._SAFE_ACTIONS:
            return ComputerPermissionDecision(
                level=ComputerPermissionLevel.SAFE,
                allowed=True,
                requires_confirmation=False,
                reason="Safe UI/workspace action permitted.",
            )

        # Default unknown actions to AskConfirmation (never execute silently)
        tok = self.security.issue_confirmation(f"computer:{action}", {"target": target, **args})
        return ComputerPermissionDecision(
            level=ComputerPermissionLevel.ASK_CONFIRMATION,
            allowed=False,
            requires_confirmation=True,
            reason=f"Unknown computer action '{action}' requires user confirmation.",
            confirmation_token=tok,
        )
