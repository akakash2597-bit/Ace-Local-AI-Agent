"""Session and history management routes."""

from __future__ import annotations

from flask import Blueprint, jsonify, request


def create_session_blueprint(container) -> Blueprint:
    bp = Blueprint("sessions", __name__)

    @bp.get("/history")
    def get_history():
        return jsonify(
            {
                "messages": container.store.load_history_rows(container.store.active_session_id),
                "active_session_id": container.store.active_session_id,
            }
        )

    @bp.get("/sessions")
    def list_sessions():
        return jsonify(
            {
                "sessions": container.store.list_sessions(),
                "active_session_id": container.store.active_session_id,
            }
        )

    @bp.post("/sessions/new")
    def new_session():
        payload = request.get_json(silent=True) or {}
        title = (payload.get("title") or "New Chat").strip() or "New Chat"
        with container.memory_lock:
            session = container.store.create_session(title)
            container.store.active_session_id = int(session["id"])
            container.memory.clear()
            container.memory.append(container.supervisor.build_system_prompt())
        return jsonify({"session": session, "active_session_id": container.store.active_session_id, "messages": []})

    @bp.post("/sessions/<int:session_id>/load")
    def load_session(session_id: int):
        session = container.store.get_session(session_id)
        if not session:
            return jsonify({"error": "Session not found."}), 404
        with container.memory_lock:
            container.store.active_session_id = session_id
            container.memory[:] = container.build_memory_for_session(session_id)
            messages = container.store.load_history_rows(session_id)
        return jsonify({"session": session, "active_session_id": session_id, "messages": messages})

    @bp.delete("/sessions/<int:session_id>")
    def delete_session(session_id: int):
        with container.memory_lock:
            if not container.store.delete_session(session_id):
                return jsonify({"error": "Session not found."}), 404
            if container.store.active_session_id == session_id:
                remaining = container.store.list_sessions()
                if remaining:
                    container.store.active_session_id = int(remaining[0]["id"])
                else:
                    created = container.store.create_session("New Chat")
                    container.store.active_session_id = int(created["id"])
                container.memory[:] = container.build_memory_for_session(container.store.active_session_id)
            messages = container.store.load_history_rows(container.store.active_session_id)
        return jsonify(
            {
                "status": "deleted",
                "active_session_id": container.store.active_session_id,
                "messages": messages,
            }
        )

    return bp
