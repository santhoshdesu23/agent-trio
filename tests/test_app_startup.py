"""Tests for application factory startup, configuration validation, and DB health."""

from __future__ import annotations

import pytest

from app import create_app
from app.config import ConfigurationError
from app.db.mongo import extract_database_name
from app.logging_config import redact_sensitive_text


def test_app_startup_and_health_endpoint(client):
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload == {"data": {"status": "ok", "database": "connected"}}


def test_health_endpoint_handles_db_failure_gracefully(client, monkeypatch):
    monkeypatch.setattr(
        "app.routes.api_v1.check_database_health",
        lambda: False,
    )
    response = client.get("/api/v1/health")
    assert response.status_code == 503
    payload = response.get_json()
    assert payload == {"data": {"status": "degraded", "database": "unavailable"}}


def test_startup_rejects_missing_or_placeholder_secret_key():
    with pytest.raises(ConfigurationError, match="SECRET_KEY"):
        create_app(
            {
                "FLASK_ENV": "testing",
                "SECRET_KEY": "replace-with-strong-random-secret",
                "MONGODB_URI": "mongodb://127.0.0.1:27017/agent_trio_test",
            }
        )


def test_startup_rejects_missing_database_url(monkeypatch):
    monkeypatch.delenv("MONGODB_URI", raising=False)
    with pytest.raises(ConfigurationError, match="MONGODB_URI"):
        create_app(
            {
                "FLASK_ENV": "testing",
                "SECRET_KEY": "a-valid-secret-key-for-testing-purposes-only",
                "MONGODB_URI": "",
            }
        )


def test_startup_rejects_short_production_secret():
    with pytest.raises(ConfigurationError, match="32 characters"):
        create_app(
            {
                "FLASK_ENV": "production",
                "SECRET_KEY": "too-short-secret",
                "MONGODB_URI": "mongodb://127.0.0.1:27017/agent_trio_test",
            }
        )


def test_startup_rejects_unknown_flask_env():
    with pytest.raises(ConfigurationError, match="Unsupported FLASK_ENV"):
        create_app(
            {
                "FLASK_ENV": "staging_unknown",
                "SECRET_KEY": "test-suite-cryptographic-secret-key-at-least-32-chars",
                "MONGODB_URI": "mongodb://127.0.0.1:27017/agent_trio_test",
            }
        )


def test_sensitive_log_redaction():
    raw = "Auth attempt failed password=MySecret123 token=abc.def.ghi"
    redacted = redact_sensitive_text(raw)
    assert "MySecret123" not in redacted
    assert "abc.def.ghi" not in redacted
    assert "password=[REDACTED]" in redacted
    assert "token=[REDACTED]" in redacted


def test_extract_database_name_handles_mongo_uris():
    assert extract_database_name("mongodb://127.0.0.1:27017/agent_trio_test") == "agent_trio_test"
    assert extract_database_name("mongodb+srv://user:pass@cluster.mongodb.net/prod_db?retryWrites=true") == "prod_db"
    assert extract_database_name("mongodb://127.0.0.1:27017", "custom_db") == "custom_db"


def test_run_py_entrypoint_exports_app(monkeypatch):
    import importlib
    import os
    import mongomock

    monkeypatch.setenv("FLASK_ENV", "testing")
    monkeypatch.setenv("SECRET_KEY", "test-suite-cryptographic-secret-key-at-least-32-chars")
    monkeypatch.setenv(
        "MONGODB_URI",
        os.getenv("TEST_MONGODB_URI", "mongodb://127.0.0.1:27017/agent_trio_test"),
    )
    run_module = importlib.import_module("run")
    assert run_module.app is not None
    assert run_module.app.name == "app"


def test_vercel_entrypoint_and_production_smoke(monkeypatch):
    """Verify api/index.py exports Flask app, missing optional AI keys don't crash, and core routes respond."""
    import importlib
    import mongomock

    monkeypatch.setenv("VERCEL", "1")
    app = create_app(
        {
            "FLASK_ENV": "production",
            "SECRET_KEY": "prod-test-secret-key-with-at-least-32-characters",
            "MONGODB_URI": "mongodb://127.0.0.1:27017/agent_trio_test",
            "MONGO_CLIENT_OVERRIDE": mongomock.MongoClient(),
            "GEMINI_API_KEY": "",
            "GEMINI_API_KEY_1": "",
            "GEMINI_API_KEY_2": "",
            "GEMINI_API_KEY_3": "",
            "GROQ_API_KEY": "",
            "GROQ_API_KEY_1": "",
            "GROQ_API_KEY_2": "",
            "GROQ_API_KEY_3": "",
        }
    )
    client = app.test_client()
    assert client.get("/").status_code == 200
    assert client.get("/static/css/main.css").status_code == 200
    assert client.get("/login").status_code == 200
    assert client.get("/register").status_code == 200

    run_module = importlib.import_module("run")
    assert run_module.app is not None
    assert run_module.app.name == "app"


def test_ensure_indexes_fresh_full_partial_and_idempotent():
    """Verify fresh, fully initialized, partially initialized, and repeated MongoDB index initialization."""
    import mongomock
    from pymongo import ASCENDING
    from app.db.mongo import MongoManager

    mock_client = mongomock.MongoClient()

    # 1. Fresh DB initialization
    mgr = MongoManager()
    mgr._client = mock_client
    mgr._db_name = "fresh_test_db"
    mgr.ensure_indexes()
    fresh_db = mock_client["fresh_test_db"]
    assert "uq_users_email_lower" in fresh_db["users"].index_information()
    assert "uq_events_owner_title_start" in fresh_db["events"].index_information()
    assert "uq_event_plans_current_event" in fresh_db["event_plans"].index_information()
    assert "uq_agent_runs_active_event" in fresh_db["agent_runs"].index_information()
    assert "ix_agent_logs_run_order" in fresh_db["agent_logs"].index_information()
    assert "uq_event_vendors_event_cat_name" in fresh_db["event_vendors"].index_information()
    assert "ix_assistant_msgs_event_user_created" in fresh_db["event_assistant_messages"].index_information()

    # 2. Fully initialized DB: no create_index calls on repeated initialization
    create_calls: list[str] = []
    orig_create = fresh_db["users"].create_index

    def _spy_create_index(*args, **kwargs):
        create_calls.append(kwargs.get("name", ""))
        return orig_create(*args, **kwargs)

    fresh_db["users"].create_index = _spy_create_index  # type: ignore[method-assign]
    mgr.ensure_indexes()
    assert create_calls == []

    # 3. Missing index in a collection other than event_assistant_messages
    fresh_db["events"].drop_index("uq_events_owner_title_start")
    assert "uq_events_owner_title_start" not in fresh_db["events"].index_information()
    mgr.ensure_indexes()
    assert "uq_events_owner_title_start" in fresh_db["events"].index_information()

    # 4. Partially initialized DB (only event_assistant_messages initialized)
    partial_db = mock_client["partial_test_db"]
    partial_db["event_assistant_messages"].create_index([("id", ASCENDING)], unique=True, name="uq_assistant_msgs_id")
    partial_db["event_assistant_messages"].create_index(
        [("event_id", ASCENDING), ("user_id", ASCENDING), ("created_at", ASCENDING)],
        name="ix_assistant_msgs_event_user_created",
    )
    mgr._db_name = "partial_test_db"
    mgr.ensure_indexes()
    assert "uq_users_email_lower" in partial_db["users"].index_information()
    assert "uq_events_owner_title_start" in partial_db["events"].index_information()
    assert "uq_event_plans_current_event" in partial_db["event_plans"].index_information()
    assert "uq_agent_runs_active_event" in partial_db["agent_runs"].index_information()
    assert "ix_agent_logs_run_order" in partial_db["agent_logs"].index_information()
    assert "uq_event_vendors_event_cat_name" in partial_db["event_vendors"].index_information()


