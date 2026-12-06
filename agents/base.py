"""Base Worker Agent enforcing strict per-agent tool ownership, security, and verification."""

from __future__ import annotations

import time
from typing import Any, Callable

from core.security import SecurityDecision, SecurityManager
from tools.base import TOOL_UNAVAILABLE_MESSAGE, ToolExecutionEnvelope


class BaseWorkerAgent:
    """Base class for specialized Ace worker agents."""

    name: str = "BaseWorker"
    description: str = "Generic worker agent"
    model_task_type: str = "reasoning"

    def __init__(
        self,
        owned_tools: dict[str, Callable[..., Any]],
        security: SecurityManager,
    ) -> None:
        self.owned_tools = dict(owned_tools)
        self.security = security

    def owns_tool(self, tool_name: str) -> bool:
        return tool_name in self.owned_tools

    def list_tools(self) -> list[Callable[..., Any]]:
        return list(self.owned_tools.values())

    def check_permission(
        self,
        tool_name: str,
        args: dict[str, Any],
        confirm_token: str | None = None,
    ) -> SecurityDecision:
        return self.security.evaluate(tool_name, args, confirm_token=confirm_token)

    def execute_tool(
        self,
        tool_name: str,
        args: dict[str, Any],
        confirm_token: str | None = None,
    ) -> tuple[str, SecurityDecision]:
        env, decision = self.execute_tool_envelope(tool_name, args, confirm_token=confirm_token)
        return env.output, decision

    def execute_tool_envelope(
        self,
        tool_name: str,
        args: dict[str, Any],
        confirm_token: str | None = None,
    ) -> tuple[ToolExecutionEnvelope, SecurityDecision]:
        """Run owned tool and wrap outcome in structured SUCCESS/FAILED ToolExecutionEnvelope."""
        t0 = time.perf_counter()
        if not self.owns_tool(tool_name):
            denied = SecurityDecision(
                level=self.security.evaluate(tool_name, args).level,
                allowed=False,
                requires_confirmation=False,
                reason=f"Agent '{self.name}' does not own tool '{tool_name}'.",
            )
            return (
                ToolExecutionEnvelope(
                    status="FAILED",
                    tool_name=tool_name,
                    output=denied.reason,
                    error=denied.reason,
                    duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                ),
                denied,
            )

        decision = self.check_permission(tool_name, args, confirm_token=confirm_token)
        if not decision.allowed:
            return (
                ToolExecutionEnvelope(
                    status="FAILED",
                    tool_name=tool_name,
                    output=decision.reason,
                    error=decision.reason,
                    duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                ),
                decision,
            )

        fn = self.owned_tools[tool_name]
        try:
            raw_out = fn(**args)
            text = "" if raw_out is None else str(raw_out).strip()
        except Exception as exc:
            text = f"Tool execution error ({tool_name}): {exc}"
            return (
                ToolExecutionEnvelope(
                    status="FAILED",
                    tool_name=tool_name,
                    output=text,
                    error=str(exc),
                    duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                ),
                decision,
            )

        lower = text.lower()
        is_failed = (
            not text
            or lower in ("none", "(empty response)", "null")
            or lower.startswith(
                (
                    "error:",
                    "weather error:",
                    "currency error:",
                    "datetime error:",
                    "search error:",
                    "vision error:",
                    "memory error:",
                    "database error:",
                    "database protection error:",
                    "python error",
                    "execution failed:",
                    "tool execution error",
                    "image generation error",
                    "video generation error",
                    "could not fetch weather",
                )
            )
            or text == TOOL_UNAVAILABLE_MESSAGE
        )
        return (
            ToolExecutionEnvelope(
                status="FAILED" if is_failed else "SUCCESS",
                tool_name=tool_name,
                output=text if text else TOOL_UNAVAILABLE_MESSAGE,
                error=text if is_failed else "",
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            ),
            decision,
        )
