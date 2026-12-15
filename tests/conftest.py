"""Pytest fixtures using isolated MongoDB (TEST_MONGODB_URI or mongomock)."""

from __future__ import annotations

import os
import re

import mongomock
import pytest

from app import create_app
from app.db.mongo import get_mongo_db
from app.security.rate_limit import assistant_rate_limiter, login_rate_limiter

COLLECTIONS = (
    "users",
    "events",
    "event_plans",
    "agent_runs",
    "agent_logs",
    "event_vendors",
    "event_assistant_messages",
)


def extract_csrf_token(html: str) -> str:
    """Extract hidden CSRF token from a rendered HTML form."""
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    if not match:
        raise AssertionError("CSRF token input not found in HTML response")
    return match.group(1)


@pytest.fixture(scope="session")
def app():
    """Create a Flask app configured for isolated MongoDB testing."""
    test_mongo_uri = os.getenv("TEST_MONGODB_URI", "").strip()
    if test_mongo_uri:
        if "test" not in test_mongo_uri.lower():
            raise RuntimeError("Refusing to run test suite against non-test MongoDB URI.")
        config_override = {
            "FLASK_ENV": "testing",
            "TESTING": True,
            "SECRET_KEY": "test-suite-cryptographic-secret-key-at-least-32-chars",
            "MONGODB_URI": test_mongo_uri,
            "MONGODB_DATABASE": os.getenv("MONGODB_DATABASE", "agent_trio_test"),
            "WTF_CSRF_ENABLED": True,
            "LOGIN_RATE_LIMIT_MAX_ATTEMPTS": 5,
            "LOGIN_RATE_LIMIT_WINDOW_SECONDS": 60,
            "GEMINI_API_KEY": "",
            "GEMINI_API_KEY_1": "",
            "GEMINI_API_KEY_2": "",
            "GEMINI_API_KEY_3": "",
            "GROQ_API_KEY": "",
            "GROQ_API_KEY_1": "",
            "GROQ_API_KEY_2": "",
            "GROQ_API_KEY_3": "",
            "AI_AUTO_START_ON_CREATE": False,
        }
    else:
        mock_client = mongomock.MongoClient(tz_aware=True)
        config_override = {
            "FLASK_ENV": "testing",
            "TESTING": True,
            "SECRET_KEY": "test-suite-cryptographic-secret-key-at-least-32-chars",
            "MONGODB_URI": "mongodb://127.0.0.1:27017/agent_trio_test",
            "MONGODB_DATABASE": "agent_trio_test",
            "MONGO_CLIENT_OVERRIDE": mock_client,
            "WTF_CSRF_ENABLED": True,
            "LOGIN_RATE_LIMIT_MAX_ATTEMPTS": 5,
            "LOGIN_RATE_LIMIT_WINDOW_SECONDS": 60,
            "GEMINI_API_KEY": "",
            "GEMINI_API_KEY_1": "",
            "GEMINI_API_KEY_2": "",
            "GEMINI_API_KEY_3": "",
            "GROQ_API_KEY": "",
            "GROQ_API_KEY_1": "",
            "GROQ_API_KEY_2": "",
            "GROQ_API_KEY_3": "",
            "AI_AUTO_START_ON_CREATE": False,
        }

    flask_app = create_app(config_override)
    yield flask_app

    ext = flask_app.extensions.get("mongo")
    if ext is not None:
        ext.close()


@pytest.fixture(autouse=True)
def clean_state(app):
    """Reset MongoDB collections and rate limiters before each test."""
    login_rate_limiter.reset_all()
    assistant_rate_limiter.reset_all()
    with app.app_context():
        db = get_mongo_db()
        for name in COLLECTIONS:
            db[name].delete_many({})
    yield


@pytest.fixture()
def client(app):
    """Flask test client with isolated cookie jar."""
    return app.test_client()


@pytest.fixture()
def csrf_client(client):
    """Fetch a fresh CSRF token bound to the client's current session."""

    def _get_token() -> str:
        resp = client.get("/api/v1/auth/csrf")
        assert resp.status_code == 200
        return resp.get_json()["data"]["csrf_token"]

    return _get_token
