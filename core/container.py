"""Dependency Injection container wiring Ace AI OS subsystems with <2s lazy startup."""

from __future__ import annotations

import os
import threading
import time
from typing import Any

from agents.supervisor import AgentManager
from agents.workers import build_workers
from autonomous import (
    AutonomousDebugger,
    AutonomousExecutionEngine,
    CheckpointManager,
    GoalPlanner,
    TaskExecutor,
    TerminalAgent,
)
from config.settings import Settings, get_settings
from core.cache import CacheManager
from core.event_bus import EventBus
from core.execution_logger import ExecutionLogger
from core.health import HealthMonitor
from core.logger import get_logger
from core.mcp import MCPRegistry
from core.observability import TelemetryCollector
from core.security import SecurityManager
from core.tasks import BackgroundTaskQueue
from memory.semantic import SemanticMemoryManager
from memory.store import SQLiteStore
from models.router import ModelRouter
from planner.classifier import IntentClassifier
from planner.engine import TaskPlanner
from planner.knowledge_router import KnowledgeRouter
from planner.quality import QualityScorer
from planner.reflector import SelfReflector
from planner.verifier import ResponseVerifier
from plugins.manager import PluginManager
from rag.codebase_rag import CodebaseRAG
from rag.workspace_index import WorkspaceIndexer


class AppContainer:
    """Central DI container managing lifecycle, smart background indexing, health monitoring, and shared state."""

    def __init__(self, settings: Settings | None = None, start_background_index: bool = True) -> None:
        boot_t0 = time.perf_counter()
        self.settings = settings or get_settings()
        self.logger = get_logger("container", self.settings.logs_dir)
        self.telemetry = TelemetryCollector(boot_t0)
        self.cache = CacheManager(
            max_entries=self.settings.cache_max_entries,
            ttl_seconds=self.settings.cache_ttl_seconds,
        )
        self.security = SecurityManager(self.settings.permissions_path)
        self.store = SQLiteStore(self.settings.db_path, default_model=self.settings.default_model)
        self.event_bus = EventBus()
        self.execution_logger = ExecutionLogger(self.settings.db_path)
        self.semantic_memory = SemanticMemoryManager(self.settings.db_path)
        self.workspace_indexer = WorkspaceIndexer(self.settings.base_dir, db_path=self.settings.db_path)
        self.codebase_rag = CodebaseRAG(self.settings.base_dir, self.settings.db_path)
        self.model_router = ModelRouter(default_model=self.settings.default_model)
        self.tasks = BackgroundTaskQueue(max_workers=self.settings.task_workers)
        self.plugins = PluginManager(self.settings.plugins_dir)
        self.plugins.discover()
        self.mcp = MCPRegistry(
            self.settings.base_dir,
            self.settings.db_path,
            config_path=self.settings.mcp_config_path,
        )
        self.knowledge_router = KnowledgeRouter()
        self.classifier = IntentClassifier()
        self.planner = TaskPlanner()
        self.verifier = ResponseVerifier()
        self.reflector = SelfReflector()
        self.quality_scorer = QualityScorer()
        self.projects_dir = os.path.join(self.settings.base_dir, "projects")
        os.makedirs(self.projects_dir, exist_ok=True)
        self.goal_planner = GoalPlanner()
        self.checkpoint_manager = CheckpointManager(self.settings.db_path)
        self.terminal_agent = TerminalAgent(self.security, self.projects_dir)
        self.autonomous_debugger = AutonomousDebugger(self.terminal_agent, self.checkpoint_manager)
        self.task_executor = TaskExecutor(self.terminal_agent, self.autonomous_debugger, self.checkpoint_manager)
        self.autonomous_engine = AutonomousExecutionEngine(
            planner=self.goal_planner,
            executor=self.task_executor,
            debugger=self.autonomous_debugger,
            checkpoints=self.checkpoint_manager,
            projects_root=self.projects_dir,
            event_bus=self.event_bus,
            max_retries=3,
        )
        self.workers = build_workers(
            self.security,
            self.workspace_indexer,
            self.codebase_rag,
            self.semantic_memory,
            store=self.store,
            autonomous_engine=self.autonomous_engine,
        )
        self.supervisor = AgentManager(
            workers=self.workers,
            classifier=self.classifier,
            planner=self.planner,
            verifier=self.verifier,
            model_router=self.model_router,
            semantic_memory=self.semantic_memory,
            cache=self.cache,
            security=self.security,
            telemetry=self.telemetry,
            plugin_manager=self.plugins,
            mcp_registry=self.mcp,
            store=self.store,
            knowledge_router=self.knowledge_router,
            reflector=self.reflector,
            quality_scorer=self.quality_scorer,
            event_bus=self.event_bus,
            execution_logger=self.execution_logger,
            logs_dir=self.settings.logs_dir,
        )
        self.health_monitor = HealthMonitor(
            db_path=self.settings.db_path,
            model_router=self.model_router,
            workspace_indexer=self.workspace_indexer,
            semantic_memory=self.semantic_memory,
            store=self.store,
        )

        self.memory_lock = threading.Lock()
        self.voice_lock = threading.Lock()
        self.voice_state = "idle"
        self.memory: list[Any] = self.build_memory_for_session(self.store.active_session_id)

        self.cleanup_uploads_temp()
        if start_background_index:
            self.tasks.submit("workspace_index", "Background change-aware workspace indexing", self._bg_index_job)
            self.health_monitor.start()

        startup_ms = self.telemetry.mark_startup_complete()
        self.logger.info(f"Ace OS container ready in {startup_ms:.1f}ms")

    def _bg_index_job(self, update_progress, is_cancelled) -> dict[str, Any]:
        update_progress(20, "Checking workspace cache signature...")
        changed = self.workspace_indexer.has_changes()
        if not changed:
            graph = self.workspace_indexer.get_graph()
            self.codebase_rag.ensure_indexed()
            update_progress(100, "Workspace cache up-to-date (no changes detected)")
            return {"files": graph["total_files"], "rebuilt": False}

        graph = self.workspace_indexer.scan(force=False)
        if is_cancelled():
            return {"files": 0, "chunks": 0, "rebuilt": False}
        update_progress(60, "Indexing changed codebase AST chunks & embeddings...")
        chunks = self.codebase_rag.index_workspace(force=False)
        update_progress(100, "Workspace indexed")
        return {"files": graph["total_files"], "chunks": chunks, "rebuilt": True}

    def cleanup_uploads_temp(self) -> None:
        os.makedirs(self.settings.uploads_temp_dir, exist_ok=True)
        for fname in os.listdir(self.settings.uploads_temp_dir):
            fpath = os.path.join(self.settings.uploads_temp_dir, fname)
            if os.path.isfile(fpath):
                try:
                    os.remove(fpath)
                except Exception:
                    pass

    def build_memory_for_session(self, session_id: int) -> list[Any]:
        restored: list[Any] = [self.supervisor.build_system_prompt()]
        for item in self.store.load_history_rows(session_id):
            if item["role"] in ("user", "assistant"):
                restored.append({"role": item["role"], "content": item["content"]})
        return restored
