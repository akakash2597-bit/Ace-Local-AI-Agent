"""Central configuration dataclass and hardware profile for Ace."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache


@dataclass(frozen=True)
class Settings:
    """Immutable runtime settings injected across Ace subsystems."""

    base_dir: str = field(
        default_factory=lambda: os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    )
    default_model: str = "ace:latest"
    base_model: str = "qwen2.5:3b"
    vision_model: str = "moondream"
    coding_model: str = "qwen2.5:3b"
    summarization_model: str = "qwen2.5:3b"
    max_tool_rounds: int = 3
    max_context_turns: int = 10
    max_upload_bytes: int = 50 * 1024 * 1024
    allowed_extensions: frozenset[str] = frozenset(
        {".pdf", ".txt", ".docx", ".png", ".jpg", ".jpeg", ".webp"}
    )
    cache_ttl_seconds: int = 300
    cache_max_entries: int = 256
    task_workers: int = 3
    cpu_threads: int = 6

    @property
    def documents_dir(self) -> str:
        return os.path.join(self.base_dir, "documents")

    @property
    def uploads_temp_dir(self) -> str:
        return os.path.join(self.base_dir, "uploads_temp")

    @property
    def generated_dir(self) -> str:
        return os.path.join(self.base_dir, "static", "generated")

    @property
    def plugins_dir(self) -> str:
        return os.path.join(self.base_dir, "plugins")

    @property
    def logs_dir(self) -> str:
        return os.path.join(self.base_dir, "logs")

    @property
    def db_path(self) -> str:
        return os.path.join(self.base_dir, "agent_data.db")

    @property
    def permissions_path(self) -> str:
        return os.path.join(self.base_dir, "config", "permissions.json")

    @property
    def mcp_config_path(self) -> str:
        return os.path.join(self.base_dir, "config", "mcp_servers.json")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return singleton Settings instance and ensure core runtime folders exist."""
    cfg = Settings()
    for folder in (cfg.documents_dir, cfg.uploads_temp_dir, cfg.generated_dir, cfg.logs_dir):
        os.makedirs(folder, exist_ok=True)
    return cfg
