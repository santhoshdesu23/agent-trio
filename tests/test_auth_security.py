"""Tests for registration, password hashing, login, logout, and enumeration protection."""

from __future__ import annotations

from app.db.mongo import get_mongo_db
from app.models.user import User
from app.security.passwords import hash_password, verify_password


def _register_api(client, csrf_token: str, **overrides):
    payload = {
        "full_name": "Alex Morgan",
        "email": "Alex.Morgan@Example.com",
        "password": "StrongPass123",
        "confirm_password": "StrongPass123",
        "timezone": "UTC",
    }
    payload.update(overrides)
    return client.post(
        "/api/v1/auth/register",
        json=payload,
        headers={"X-CSRFToken": csrf_token},
    )


def test_password_hashing_uses_argon2_and_never_stores_plaintext():
    hashed = hash_password("SecurePass99")
    assert hashed.startswith("$argon2")
    assert "SecurePass99" not in hashed
    assert verify_password(hashed, "SecurePass99") is True
    assert verify_password(hashed, "WrongPass99") is False


def test_registration_creates_user_with_hashed_password_and_session(app, client, csrf_client):
    token = csrf_client()
    resp = _register_api(client, token)
    assert resp.status_code == 201
    data = resp.get_json()["data"]["user"]
    assert data["email"] == "alex.morgan@example.com"
    assert "password_hash" not in data
    assert "password" not in data

    with app.app_context():
        doc = get_mongo_db()["users"].find_one()
        assert doc is not None
        user = User.from_doc(doc)
        assert user.email == "alex.morgan@example.com"
        assert user.password_hash.startswith("$argon2")
        assert user.password_hash != "StrongPass123"


def test_duplicate_email_registration_rejected_case_insensitively(app, client, csrf_client):
    token = csrf_client()
    first = _register_api(client, token, email="team@example.com")
    assert first.status_code == 201

    # Fetch fresh CSRF token after session rotation on register, then logout
    token = csrf_client()
    logout_resp = client.post("/api/v1/auth/logout", headers={"X-CSRFToken": token})
    assert logout_resp.status_code == 200
    token = csrf_client()

    second = _register_api(client, token, email="TEAM@example.com")
    assert second.status_code == 409
    assert second.get_json()["error"]["code"] == "REGISTRATION_CONFLICT"

    with app.app_context():
        users = list(get_mongo_db()["users"].find())
        assert len(users) == 1


def test_login_valid_and_invalid_credentials_prevent_enumeration(client, csrf_client):
    token = csrf_client()
    _register_api(client, token, email="user@example.com")
    token = csrf_client()
    client.post("/api/v1/auth/logout", headers={"X-CSRFToken": token})

    token = csrf_client()
    wrong_pw = client.post(
        "/api/v1/auth/login",
        json={"email": "user@example.com", "password": "WrongPassword1"},
        headers={"X-CSRFToken": token},
    )
    missing_user = client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.com", "password": "WrongPassword1"},
        headers={"X-CSRFToken": token},
    )

    assert wrong_pw.status_code == 401
    assert missing_user.status_code == 401
    assert wrong_pw.get_json() == missing_user.get_json()
    assert wrong_pw.get_json()["error"]["message"] == "Invalid email or password."

    valid = client.post(
        "/api/v1/auth/login",
        json={"email": "USER@example.com", "password": "StrongPass123"},
        headers={"X-CSRFToken": token},
    )
    assert valid.status_code == 200
    assert valid.get_json()["data"]["user"]["email"] == "user@example.com"


def test_html_login_register_and_logout_flow(client, csrf_client):
    token = csrf_client()
    reg_resp = client.post(
        "/register",
        data={
            "csrf_token": token,
            "full_name": "Jordan Lee",
            "email": "jordan@example.com",
            "timezone": "America/New_York",
            "password": "ValidPassword1",
            "confirm_password": "ValidPassword1",
        },
        follow_redirects=True,
    )
    assert reg_resp.status_code == 200
    html = reg_resp.get_data(as_text=True)
    assert "Welcome, Jordan Lee" in html
    assert "No events yet" in html

    # Sign out via POST with CSRF
    token = csrf_client()
    logout_resp = client.post(
        "/logout",
        data={"csrf_token": token},
        follow_redirects=False,
    )
    assert logout_resp.status_code == 302
    assert "/login" in logout_resp.headers["Location"]

    # Protected dashboard must now redirect back to login
    dash_resp = client.get("/dashboard", follow_redirects=False)
    assert dash_resp.status_code == 302
    assert "/login" in dash_resp.headers["Location"]
