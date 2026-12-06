"""Local Model Context Protocol (MCP) registry and external tool adapters."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import threading
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class MCPToolSpec:
    server: str
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[..., str]


@dataclass
class MCPServerRecord:
    name: str
    transport: str
    status: str
    description: str
    tools: list[str] = field(default_factory=list)
    endpoint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "transport": self.transport,
            "status": self.status,
            "description": self.description,
            "tools": list(self.tools),
            "endpoint": self.endpoint,
        }


class MCPRegistry:
    """Manages local & configured MCP servers and auto-registers their tools."""

    def __init__(self, base_dir: str, db_path: str, config_path: str | None = None) -> None:
        self.base_dir = base_dir
        self.db_path = db_path
        self.config_path = config_path
        self._servers: dict[str, MCPServerRecord] = {}
        self._tools: dict[str, MCPToolSpec] = {}
        self._lock = threading.Lock()
        self._register_builtin_adapters()
        self._load_configured_servers()

    def _register_builtin_adapters(self) -> None:
        """Register local MCP adapters for Filesystem, SQLite, GitHub, Docker, VS Code, and Notion."""
        # 1. Filesystem MCP
        def fs_list(rel_path: str = ".") -> str:
            target = os.path.realpath(os.path.join(self.base_dir, rel_path))
            root = os.path.realpath(self.base_dir)
            if not (target == root or target.startswith(root + os.sep)):
                return "MCP Filesystem error: path outside workspace."
            if not os.path.isdir(target):
                return f"MCP Filesystem: '{rel_path}' is not a directory."
            entries = sorted(os.listdir(target))[:50]
            return f"Workspace '{rel_path}': " + ", ".join(entries)

        self.register_server(
            name="filesystem",
            transport="local-mcp",
            description="Workspace-scoped filesystem inspection",
            status="ready",
            tools=[
                MCPToolSpec(
                    server="filesystem",
                    name="mcp_fs_list",
                    description="List files in a workspace subdirectory via MCP.",
                    parameters={"rel_path": "string"},
                    handler=fs_list,
                )
            ],
        )

        # 2. SQLite MCP
        def sqlite_schema() -> str:
            conn = sqlite3.connect(self.db_path)
            try:
                rows = conn.execute(
                    "SELECT name, sql FROM sqlite_master WHERE type='table' ORDER BY name"
                ).fetchall()
                return "\n".join(f"{r[0]}: {r[1]}" for r in rows) or "No tables."
            finally:
                conn.close()

        self.register_server(
            name="sqlite",
            transport="local-mcp",
            description="SQLite schema & table introspection via MCP",
            status="ready",
            tools=[
                MCPToolSpec(
                    server="sqlite",
                    name="mcp_sqlite_schema",
                    description="Inspect SQLite schema in agent_data.db via MCP.",
                    parameters={},
                    handler=sqlite_schema,
                )
            ],
        )

        # 3. GitHub (gh CLI) MCP adapter
        has_gh = shutil.which("gh") is not None

        def gh_status() -> str:
            if not has_gh:
                return "GitHub CLI (gh) not installed."
            res = subprocess.run(
                ["git", "status", "--short", "--branch"],
                cwd=self.base_dir,
                capture_output=True,
                text=True,
                timeout=5,
            )
            return res.stdout.strip() or res.stderr.strip() or "Clean working tree."

        self.register_server(
            name="github",
            transport="cli-mcp",
            description="Git & GitHub CLI status adapter",
            status="ready" if has_gh else "standby",
            tools=[
                MCPToolSpec(
                    server="github",
                    name="mcp_git_status",
                    description="Inspect git branch and working tree status via MCP.",
                    parameters={},
                    handler=gh_status,
                )
            ],
        )

        # 4. Docker, VS Code, and Notion extensible adapters
        has_docker = shutil.which("docker") is not None
        has_code = shutil.which("code") is not None
        has_notion = bool(os.environ.get("NOTION_API_KEY", "").strip())

        self.register_server(
            name="docker",
            transport="cli-mcp",
            description="Docker container inspection adapter",
            status="ready" if has_docker else "standby",
            tools=[
                MCPToolSpec(
                    server="docker",
                    name="mcp_docker_ps",
                    description="List running Docker containers.",
                    parameters={},
                    handler=lambda: (
                        subprocess.run(["docker", "ps", "--format", "{{.Names}}: {{.Status}}"], capture_output=True, text=True, timeout=5).stdout.strip()
                        if has_docker
                        else "Docker CLI not installed on this machine."
                    ),
                )
            ],
        )

        self.register_server(
            name="vscode",
            transport="cli-mcp",
            description="VS Code workspace integration",
            status="ready" if has_code else "standby",
            tools=[],
        )

        self.register_server(
            name="notion",
            transport="http-mcp",
            description="Notion workspace connector (requires NOTION_API_KEY)",
            status="ready" if has_notion else "standby",
            tools=[],
        )

    def _load_configured_servers(self) -> None:
        if not self.config_path or not os.path.isfile(self.config_path):
            return
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for srv in data.get("servers", []):
                name = str(srv.get("name", "")).strip()
                if not name:
                    continue
                self.register_server(
                    name=name,
                    transport=str(srv.get("transport", "http-mcp")),
                    description=str(srv.get("description", "External MCP server")),
                    status=str(srv.get("status", "configured")),
                    endpoint=str(srv.get("endpoint", "")),
                    tools=[],
                )
        except Exception:
            pass

    def register_server(
        self,
        name: str,
        transport: str,
        description: str,
        status: str = "ready",
        endpoint: str = "",
        tools: list[MCPToolSpec] | None = None,
    ) -> MCPServerRecord:
        tool_list = tools or []
        with self._lock:
            rec = MCPServerRecord(
                name=name,
                transport=transport,
                status=status,
                description=description,
                tools=[t.name for t in tool_list],
                endpoint=endpoint,
            )
            self._servers[name] = rec
            for spec in tool_list:
                self._tools[spec.name] = spec
            return rec

    def invoke(self, tool_name: str, **kwargs: Any) -> str:
        with self._lock:
            spec = self._tools.get(tool_name)
        if not spec:
            return f"MCP tool '{tool_name}' is not registered."
        try:
            return str(spec.handler(**kwargs))
        except Exception as exc:
            return f"MCP execution error ({tool_name}): {exc}"

    def list_servers(self) -> list[dict[str, Any]]:
        with self._lock:
            return [srv.to_dict() for srv in self._servers.values()]

    def list_tools(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "name": t.name,
                    "server": t.server,
                    "description": t.description,
                    "parameters": t.parameters,
                }
                for t in self._tools.values()
            ]
