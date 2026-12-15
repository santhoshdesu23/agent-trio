"""Vercel WSGI entrypoint for Agent Trio."""

from __future__ import annotations

import logging
import os
import sys
import traceback

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

try:
    from app import create_app

    app = create_app()
except Exception as exc:  # pragma: no cover - surfaced in Vercel function logs
    _logger = logging.getLogger("app.vercel")
    try:
        from app.logging_config import redact_sensitive_text

        _msg = redact_sensitive_text(f"{type(exc).__name__}: {exc}")
        _tb = redact_sensitive_text(traceback.format_exc())
    except Exception:
        _msg = type(exc).__name__
        _tb = ""
    _logger.error("Vercel WSGI startup failed (%s)\n%s", _msg, _tb)
    raise
