"""The 8 specialized Worker Agents with strict per-agent tool ownership."""

from __future__ import annotations

from typing import Any

from agents.base import BaseWorkerAgent
from core.security import SecurityManager
from memory.semantic import SemanticMemoryManager
from memory.store import SQLiteStore
from rag.codebase_rag import CodebaseRAG
from rag.workspace_index import WorkspaceIndexer
from tools import (
    analyze_image,
    calculator,
    generate_image,
    generate_video,
    get_currency_rate,
    get_current_datetime,
    get_weather,
    internet_search,
    open_file,
    query_database,
    remember_fact,
    run_python,
    search_documents,
)


class ResearchAgent(BaseWorkerAgent):
    name = "ResearchAgent"
    description = "Performs deep web research, live weather lookups, system clock, and live currency exchange."
    model_task_type = "summarization"

    def __init__(self, security: SecurityManager) -> None:
        super().__init__(
            {
                "internet_search": internet_search,
                "get_weather": get_weather,
                "get_current_datetime": get_current_datetime,
                "get_currency_rate": get_currency_rate,
            },
            security,
        )


class CodingAgent(BaseWorkerAgent):
    name = "CodingAgent"
    description = "Answers codebase questions via AST WorkspaceIndexer + CodebaseRAG, runs Python, and executes autonomous builds."
    model_task_type = "coding"

    def __init__(
        self,
        security: SecurityManager,
        workspace_indexer: WorkspaceIndexer,
        codebase_rag: CodebaseRAG,
        autonomous_engine: Any = None,
    ) -> None:
        owned = {
            "run_python": run_python,
            "workspace_indexer": workspace_indexer.answer_query,
            "codebase_rag": self._retrieve_code_context,
        }
        if autonomous_engine is not None:
            owned["autonomous_build"] = self._run_autonomous_build
        super().__init__(owned, security)
        self.workspace_indexer = workspace_indexer
        self.codebase_rag = codebase_rag
        self.autonomous_engine = autonomous_engine

    def _run_autonomous_build(self, goal: str = "", **kwargs: Any) -> str:
        target_goal = (goal or str(kwargs.get("query", ""))).strip()
        if not target_goal or self.autonomous_engine is None:
            return "Error: Autonomous goal cannot be empty."
        res = self.autonomous_engine.execute_goal(target_goal)
        return (
            f"**Autonomous Goal Completed ({res['status']})**\n"
            f"- **Goal ID:** `{res['goal_id']}`\n"
            f"- **Project Type:** `{res['project_type']}`\n"
            f"- **Location:** `{res['target_dir']}`\n"
            f"- **Tasks Completed:** {len(res['completed_tasks'])} ({res['completion_percent']}%)\n"
            f"- **Retries:** {res['retries']} | **Elapsed:** {res['elapsed_ms']} ms"
        )

    def _retrieve_code_context(self, query: str = "") -> str:
        chunks = self.codebase_rag.retrieve(query, top_k=5)
        if not chunks:
            return self.workspace_indexer.answer_query(query)
        parts = [
            f"--- [{c['filepath']}:{c['start_line']}-{c['end_line']} | {c['symbol']}] ---\n{c['content']}"
            for c in chunks
        ]
        return "\n\n".join(parts)


class VisionAgent(BaseWorkerAgent):
    name = "VisionAgent"
    description = "Handles image analysis via Moondream/LLaVA and zero-VRAM image/video generation."
    model_task_type = "vision"

    def __init__(self, security: SecurityManager) -> None:
        super().__init__(
            {
                "analyze_image": analyze_image,
                "generate_image": generate_image,
                "generate_video": generate_video,
            },
            security,
        )


class DocumentAgent(BaseWorkerAgent):
    name = "DocumentAgent"
    description = "Performs BM25 + Exam-POV RAG over PDF/TXT/DOCX files and opens local files."
    model_task_type = "summarization"

    def __init__(self, security: SecurityManager) -> None:
        super().__init__(
            {"search_documents": search_documents, "open_file": open_file},
            security,
        )


class DatabaseAgent(BaseWorkerAgent):
    name = "DatabaseAgent"
    description = "Executes protected SQL queries against agent_data.db."
    model_task_type = "coding"

    def __init__(self, security: SecurityManager) -> None:
        super().__init__({"query_database": query_database}, security)


class PythonAgent(BaseWorkerAgent):
    name = "PythonAgent"
    description = "Executes Python snippets and evaluates safe AST math expressions."
    model_task_type = "coding"

    def __init__(self, security: SecurityManager) -> None:
        super().__init__(
            {"run_python": run_python, "calculator": calculator},
            security,
        )


class MemoryAgent(BaseWorkerAgent):
    name = "MemoryAgent"
    description = "Manages persistent user facts, chat history recall, and typed semantic vector memory."
    model_task_type = "fast_chat"

    def __init__(
        self,
        security: SecurityManager,
        semantic_memory: SemanticMemoryManager,
        store: SQLiteStore | None = None,
    ) -> None:
        super().__init__({"remember_fact": remember_fact, "recall_memory": self.recall_formatted}, security)
        self.semantic_memory = semantic_memory
        self.store = store

    def recall(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        return self.semantic_memory.search(query, top_k=top_k)

    def recall_formatted(self, query: str = "") -> str:
        lines: list[str] = []
        if self.store is not None:
            past = self.store.search_past_questions(query, limit=6)
            if past:
                lines.append("Recent user questions from chat history:")
                for item in past:
                    lines.append(f"- [{item.get('created_at', 'earlier')}] {item.get('content', '')}")
        sem = self.semantic_memory.search(query, top_k=5)
        if sem:
            lines.append("Relevant semantic memories:")
            for m in sem:
                lines.append(f"- [{m['memory_type']}] {m['content']}")
        return "\n".join(lines) if lines else "No matching past conversations or stored memories were found yet."


class BrowserAgent(BaseWorkerAgent):
    name = "BrowserAgent"
    description = "Fetches and synthesizes live web pages."
    model_task_type = "summarization"

    def __init__(self, security: SecurityManager) -> None:
        super().__init__({"internet_search": internet_search}, security)


def build_workers(
    security: SecurityManager,
    workspace_indexer: WorkspaceIndexer,
    codebase_rag: CodebaseRAG,
    semantic_memory: SemanticMemoryManager,
    store: SQLiteStore | None = None,
    autonomous_engine: Any = None,
) -> dict[str, BaseWorkerAgent]:
    """Instantiate the 8 specialized worker agents via dependency injection."""
    agents: list[BaseWorkerAgent] = [
        ResearchAgent(security),
        CodingAgent(security, workspace_indexer, codebase_rag, autonomous_engine=autonomous_engine),
        VisionAgent(security),
        DocumentAgent(security),
        DatabaseAgent(security),
        PythonAgent(security),
        MemoryAgent(security, semantic_memory, store=store),
        BrowserAgent(security),
    ]
    return {agent.name: agent for agent in agents}
