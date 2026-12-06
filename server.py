"""Ace AI Operating System — Thin Flask Entrypoint (<150 lines) with Backward Compatibility."""

from __future__ import annotations

from flask import Flask
import ollama  # Preserved for test patching & compatibility

from api import (
    create_autonomous_blueprint,
    create_chat_blueprint,
    create_document_blueprint,
    create_session_blueprint,
    create_system_blueprint,
    create_voice_blueprint,
)
from core.container import AppContainer
from core.exceptions import register_error_handlers
from tools import ALL_TOOLS, AVAILABLE_TOOLS


def create_app(start_background_index: bool = True) -> tuple[Flask, AppContainer]:
    """Build Flask application wired via AppContainer dependency injection."""
    container = AppContainer(start_background_index=start_background_index)
    flask_app = Flask(__name__)
    flask_app.config["MAX_CONTENT_LENGTH"] = container.settings.max_upload_bytes
    flask_app.extensions["container"] = container
    register_error_handlers(flask_app, logger=container.logger)

    flask_app.register_blueprint(create_chat_blueprint(container))
    flask_app.register_blueprint(create_session_blueprint(container))
    flask_app.register_blueprint(create_document_blueprint(container))
    flask_app.register_blueprint(create_voice_blueprint(container))
    flask_app.register_blueprint(create_system_blueprint(container))
    flask_app.register_blueprint(create_autonomous_blueprint(container))
    return flask_app, container


app, container = create_app(start_background_index=True)

# Backward-compatible module-level exports for existing callers and unit tests
DOCUMENTS_DIR = container.settings.documents_dir
UPLOADS_TEMP_DIR = container.settings.uploads_temp_dir
GENERATED_DIR = container.settings.generated_dir
DB_PATH = container.settings.db_path
all_tools = ALL_TOOLS
available_tools = AVAILABLE_TOOLS
memory = container.memory
memory_lock = container.memory_lock


def fast_route_tool(user_msg: str, attached_file: str = "") -> tuple[str, dict] | None:
    """Backward-compatible wrapper around IntentClassifier fast-path routing."""
    from api.chat_routes import _resolve_temp_attachment

    ap = _resolve_temp_attachment(UPLOADS_TEMP_DIR, attached_file)
    res = container.classifier.classify(user_msg, attached_path=ap)
    if res.fast_tool:
        return (res.fast_tool, res.fast_args or {})
    return None


def _build_system_prompt(user_query: str = "") -> dict[str, str]:
    return container.supervisor.build_system_prompt(user_query)


def _get_context_messages(max_turns: int = 10) -> list:
    return container.supervisor._prepare_context(container.memory, "", max_turns=max_turns)


def _execute_tool_call(tool_call) -> tuple[str, str]:
    tname, targs = container.supervisor._extract_tool_call(tool_call)
    worker = container.supervisor._find_worker_for_tool(tname, "PythonAgent")
    if not worker:
        return tname, f"Unknown tool '{tname}'."
    res = container.supervisor._execute_with_worker(worker, tname, targs, "")
    return tname, res["grounded"]


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
