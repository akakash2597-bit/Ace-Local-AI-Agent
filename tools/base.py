"""Shared path resolution, argument normalization, and dependency helpers for tools."""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass, field
from typing import Any

from config.settings import get_settings


TOOL_UNAVAILABLE_MESSAGE = "I couldn't retrieve that information because the tool is unavailable."


@dataclass
class ToolExecutionEnvelope:
    """Standardized tool execution result ensuring explicit SUCCESS/FAILED status."""

    status: str  # "SUCCESS" | "FAILED"
    tool_name: str
    output: str
    error: str = ""
    retries: int = 0
    fallback_used: str | None = None
    duration_ms: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == "SUCCESS" and bool((self.output or "").strip())

_CFG = get_settings()
BASE_DIR = _CFG.base_dir
DOCUMENTS_DIR = _CFG.documents_dir
UPLOADS_TEMP_DIR = _CFG.uploads_temp_dir
GENERATED_DIR = _CFG.generated_dir
DB_PATH = _CFG.db_path

_DOC_EXTENSIONS = (".txt", ".pdf", ".docx")


def get_dep(name: str, fallback: Any) -> Any:
    """Resolve dependency via top-level 'tools' module if loaded so mocks on tools.* work cleanly."""
    pkg = sys.modules.get("tools")
    if pkg is not None and hasattr(pkg, name):
        return getattr(pkg, name)
    return fallback


def pick_arg(primary: str, kwargs: dict[str, Any], *aliases: str) -> str:
    """Return primary string argument if non-empty, else the first matching alias in kwargs."""
    if primary is not None and str(primary).strip():
        return str(primary).strip()
    for alias in aliases:
        val = kwargs.get(alias)
        if val is not None and str(val).strip():
            return str(val).strip()
    return ""


def normalize_name(name: str) -> str:
    """Normalize a filename or query fragment for flexible case-insensitive matching."""
    stem = os.path.splitext(name.strip().lower())[0]
    return re.sub(r"\s+", " ", re.sub(r"[_\-]+", " ", stem)).strip()


def resolve_local_file(
    target_name: str,
    extensions: tuple[str, ...] | None = None,
    include_root: bool = False,
    include_temp: bool = True,
) -> str | None:
    """Resolve an exact, case-insensitive, or partial filename in uploads_temp/, documents/, or root."""
    raw = (target_name or "").strip()
    if not raw:
        return None

    search_dirs: list[str] = []
    if include_temp:
        search_dirs.append(UPLOADS_TEMP_DIR)
    search_dirs.append(DOCUMENTS_DIR)
    if include_root:
        search_dirs.append(BASE_DIR)

    if os.path.isfile(raw) and (not extensions or raw.lower().endswith(extensions)):
        return raw

    for folder in search_dirs:
        candidate = os.path.join(folder, raw)
        if os.path.isfile(candidate) and (not extensions or candidate.lower().endswith(extensions)):
            return candidate

    norm_query = normalize_name(raw)
    if not norm_query:
        return None

    candidates: list[str] = []
    for folder in search_dirs:
        if not os.path.isdir(folder):
            continue
        for fname in sorted(os.listdir(folder), key=str.lower):
            fpath = os.path.join(folder, fname)
            if not os.path.isfile(fpath):
                continue
            if extensions and not fname.lower().endswith(extensions):
                continue
            candidates.append(fpath)

    for fpath in candidates:
        fname = os.path.basename(fpath)
        if fname.lower() == raw.lower() or normalize_name(fname) == norm_query:
            return fpath

    for fpath in candidates:
        norm_fname = normalize_name(os.path.basename(fpath))
        if norm_query in norm_fname or norm_fname in norm_query:
            return fpath

    return None
