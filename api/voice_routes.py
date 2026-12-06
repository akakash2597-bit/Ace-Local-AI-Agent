"""Voice speech-to-text (/listen) and offline TTS (/speak) routes."""

from __future__ import annotations

import threading
from flask import Blueprint, jsonify, request

from voice import listen, speak


def trigger_async_speak(container, text: str) -> None:
    """Run voice.speak(text) safely on a background thread with Windows COM support."""
    if not text:
        return

    def _run() -> None:
        with container.voice_lock:
            container.voice_state = "speaking"
            pythoncom = None
            try:
                try:
                    import pythoncom as _pythoncom  # type: ignore

                    _pythoncom.CoInitialize()
                    pythoncom = _pythoncom
                except Exception:
                    pythoncom = None
                speak(text)
            except Exception as exc:
                container.logger.warning(f"TTS error: {exc}")
            finally:
                container.voice_state = "idle"
                if pythoncom is not None:
                    try:
                        pythoncom.CoUninitialize()
                    except Exception:
                        pass

    threading.Thread(target=_run, daemon=True).start()


def create_voice_blueprint(container) -> Blueprint:
    bp = Blueprint("voice", __name__)

    @bp.post("/listen")
    def listen_endpoint():
        with container.voice_lock:
            container.voice_state = "listening"
            try:
                text = listen() or ""
            except Exception as exc:
                return jsonify({"text": "", "error": f"Microphone error: {exc}"}), 500
            finally:
                container.voice_state = "idle"
        return jsonify({"text": text.strip()})

    @bp.post("/speak")
    def speak_endpoint():
        payload = request.get_json(silent=True) or {}
        text = (payload.get("text") or "").strip()
        if not text:
            return jsonify({"error": "No text provided to speak."}), 400
        trigger_async_speak(container, text)
        return jsonify({"status": "speaking"})

    @bp.get("/voice/status")
    def voice_status():
        return jsonify({"state": container.voice_state})

    return bp
