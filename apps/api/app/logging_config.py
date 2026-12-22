"""Structured JSON logging with mandatory PII and secret redaction."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from app.pii.redactor import redact_log_data, redact_text_for_logs


class PIISafeJSONFormatter(logging.Formatter):
    """Formats log records as single-line UTF-8 JSON with PII/secrets stripped."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text_for_logs(record.getMessage()),
        }

        extra_context = getattr(record, "context", None)
        if isinstance(extra_context, dict):
            payload["context"] = redact_log_data(extra_context)

        if record.exc_info:
            payload["exception"] = redact_text_for_logs(
                self.formatException(record.exc_info)
            )

        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str = "INFO") -> None:
    """Install the PII-safe JSON formatter on the root logger."""
    handler = logging.StreamHandler()
    handler.setFormatter(PIISafeJSONFormatter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
