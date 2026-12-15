"""Flask application factory for Agent Trio (MongoDB + Gemini/Groq)."""

from __future__ import annotations

import os
from typing import Any

from dotenv import load_dotenv
from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import resolve_config_class
from app.errors import register_error_handlers
from app.extensions import csrf, mongo
from app.logging_config import configure_logging
from app.security.decorators import load_current_user


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    """Create, configure, and validate the Flask application instance."""
    if test_config is None:
        load_dotenv()

    env_override = test_config.get("FLASK_ENV") if test_config else None
    config_cls = resolve_config_class(env_override)

    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )
    app.config.from_object(config_cls)

    # Core & MongoDB settings from environment before test overrides
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "")
    if not app.config.get("MONGODB_URI"):
        app.config["MONGODB_URI"] = os.getenv("MONGODB_URI", "").strip()
    app.config["MONGODB_DATABASE"] = (
        os.getenv("MONGODB_DATABASE", app.config.get("MONGODB_DATABASE", "agent_trio")).strip()
        or "agent_trio"
    )
    app.config["LOG_LEVEL"] = os.getenv("LOG_LEVEL", app.config.get("LOG_LEVEL", "INFO"))

    # AI Provider & Key Pool settings
    app.config["AI_PROVIDER"] = (
        os.getenv("AI_PROVIDER", app.config.get("AI_PROVIDER", "auto")).strip().lower()
        or "auto"
    )
    app.config["AI_PRIMARY_PROVIDER"] = (
        os.getenv("AI_PRIMARY_PROVIDER", app.config.get("AI_PRIMARY_PROVIDER", "gemini")).strip().lower()
        or "gemini"
    )
    app.config["AI_FALLBACK_PROVIDER"] = (
        os.getenv("AI_FALLBACK_PROVIDER", app.config.get("AI_FALLBACK_PROVIDER", "groq")).strip().lower()
        or "groq"
    )
    app.config["GEMINI_MODEL"] = (
        os.getenv("GEMINI_MODEL", app.config.get("GEMINI_MODEL", "gemini-2.5-flash")).strip()
        or "gemini-2.5-flash"
    )
    for key_name in (
        "GEMINI_API_KEY",
        "GEMINI_API_KEY_1",
        "GEMINI_API_KEY_2",
        "GEMINI_API_KEY_3",
        "GROQ_API_KEY",
        "GROQ_API_KEY_1",
        "GROQ_API_KEY_2",
        "GROQ_API_KEY_3",
    ):
        app.config[key_name] = os.getenv(key_name, app.config.get(key_name, "")).strip()

    app.config["GROQ_MODEL"] = (
        os.getenv("GROQ_MODEL", app.config.get("GROQ_MODEL", "openai/gpt-oss-120b")).strip()
        or "openai/gpt-oss-120b"
    )
    try:
        raw_timeout = float(os.getenv("GROQ_TIMEOUT", str(app.config.get("GROQ_TIMEOUT", 60.0))))
        app.config["GROQ_TIMEOUT"] = max(5.0, min(120.0, raw_timeout))
    except ValueError:
        app.config["GROQ_TIMEOUT"] = 60.0
    try:
        raw_retries = int(os.getenv("GROQ_MAX_RETRIES", str(app.config.get("GROQ_MAX_RETRIES", 3))))
        app.config["GROQ_MAX_RETRIES"] = max(0, min(5, raw_retries))
    except ValueError:
        app.config["GROQ_MAX_RETRIES"] = 3
    try:
        raw_max_wait = float(os.getenv("GROQ_MAX_RETRY_WAIT", str(app.config.get("GROQ_MAX_RETRY_WAIT", 25.0))))
        app.config["GROQ_MAX_RETRY_WAIT"] = max(1.0, min(60.0, raw_max_wait))
    except ValueError:
        app.config["GROQ_MAX_RETRY_WAIT"] = 25.0
    try:
        raw_max_tokens = int(os.getenv("GROQ_MAX_COMPLETION_TOKENS", str(app.config.get("GROQ_MAX_COMPLETION_TOKENS", 4096))))
        app.config["GROQ_MAX_COMPLETION_TOKENS"] = max(1024, min(8192, raw_max_tokens))
    except ValueError:
        app.config["GROQ_MAX_COMPLETION_TOKENS"] = 4096

    for env_key, alias_key, default_val, low_bound in (
        ("GROQ_MAX_TOKENS_MASTERMIND", "AI_MAX_TOKENS_MASTERMIND", 2400, 1024),
        ("GROQ_MAX_TOKENS_WORKHORSE", "AI_MAX_TOKENS_WORKHORSE", 4500, 3000),
        ("GROQ_MAX_TOKENS_DEVILS_ADVOCATE", "AI_MAX_TOKENS_DEVILS_ADVOCATE", 4096, 1024),
    ):
        try:
            raw_alias = os.getenv(alias_key)
            raw_val = raw_alias if raw_alias not in (None, "") else os.getenv(env_key)
            parsed = int(raw_val) if raw_val not in (None, "") else default_val
            bounded = max(low_bound, min(8192, parsed))
            app.config[env_key] = bounded
            if raw_alias not in (None, ""):
                app.config[alias_key] = bounded
        except ValueError:
            app.config[env_key] = default_val

    try:
        raw_attempts = os.getenv("AI_MAX_CORRECTION_ATTEMPTS")
        parsed_attempts = int(raw_attempts) if raw_attempts not in (None, "") else 3
        app.config["AI_MAX_CORRECTION_ATTEMPTS"] = max(0, min(3, parsed_attempts))
    except ValueError:
        app.config["AI_MAX_CORRECTION_ATTEMPTS"] = 3

    try:
        raw_quota_cd = os.getenv("AI_QUOTA_COOLDOWN_SECONDS")
        parsed_quota_cd = float(raw_quota_cd) if raw_quota_cd not in (None, "") else 300.0
        app.config["AI_QUOTA_COOLDOWN_SECONDS"] = max(10.0, min(86400.0, parsed_quota_cd))
    except ValueError:
        app.config["AI_QUOTA_COOLDOWN_SECONDS"] = 300.0

    if test_config:
        app.config.update(test_config)

    # Fail fast on missing/unsafe configuration
    try:
        config_cls.validate(app.config)
    except Exception as exc:
        app.logger.error("Configuration validation failed: %s", type(exc).__name__)
        raise

    if not app.debug and not app.testing:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)

    configure_logging(app.logger, app.config["LOG_LEVEL"])

    # Initialize extensions (MongoDB + CSRF)
    try:
        mongo.init_app(app)
        csrf.init_app(app)
    except Exception as exc:
        app.logger.error("Extension/MongoDB initialization failed: %s", type(exc).__name__, exc_info=True)
        raise

    try:
        from app.routes import api_events_bp, api_v1_bp, web_bp

        app.register_blueprint(web_bp)
        app.register_blueprint(api_v1_bp)
        app.register_blueprint(api_events_bp)
    except Exception as exc:
        app.logger.error("Blueprint registration failed: %s", type(exc).__name__, exc_info=True)
        raise

    register_error_handlers(app)

    @app.context_processor
    def inject_user_context() -> dict[str, Any]:
        return {"current_user": load_current_user()}

    @app.after_request
    def apply_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    app.logger.info("Agent Trio Flask application initialized env=%s", app.config.get("FLASK_ENV", "unknown"))
    return app
