"""Tests for centralized 403, 404, and 500 error handlers in HTML and JSON modes."""

from __future__ import annotations

import mongomock
from werkzeug.exceptions import Forbidden, InternalServerError

from app import create_app


def test_404_error_html_and_json(client):
    html_resp = client.get("/nonexistent-page")
    assert html_resp.status_code == 404
    body = html_resp.get_data(as_text=True)
    assert "ERROR 404" in body
    assert "Traceback" not in body

    json_resp = client.get("/api/v1/nonexistent-endpoint")
    assert json_resp.status_code == 404
    assert json_resp.get_json()["error"]["code"] == "NOT_FOUND"


def test_403_and_500_error_handlers_do_not_leak_stack_traces():
    test_app = create_app(
        {
            "FLASK_ENV": "testing",
            "TESTING": False,
            "PROPAGATE_EXCEPTIONS": False,
            "SECRET_KEY": "test-suite-cryptographic-secret-key-at-least-32-chars",
            "MONGODB_URI": "mongodb://127.0.0.1:27017/agent_trio_test",
            "MONGO_CLIENT_OVERRIDE": mongomock.MongoClient(tz_aware=True),
        }
    )

    @test_app.get("/_test/forbidden")
    def trigger_403():
        raise Forbidden()

    @test_app.get("/_test/crash")
    def trigger_500():
        raise InternalServerError()

    @test_app.get("/api/v1/_test/crash")
    def trigger_api_500():
        raise RuntimeError("sensitive internal secret=do-not-expose")

    local_client = test_app.test_client()

    resp_403 = local_client.get("/_test/forbidden")
    assert resp_403.status_code == 403
    assert "ERROR 403" in resp_403.get_data(as_text=True)

    resp_500 = local_client.get("/_test/crash")
    assert resp_500.status_code == 500
    assert "ERROR 500" in resp_500.get_data(as_text=True)

    api_500 = local_client.get("/api/v1/_test/crash")
    assert api_500.status_code == 500
    payload = api_500.get_json()
    assert payload == {
        "error": {
            "code": "INTERNAL_ERROR",
            "message": "An unexpected server error occurred.",
        }
    }
    assert "do-not-expose" not in api_500.get_data(as_text=True)


def test_error_handlers_import_without_sqlalchemy_and_handle_pymongo(monkeypatch):
    """Verify app.errors imports without sqlalchemy and maps PyMongo errors safely."""
    import builtins
    import importlib
    import sys
    from pymongo.errors import ConnectionFailure, PyMongoError

    real_import = builtins.__import__

    def _block_sqlalchemy(name, *args, **kwargs):
        if name == "sqlalchemy" or name.startswith("sqlalchemy."):
            raise ModuleNotFoundError("No module named 'sqlalchemy'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_sqlalchemy)
    sys.modules.pop("app.errors", None)
    errors_mod = importlib.import_module("app.errors")
    assert hasattr(errors_mod, "register_error_handlers")

    test_app = create_app(
        {
            "FLASK_ENV": "testing",
            "TESTING": False,
            "PROPAGATE_EXCEPTIONS": False,
            "SECRET_KEY": "test-suite-cryptographic-secret-key-at-least-32-chars",
            "MONGODB_URI": "mongodb://127.0.0.1:27017/agent_trio_test",
            "MONGO_CLIENT_OVERRIDE": mongomock.MongoClient(tz_aware=True),
        }
    )

    @test_app.get("/api/v1/_test/db-down")
    def trigger_db_down():
        raise ConnectionFailure("mongodb+srv://user:secretpass@cluster.example.net")

    @test_app.get("/api/v1/_test/db-err")
    def trigger_db_err():
        raise PyMongoError("internal db error")

    local_client = test_app.test_client()
    r503 = local_client.get("/api/v1/_test/db-down")
    assert r503.status_code == 503
    assert r503.get_json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert "secretpass" not in r503.get_data(as_text=True)

    r500 = local_client.get("/api/v1/_test/db-err")
    assert r500.status_code == 500
    assert r500.get_json()["error"]["code"] == "DATABASE_ERROR"

