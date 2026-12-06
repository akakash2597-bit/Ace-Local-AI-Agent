"""Modular Flask API Blueprints package."""

from api.autonomous_routes import create_autonomous_blueprint
from api.chat_routes import create_chat_blueprint
from api.document_routes import create_document_blueprint
from api.session_routes import create_session_blueprint
from api.system_routes import create_system_blueprint
from api.voice_routes import create_voice_blueprint

__all__ = [
    "create_autonomous_blueprint",
    "create_chat_blueprint",
    "create_document_blueprint",
    "create_session_blueprint",
    "create_system_blueprint",
    "create_voice_blueprint",
]
