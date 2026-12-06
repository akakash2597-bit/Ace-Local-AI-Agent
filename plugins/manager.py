"""Auto-discovery Plugin Manager for Ace AI OS (no server.py edits required)."""

from __future__ import annotations

import importlib.util
import json
import os
import threading
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class LoadedPlugin:
    name: str
    version: str
    description: str
    author: str
    permissions: list[str]
    permission_level: str
    tools: dict[str, Callable[..., Any]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "author": self.author,
            "permissions": list(self.permissions),
            "permission_level": self.permission_level,
            "tools": sorted(self.tools.keys()),
        }


class PluginManager:
    """Discovers plugins/<name>/ with manifest.json, plugin.py, and permissions.json."""

    def __init__(self, plugins_dir: str) -> None:
        self.plugins_dir = plugins_dir
        self._plugins: dict[str, LoadedPlugin] = {}
        self._tools: dict[str, Callable[..., Any]] = {}
        self._lock = threading.Lock()

    def discover(self) -> list[dict[str, Any]]:
        if not os.path.isdir(self.plugins_dir):
            return []

        discovered: dict[str, LoadedPlugin] = {}
        tool_map: dict[str, Callable[..., Any]] = {}

        for entry in sorted(os.listdir(self.plugins_dir)):
            folder = os.path.join(self.plugins_dir, entry)
            if not os.path.isdir(folder) or entry.startswith((".", "__")):
                continue

            manifest_path = os.path.join(folder, "manifest.json")
            plugin_path = os.path.join(folder, "plugin.py")
            perms_path = os.path.join(folder, "permissions.json")
            if not (os.path.isfile(manifest_path) and os.path.isfile(plugin_path) and os.path.isfile(perms_path)):
                continue

            try:
                with open(manifest_path, "r", encoding="utf-8") as f:
                    manifest = json.load(f)
                with open(perms_path, "r", encoding="utf-8") as f:
                    perms = json.load(f)

                spec = importlib.util.spec_from_file_location(f"ace_plugin_{entry}", plugin_path)
                if spec is None or spec.loader is None:
                    continue
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)

                register_fn = getattr(mod, "register", None)
                registered_tools = register_fn() if callable(register_fn) else {}
                if not isinstance(registered_tools, dict):
                    registered_tools = {}

                plugin = LoadedPlugin(
                    name=str(manifest.get("name", entry)),
                    version=str(manifest.get("version", "1.0.0")),
                    description=str(manifest.get("description", "")),
                    author=str(manifest.get("author", "Local")),
                    permissions=list(perms.get("scopes", [])),
                    permission_level=str(perms.get("level", "safe")),
                    tools=registered_tools,
                )
                discovered[plugin.name] = plugin
                for tname, tfn in registered_tools.items():
                    if callable(tfn):
                        tool_map[tname] = tfn
            except Exception:
                continue

        with self._lock:
            self._plugins = discovered
            self._tools = tool_map
            return [p.to_dict() for p in self._plugins.values()]

    def list_plugins(self) -> list[dict[str, Any]]:
        with self._lock:
            return [p.to_dict() for p in self._plugins.values()]

    def get_tool(self, name: str) -> Callable[..., Any] | None:
        with self._lock:
            return self._tools.get(name)

    def all_tools(self) -> dict[str, Callable[..., Any]]:
        with self._lock:
            return dict(self._tools)
