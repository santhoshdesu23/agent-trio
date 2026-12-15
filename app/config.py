"""Environment-based application configuration and startup validation (MongoDB + Gemini/Groq)."""

from __future__ import annotations

import os
from datetime import timedelta
from typing import Any


PLACEHOLDER_SECRETS = {
    "",
    "replace-with-strong-random-secret",
    "changeme",
    "dev",
    "secret",
}


class ConfigurationError(RuntimeError):
    """Raised when required environment configuration is missing or unsafe."""


class BaseConfig:
    """Shared base configuration across all environments."""

    SECRET_KEY: str = ""

    # MongoDB Configuration
    MONGODB_URI: str = ""
    MONGODB_DATABASE: str = "agent_trio"
    MONGODB_CONNECT_TIMEOUT_MS: int = 5000
    MONGODB_SERVER_SELECTION_TIMEOUT_MS: int = 5000
    MONGODB_MAX_POOL_SIZE: int = 50

    # Security & Session Cookie Defaults
    SESSION_COOKIE_NAME: str = "agent_trio_session"
    SESSION_COOKIE_HTTPONLY: bool = True
    SESSION_COOKIE_SAMESITE: str = "Lax"
    SESSION_COOKIE_SECURE: bool = False
    PERMANENT_SESSION_LIFETIME: timedelta = timedelta(hours=8)
    WTF_CSRF_ENABLED: bool = True
    WTF_CSRF_TIME_LIMIT: int = 3600

    # Rate Limiting
    LOGIN_RATE_LIMIT_MAX_ATTEMPTS: int = 5
    LOGIN_RATE_LIMIT_WINDOW_SECONDS: int = 300
    ASSISTANT_RATE_LIMIT_MAX: int = 20
    ASSISTANT_RATE_LIMIT_WINDOW_SECONDS: int = 60

    # Event Defaults
    DEFAULT_EVENT_CURRENCY: str = "INR"
    DEFAULT_EVENT_TIMEZONE: str = "UTC"

    # Logging
    LOG_LEVEL: str = "INFO"

    # AI Integration (Gemini primary + Groq fallback shared key pools)
    AI_PROVIDER: str = "auto"
    AI_PRIMARY_PROVIDER: str = "gemini"
    AI_FALLBACK_PROVIDER: str = "groq"

    GEMINI_API_KEY: str = ""
    GEMINI_API_KEY_1: str = ""
    GEMINI_API_KEY_2: str = ""
    GEMINI_API_KEY_3: str = ""
    GEMINI_MODEL: str = "gemini-2.5-flash"

    GROQ_API_KEY: str = ""
    GROQ_API_KEY_1: str = ""
    GROQ_API_KEY_2: str = ""
    GROQ_API_KEY_3: str = ""
    GROQ_MODEL: str = "openai/gpt-oss-120b"

    GROQ_TIMEOUT: float = 60.0
    GROQ_MAX_RETRIES: int = 3
    GROQ_MAX_RETRY_WAIT: float = 25.0
    GROQ_MAX_COMPLETION_TOKENS: int = 4096
    GROQ_MAX_TOKENS_MASTERMIND: int = 2400
    GROQ_MAX_TOKENS_WORKHORSE: int = 4500
    GROQ_MAX_TOKENS_DEVILS_ADVOCATE: int = 4096
    AI_MAX_CORRECTION_ATTEMPTS: int = 3
    AI_QUOTA_COOLDOWN_SECONDS: float = 300.0

    @classmethod
    def validate(cls, config_mapping: dict[str, Any]) -> None:
        """Validate essential startup settings and fail fast on missing/unsafe values."""
        missing: list[str] = []

        secret_key = (config_mapping.get("SECRET_KEY") or "").strip()
        if not secret_key or secret_key in PLACEHOLDER_SECRETS:
            missing.append("SECRET_KEY (must be a strong, non-placeholder value)")

        mongo_uri = (config_mapping.get("MONGODB_URI") or "").strip()
        if not mongo_uri and config_mapping.get("MONGO_CLIENT_OVERRIDE") is None:
            missing.append("MONGODB_URI")
        elif mongo_uri and not (
            mongo_uri.startswith("mongodb://") or mongo_uri.startswith("mongodb+srv://")
        ):
            missing.append("MONGODB_URI (must start with mongodb:// or mongodb+srv://)")

        if missing:
            raise ConfigurationError(
                "Invalid or missing required configuration: " + ", ".join(missing)
            )


class DevelopmentConfig(BaseConfig):
    """Local development configuration."""

    DEBUG: bool = True
    TESTING: bool = False
    SESSION_COOKIE_SECURE: bool = False


class TestingConfig(BaseConfig):
    """Isolated test configuration (never touches dev/prod DB)."""

    DEBUG: bool = False
    TESTING: bool = True
    SESSION_COOKIE_SECURE: bool = False
    WTF_CSRF_ENABLED: bool = True
    LOGIN_RATE_LIMIT_MAX_ATTEMPTS: int = 5
    LOGIN_RATE_LIMIT_WINDOW_SECONDS: int = 60


class ProductionConfig(BaseConfig):
    """Hardened production configuration."""

    DEBUG: bool = False
    TESTING: bool = False
    SESSION_COOKIE_SECURE: bool = True

    @classmethod
    def validate(cls, config_mapping: dict[str, Any]) -> None:
        super().validate(config_mapping)
        secret_key = (config_mapping.get("SECRET_KEY") or "").strip()
        if len(secret_key) < 32:
            raise ConfigurationError(
                "SECRET_KEY must be at least 32 characters long in production."
            )
        if not config_mapping.get("SESSION_COOKIE_SECURE", False):
            raise ConfigurationError(
                "SESSION_COOKIE_SECURE must be enabled in production."
            )


CONFIG_BY_ENV: dict[str, type[BaseConfig]] = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}


def resolve_config_class(env_name: str | None = None) -> type[BaseConfig]:
    """Resolve configuration class from FLASK_ENV, failing on unknown values."""
    resolved = (env_name or os.getenv("FLASK_ENV") or "development").strip().lower()
    if resolved not in CONFIG_BY_ENV:
        valid = ", ".join(sorted(CONFIG_BY_ENV))
        raise ConfigurationError(
            f"Unsupported FLASK_ENV '{resolved}'. Expected one of: {valid}."
        )
    return CONFIG_BY_ENV[resolved]
