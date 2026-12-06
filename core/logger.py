"""Structured JSON/console logging helper for Ace AI OS."""

from __future__ import annotations

import json
import logging as py_logging
from logging.handlers import RotatingFileHandler
import os
from datetime import datetime, timezone
from typing import Any


class StructuredFormatter(py_logging.Formatter):
    """Format log records as compact JSON lines for observability."""

    def format(self, record: py_logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        extra = getattr(record, "structured_data", None)
        if isinstance(extra, dict):
            payload.update(extra)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def get_logger(name: str, logs_dir: str | None = None) -> py_logging.Logger:
    """Return a configured structured logger."""
    logger = py_logging.getLogger(f"ace.{name}")
    if logger.handlers:
        return logger

    logger.setLevel(py_logging.INFO)
    logger.propagate = False

    console = py_logging.StreamHandler()
    console.setFormatter(py_logging.Formatter("[%(levelname)s] %(name)s: %(message)s"))
    logger.addHandler(console)

    if logs_dir:
        os.makedirs(logs_dir, exist_ok=True)
        file_handler = RotatingFileHandler(
            os.path.join(logs_dir, "ace.log"),
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(StructuredFormatter())
        logger.addHandler(file_handler)

    return logger
