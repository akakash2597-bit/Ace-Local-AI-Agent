"""Agents package providing the Supervisor AgentManager and 8 Worker Agents."""

from agents.base import BaseWorkerAgent
from agents.supervisor import AgentManager, BASE_SYSTEM_PROMPT
from agents.workers import (
    BrowserAgent,
    CodingAgent,
    DatabaseAgent,
    DocumentAgent,
    MemoryAgent,
    PythonAgent,
    ResearchAgent,
    VisionAgent,
    build_workers,
)

__all__ = [
    "AgentManager",
    "BASE_SYSTEM_PROMPT",
    "BaseWorkerAgent",
    "BrowserAgent",
    "CodingAgent",
    "DatabaseAgent",
    "DocumentAgent",
    "MemoryAgent",
    "PythonAgent",
    "ResearchAgent",
    "VisionAgent",
    "build_workers",
]
