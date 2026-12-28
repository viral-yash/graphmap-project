"""Structured JSON logging & correlation ID context (aligned with TADD Section 18.3).

Never logs secrets, tokens, raw source payloads, or presigned URLs.
"""
from __future__ import annotations

import contextvars
import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any

correlation_id_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "correlation_id", default="-"
)

_SENSITIVE_KEYS = frozenset({"password", "token", "secret", "authorization", "api_key", "pat"})


class JSONLogFormatter(logging.Formatter):
    """Formats log records as single-line structured JSON objects."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "correlation_id": getattr(record, "correlation_id", correlation_id_var.get()),
            "message": record.getMessage(),
        }
        # Attach safe extra fields if present
        for key in (
            "component",
            "operation",
            "method",
            "path",
            "status_code",
            "duration_ms",
            "tenant_id",
            "project_id",
            "error_code",
        ):
            val = getattr(record, key, None)
            if val is not None and key.lower() not in _SENSITIVE_KEYS:
                payload[key] = val

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    """Configure root and ECIP loggers with structured JSON output."""
    root = logging.getLogger()
    root.setLevel(level.upper())
    if not any(isinstance(h, logging.StreamHandler) and isinstance(h.formatter, JSONLogFormatter) for h in root.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JSONLogFormatter())
        root.handlers.clear()
        root.addHandler(handler)

    # Keep uvicorn access noise reasonable while preserving error visibility
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
