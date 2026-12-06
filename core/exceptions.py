"""Centralized exception hierarchy and safe UI error formatting for Ace AI OS."""

from __future__ import annotations

import traceback
from typing import Any

from flask import Flask, jsonify
from werkzeug.exceptions import HTTPException


class AceError(Exception):
    """Base application exception with a user-safe message."""

    status_code: int = 500
    safe_message: str = "An unexpected internal error occurred while processing your request."

    def __init__(self, message: str = "", safe_message: str | None = None, status_code: int | None = None) -> None:
        super().__init__(message or self.safe_message)
        if safe_message:
            self.safe_message = safe_message
        if status_code is not None:
            self.status_code = status_code


class ToolExecutionError(AceError):
    status_code = 502
    safe_message = "I couldn't retrieve that information because the tool is unavailable."


class ModelUnavailableError(AceError):
    status_code = 503
    safe_message = "The local AI model engine is temporarily unavailable. Please ensure Ollama is running."


class ValidationError(AceError):
    status_code = 400
    safe_message = "Invalid request input provided."


class SecurityBlockedError(AceError):
    status_code = 403
    safe_message = "This action was blocked by Ace security policy."


def format_safe_error(exc: Exception, logger: Any = None, context: str = "request") -> str:
    """Log the full stack trace internally and return a concise, traceback-free message for the UI."""
    tb = traceback.format_exc()
    if logger is not None:
        try:
            logger.error(
                f"Exception in {context}: {exc}",
                extra={"structured_data": {"context": context, "error_type": type(exc).__name__, "traceback": tb}},
            )
        except Exception:
            pass

    if isinstance(exc, AceError):
        return exc.safe_message
    msg = str(exc).lower()
    if "connection" in msg or "11434" in msg or "refused" in msg:
        return "The local AI model engine could not be reached. Please check that Ollama is running."
    if "timeout" in msg or "timed out" in msg:
        return "The operation timed out while waiting for a response. Please try again."
    if "sqlite" in msg or "database" in msg:
        return "A local database error occurred while saving or reading state."
    return f"Unable to complete {context} right now. Please try again."


def register_error_handlers(app: Flask, logger: Any = None) -> None:
    """Attach global Flask error handlers so raw Python tracebacks never reach HTTP responses."""

    @app.errorhandler(HTTPException)
    def handle_http_exception(err: HTTPException):
        return jsonify({"error": err.description or "HTTP error.", "code": err.code or 500}), err.code or 500

    @app.errorhandler(AceError)
    def handle_ace_error(err: AceError):
        safe = format_safe_error(err, logger=logger, context="api")
        return jsonify({"error": safe}), err.status_code

    @app.errorhandler(Exception)
    def handle_unexpected_exception(err: Exception):
        safe = format_safe_error(err, logger=logger, context="api")
        return jsonify({"error": safe}), 500
