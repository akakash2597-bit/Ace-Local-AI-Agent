"""Built-in sample plugin demonstrating zero-edit auto-discovery."""

from __future__ import annotations

import os
import platform
import psutil


def get_system_summary() -> str:
    """Return a concise snapshot of OS, CPU, and RAM."""
    vm = psutil.virtual_memory()
    return (
        f"OS: {platform.system()} {platform.release()} | "
        f"Python: {platform.python_version()} | "
        f"CPU Threads: {os.cpu_count()} | "
        f"RAM: {vm.used / (1024 ** 3):.1f}/{vm.total / (1024 ** 3):.1f} GB ({vm.percent}%)"
    )


def register() -> dict:
    return {"plugin_system_summary": get_system_summary}
