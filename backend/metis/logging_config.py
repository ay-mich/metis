"""Structured logging configuration for Metis edge and worker processes."""
from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

TEXT_LOG_FORMAT = "%(asctime)s %(levelname)s [%(name)s] %(message)s"


class _JsonFormatter(logging.Formatter):
    """Render log records as single-line JSON without dumping arbitrary extra payloads."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(log_format: str = "text", *, level: int = logging.INFO) -> None:
    """Configure root and Uvicorn loggers in either plain text or single-line JSON format."""
    normalized = (log_format or "text").strip().lower()
    uvicorn_loggers = ("uvicorn", "uvicorn.error", "uvicorn.access")
    if normalized == "json":
        handler = logging.StreamHandler()
        handler.setFormatter(_JsonFormatter())
        logging.basicConfig(level=level, handlers=[handler], force=True)
        for name in uvicorn_loggers:
            uv_logger = logging.getLogger(name)
            uv_logger.handlers = [handler]
            uv_logger.setLevel(level)
            uv_logger.propagate = False
        return
    logging.basicConfig(level=level, format=TEXT_LOG_FORMAT, force=True)
    for name in uvicorn_loggers:
        uv_logger = logging.getLogger(name)
        uv_logger.handlers.clear()
        uv_logger.propagate = True
