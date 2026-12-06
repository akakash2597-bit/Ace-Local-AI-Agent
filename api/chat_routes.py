"""Chat, attachment, SSE streaming, regeneration, and clear routes."""

from __future__ import annotations

import json
import os
import threading
import uuid
from flask import Blueprint, Response, current_app, jsonify, request, stream_with_context
from werkzeug.utils import secure_filename

from core.exceptions import format_safe_error
from core.status_stream import format_sse
from ui.presenter import render_home


def _resolve_temp_attachment(uploads_temp_dir: str, attached_file: str) -> str:
    raw = os.path.basename((attached_file or "").strip())
    if not raw:
        return ""
    temp_real = os.path.realpath(uploads_temp_dir)
    candidate = os.path.realpath(os.path.join(temp_real, raw))
    if candidate.startswith(temp_real + os.sep) and os.path.isfile(candidate):
        return candidate
    return ""


def create_chat_blueprint(container) -> Blueprint:
    bp = Blueprint("chat", __name__)

    @bp.get("/")
    def index():
        return render_home(container)

    @bp.post("/chat/attach")
    def attach_file_endpoint():
        uploaded = request.files.get("file")
        if not uploaded or not (uploaded.filename or "").strip():
            return jsonify({"error": "No file provided."}), 400

        original_name = uploaded.filename.strip()
        ext = os.path.splitext(original_name)[1].lower()
        if ext not in container.settings.allowed_extensions:
            return jsonify({"error": f"Unsupported attachment type '{ext}'."}), 400

        os.makedirs(container.settings.uploads_temp_dir, exist_ok=True)
        safe_base = secure_filename(original_name) or f"attachment{ext}"
        stored_name = f"{uuid.uuid4().hex[:6]}_{safe_base}"
        dest = os.path.join(container.settings.uploads_temp_dir, stored_name)
        uploaded.save(dest)
        return jsonify({"status": "attached", "display_name": original_name, "attached_file": stored_name, "ext": ext})

    @bp.post("/chat")
    def chat_endpoint():
        payload = request.get_json(silent=True) or {}
        user_message = (payload.get("message") or "").strip()
        selected_model = (payload.get("model") or container.settings.default_model).strip() or container.settings.default_model
        use_tts = bool(payload.get("tts", False))
        attached_file = (payload.get("attached_file") or "").strip()
        confirm_token = (payload.get("confirm_token") or "").strip() or None

        if not user_message and not attached_file:
            return jsonify({"error": "Message cannot be empty."}), 400

        effective_msg = user_message or "Analyze the attached file."
        attached_path = _resolve_temp_attachment(container.settings.uploads_temp_dir, attached_file)

        with container.memory_lock:
            checkpoint = len(container.memory)
            container.memory.append({"role": "user", "content": effective_msg})
            try:
                res = container.supervisor.process_sync(
                    memory=container.memory,
                    user_message=effective_msg,
                    requested_model=selected_model,
                    attached_path=attached_path,
                    session_id=container.store.active_session_id,
                    confirm_token=confirm_token,
                )
                if res.get("confirm_required"):
                    del container.memory[checkpoint:]
                    return jsonify(res), 202
                reply = res["reply"]
                container.memory.append({"role": "assistant", "content": reply})
            except Exception as exc:
                del container.memory[checkpoint:]
                safe_msg = format_safe_error(exc, logger=container.logger, context="chat")
                return jsonify({"error": safe_msg}), 500

            container.store.save_history_row("user", effective_msg, model=res["model"])
            container.store.save_history_row(
                "assistant",
                reply,
                tool_used=res["tool_used"],
                tools_used=res["tools_used"],
                model=res["model"],
            )

        if use_tts and reply:
            from api.voice_routes import trigger_async_speak

            trigger_async_speak(container, reply)

        res["session_id"] = container.store.active_session_id
        return jsonify(res)

    @bp.post("/chat/stream")
    def chat_stream_endpoint():
        payload = request.get_json(silent=True) or {}
        user_message = (payload.get("message") or "").strip()
        selected_model = (payload.get("model") or container.settings.default_model).strip() or container.settings.default_model
        use_tts = bool(payload.get("tts", False))
        attached_file = (payload.get("attached_file") or "").strip()
        confirm_token = (payload.get("confirm_token") or "").strip() or None

        if not user_message and not attached_file:
            return jsonify({"error": "Message cannot be empty."}), 400

        effective_msg = user_message or "Analyze the attached file."
        attached_path = _resolve_temp_attachment(container.settings.uploads_temp_dir, attached_file)

        def sse_event(obj: dict) -> str:
            return format_sse(obj)

        def generate():
            full_reply = ""
            final_meta = None
            with container.memory_lock:
                checkpoint = len(container.memory)
                container.memory.append({"role": "user", "content": effective_msg})
                try:
                    for evt in container.supervisor.stream_turn(
                        memory=container.memory,
                        user_message=effective_msg,
                        requested_model=selected_model,
                        attached_path=attached_path,
                        session_id=container.store.active_session_id,
                        confirm_token=confirm_token,
                    ):
                        etype = evt.get("type")
                        if etype == "confirm_required":
                            del container.memory[checkpoint:]
                            yield sse_event(evt)
                            return
                        if etype == "result":
                            final_meta = evt
                            full_reply = evt.get("reply", "")
                        else:
                            yield sse_event(evt)

                    container.memory.append({"role": "assistant", "content": full_reply})
                    tools_used = (final_meta or {}).get("tools_used", [])
                    tool_used = (final_meta or {}).get("tool_used")
                    used_model = (final_meta or {}).get("model", selected_model)
                    container.store.save_history_row("user", effective_msg, model=used_model)
                    container.store.save_history_row(
                        "assistant",
                        full_reply,
                        tool_used=tool_used,
                        tools_used=tools_used,
                        model=used_model,
                    )
                except Exception as exc:
                    del container.memory[checkpoint:]
                    safe_msg = format_safe_error(exc, logger=container.logger, context="chat stream")
                    yield sse_event({"type": "error", "error": safe_msg})
                    return

            if use_tts and full_reply:
                from api.voice_routes import trigger_async_speak

                trigger_async_speak(container, full_reply)

            sess = container.store.get_session(container.store.active_session_id)
            yield sse_event(
                {
                    "type": "done",
                    "reply": full_reply,
                    "tool_used": (final_meta or {}).get("tool_used"),
                    "tools_used": (final_meta or {}).get("tools_used", []),
                    "model": (final_meta or {}).get("model", selected_model),
                    "agent": (final_meta or {}).get("agent"),
                    "intent": (final_meta or {}).get("intent"),
                    "knowledge_mode": (final_meta or {}).get("knowledge_mode"),
                    "plan": (final_meta or {}).get("plan"),
                    "request_id": (final_meta or {}).get("request_id"),
                    "execution_details": (final_meta or {}).get("execution_details"),
                    "session_id": container.store.active_session_id,
                    "session_title": sess["title"] if sess else "New Chat",
                }
            )

        return Response(
            stream_with_context(generate()),
            mimetype="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @bp.post("/regenerate")
    def regenerate_endpoint():
        payload = request.get_json(silent=True) or {}
        selected_model = (payload.get("model") or container.settings.default_model).strip() or container.settings.default_model
        use_tts = bool(payload.get("tts", False))
        prompt_override = (payload.get("prompt") or "").strip()
        replace_last = bool(payload.get("replace_last", True))

        with container.memory_lock:
            saved_memory = list(container.memory)
            if replace_last:
                while len(container.memory) > 1 and not (
                    isinstance(container.memory[-1], dict) and container.memory[-1].get("role") == "user"
                ):
                    container.memory.pop()
                last_user_prompt = container.store.pop_last_assistant(container.store.active_session_id)
                effective_msg = (
                    container.memory[-1]["content"]
                    if len(container.memory) > 1 and isinstance(container.memory[-1], dict)
                    else (last_user_prompt or prompt_override)
                )
                if not effective_msg:
                    return jsonify({"error": "No previous prompt to regenerate."}), 400
                if len(container.memory) <= 1:
                    container.memory.append({"role": "user", "content": effective_msg})
                    container.store.save_history_row("user", effective_msg, model=selected_model)
            else:
                if not prompt_override:
                    return jsonify({"error": "Prompt is required."}), 400
                effective_msg = prompt_override
                container.memory.append({"role": "user", "content": effective_msg})
                container.store.save_history_row("user", effective_msg, model=selected_model)

            try:
                res = container.supervisor.process_sync(
                    memory=container.memory,
                    user_message=effective_msg,
                    requested_model=selected_model,
                    session_id=container.store.active_session_id,
                )
                reply = res["reply"]
                container.memory.append({"role": "assistant", "content": reply})
            except Exception as exc:
                container.memory[:] = saved_memory
                safe_msg = format_safe_error(exc, logger=container.logger, context="regenerate")
                return jsonify({"error": safe_msg}), 500

            container.store.save_history_row(
                "assistant",
                reply,
                tool_used=res["tool_used"],
                tools_used=res["tools_used"],
                model=res["model"],
            )

        if use_tts and reply:
            from api.voice_routes import trigger_async_speak

            trigger_async_speak(container, reply)

        return jsonify(res)

    @bp.post("/clear")
    def clear_endpoint():
        with container.memory_lock:
            container.memory.clear()
            container.memory.append(container.supervisor.build_system_prompt())
            container.store.clear_session_history(container.store.active_session_id)
            container.cleanup_uploads_temp()
        return jsonify({"status": "cleared", "session_id": container.store.active_session_id})

    return bp
