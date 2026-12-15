"""Structured logging setup with automatic redaction of sensitive values."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any

from flask import has_request_context, request


_SENSITIVE_PATTERN = re.compile(
    r"(password|passwd|secret|token|authorization|cookie|csrf|api_key|groq_api_key(?:_[123])?|gemini_api_key(?:_[123])?|mongodb_uri)\s*[:=]\s*[^\s,;]+",
    re.IGNORECASE,
)
_QUOTED_SENSITIVE_PATTERN = re.compile(
    r'(["\'])(password|passwd|secret|token|authorization|cookie|csrf|api_key|groq_api_key(?:_[123])?|gemini_api_key(?:_[123])?|mongodb_uri)\1\s*:\s*(["\'])(?:(?!\3).)*\3',
    re.IGNORECASE,
)
_BEARER_PATTERN = re.compile(r"\bBearer\s+[^\s,;\"']+", re.IGNORECASE)
_GROQ_KEY_PATTERN = re.compile(r"gsk_[A-Za-z0-9_-]+")
_GEMINI_KEY_PATTERN = re.compile(r"AIza[A-Za-z0-9_-]+")
_MONGO_URI_CRED_PATTERN = re.compile(r"(mongodb(?:\+srv)?://[^:/@\s]+:)[^@\s]+(@)", re.IGNORECASE)


def redact_sensitive_text(message: str) -> str:
    """Mask credential-like key/value pairs, Bearer tokens, MongoDB passwords, and AI keys."""
    cleaned = _QUOTED_SENSITIVE_PATTERN.sub(r'\1\2\1: \3[REDACTED]\3', message)
    cleaned = _BEARER_PATTERN.sub("Bearer [REDACTED]", cleaned)
    cleaned = _SENSITIVE_PATTERN.sub(r"\1=[REDACTED]", cleaned)
    cleaned = _MONGO_URI_CRED_PATTERN.sub(r"\1[REDACTED]\2", cleaned)
    cleaned = _GROQ_KEY_PATTERN.sub("gsk_[REDACTED]", cleaned)
    return _GEMINI_KEY_PATTERN.sub("AIza[REDACTED]", cleaned)


class StructuredLogFormatter(logging.Formatter):
    """Formats log records as single-line structured JSON."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_sensitive_text(record.getMessage()),
        }

        if has_request_context():
            payload["method"] = request.method
            payload["path"] = request.path

        if record.exc_info and record.exc_info[0] is not None:
            payload["exception_type"] = record.exc_info[0].__name__

        return json.dumps(payload, default=str)


def configure_logging(app_logger: logging.Logger, level_name: str = "INFO") -> None:
    """Configure root and Flask app loggers with structured output."""
    numeric_level = getattr(logging, level_name.upper(), logging.INFO)
    handler = logging.StreamHandler()
    handler.setFormatter(StructuredLogFormatter())

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(numeric_level)

    app_logger.handlers.clear()
    app_logger.propagate = True
    app_logger.setLevel(numeric_level)

    # Keep third-party HTTP client logs quiet so URLs/headers never spam logs.
    for noisy_logger in ("httpx", "httpcore", "groq"):
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)
