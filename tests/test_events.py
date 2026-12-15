"""Phase 2 tests for Event CRUD, REST APIs, ownership/IDOR security, and DB constraints."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.models.event import Event
from tests.conftest import extract_csrf_token


def _future_date_str(days_ahead: int = 10) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days_ahead)).strftime("%Y-%m-%d")


def _register_and_get_csrf(client, *, email: str, full_name: str = "Event Owner") -> tuple[str, str]:
    csrf_resp = client.get("/api/v1/auth/csrf")
    token = csrf_resp.get_json()["data"]["csrf_token"]
    reg_resp = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": full_name,
            "email": email,
            "password": "Password123",
            "confirm_password": "Password123",
            "timezone": "UTC",
        },
        headers={"X-CSRFToken": token},
    )
    assert reg_resp.status_code == 201
    user_id = reg_resp.get_json()["data"]["user"]["id"]
    fresh_token = client.get("/api/v1/auth/csrf").get_json()["data"]["csrf_token"]
    return user_id, fresh_token


def _valid_event_payload(**overrides) -> dict:
    payload = {
        "title": "Annual Leadership Summit",
        "description": "Executive planning offsite and keynote dinner.",
        "event_type": "conference",
        "event_date": _future_date_str(15),
        "start_time": "10:00",
        "end_time": "16:30",
        "timezone": "UTC",
        "location": "Grand Hall, Austin",
        "guest_count": 120,
        "budget_total": "15000.50",
        "currency": "USD",
    }
    payload.update(overrides)
    return payload


def test_event_crud_via_api_and_v1_alias(client):
    user_id, token = _register_and_get_csrf(client, email="owner@example.com")

    # Create event (including untrusted owner_user_id in body which MUST be ignored)
    bad_owner = str(uuid.uuid4())
    create_resp = client.post(
        "/api/events",
        json=_valid_event_payload(owner_user_id=bad_owner),
        headers={"X-CSRFToken": token},
    )
    assert create_resp.status_code == 201
    created = create_resp.get_json()["data"]["event"]
    assert created["owner_user_id"] == user_id
    assert created["owner_user_id"] != bad_owner
    assert created["budget_total"] == "15000.50"
    assert created["duration_minutes"] == 390
    event_id = created["id"]

    # Create second event via /api/v1/events using duration_minutes instead of end_time
    create_v1 = client.post(
        "/api/v1/events",
        json={
            "title": "Evening Workshop",
            "event_type": "workshop",
            "event_date": _future_date_str(20),
            "start_time": "18:00",
            "duration_minutes": 150,
            "timezone": "UTC",
            "location": "Studio B",
            "guest_count": 30,
            "budget_total": 2400,
        },
        headers={"X-CSRFToken": token},
    )
    assert create_v1.status_code == 201
    assert create_v1.get_json()["data"]["event"]["duration_minutes"] == 150

    # List events
    list_resp = client.get("/api/events")
    assert list_resp.status_code == 200
    assert list_resp.get_json()["data"]["count"] == 2

    # Get single event
    get_resp = client.get(f"/api/events/{event_id}")
    assert get_resp.status_code == 200
    assert get_resp.get_json()["data"]["event"]["title"] == "Annual Leadership Summit"

    # PATCH partial update
    patch_resp = client.patch(
        f"/api/events/{event_id}",
        json={"guest_count": 150, "budget_total": "18500.75"},
        headers={"X-CSRFToken": token},
    )
    assert patch_resp.status_code == 200
    patched = patch_resp.get_json()["data"]["event"]
    assert patched["guest_count"] == 150
    assert patched["budget_total"] == "18500.75"

    # PUT full replacement
    put_resp = client.put(
        f"/api/v1/events/{event_id}",
        json=_valid_event_payload(title="Updated Summit", guest_count=175),
        headers={"X-CSRFToken": token},
    )
    assert put_resp.status_code == 200
    assert put_resp.get_json()["data"]["event"]["title"] == "Updated Summit"
    assert put_resp.get_json()["data"]["event"]["guest_count"] == 175

    # DELETE event
    del_resp = client.delete(
        f"/api/events/{event_id}",
        headers={"X-CSRFToken": token},
    )
    assert del_resp.status_code == 200
    assert del_resp.get_json()["data"]["deleted"] is True

    # Confirm 404 after deletion
    after_del = client.get(f"/api/events/{event_id}")
    assert after_del.status_code == 404


def test_event_validation_rejects_invalid_and_missing_inputs(client):
    _, token = _register_and_get_csrf(client, email="val@example.com")

    # Missing required fields
    missing_resp = client.post(
        "/api/events",
        json={"title": "Incomplete"},
        headers={"X-CSRFToken": token},
    )
    assert missing_resp.status_code == 422
    assert missing_resp.get_json()["error"]["code"] == "VALIDATION_ERROR"

    # Past date
    past_date = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y-%m-%d")
    past_resp = client.post(
        "/api/events",
        json=_valid_event_payload(event_date=past_date),
        headers={"X-CSRFToken": token},
    )
    assert past_resp.status_code == 422

    # End time before start time
    inverted_resp = client.post(
        "/api/events",
        json=_valid_event_payload(start_time="15:00", end_time="13:00"),
        headers={"X-CSRFToken": token},
    )
    assert inverted_resp.status_code == 422

    # Zero / negative budget and guest count, plus boolean trap
    for bad_fields in (
        {"guest_count": 0},
        {"guest_count": -5},
        {"guest_count": True},
        {"budget_total": 0},
        {"budget_total": "-100.00"},
        {"budget_total": True},
        {"currency": "US"},
    ):
        resp = client.post(
            "/api/events",
            json=_valid_event_payload(**bad_fields),
            headers={"X-CSRFToken": token},
        )
        assert resp.status_code == 422


def test_duplicate_event_rejected_with_409(client):
    _, token = _register_and_get_csrf(client, email="dup@example.com")
    payload = _valid_event_payload(title="Board Retreat")
    first = client.post("/api/events", json=payload, headers={"X-CSRFToken": token})
    assert first.status_code == 201

    # Case-variant title at exact same start time -> 409 Conflict
    second = client.post(
        "/api/events",
        json=_valid_event_payload(title="board retreat"),
        headers={"X-CSRFToken": token},
    )
    assert second.status_code == 409
    assert second.get_json()["error"]["code"] == "DUPLICATE_EVENT"


def test_unauthenticated_and_csrf_protection_on_event_endpoints(client):
    # Unauthenticated API requests -> 401
    assert client.get("/api/events").status_code == 401
    assert client.get(f"/api/events/{uuid.uuid4()}").status_code == 401

    # Unauthenticated HTML requests -> 302 redirect to /login
    assert client.get("/events/new", follow_redirects=False).status_code == 302

    # Missing CSRF token -> 400 CSRF_INVALID
    _, _ = _register_and_get_csrf(client, email="csrf@example.com")
    no_csrf = client.post("/api/events", json=_valid_event_payload())
    assert no_csrf.status_code == 400
    assert no_csrf.get_json()["error"]["code"] == "CSRF_INVALID"


def test_cross_user_event_access_prevented_idor(app, client):
    client_a = app.test_client()
    client_b = app.test_client()

    _, token_a = _register_and_get_csrf(client_a, email="usera@example.com", full_name="User A")
    _, token_b = _register_and_get_csrf(client_b, email="userb@example.com", full_name="User B")

    create_resp = client_a.post(
        "/api/events",
        json=_valid_event_payload(title="User A Private Gala"),
        headers={"X-CSRFToken": token_a},
    )
    event_id = create_resp.get_json()["data"]["event"]["id"]

    # User B list does not include User A's event
    list_b = client_b.get("/api/events")
    assert list_b.status_code == 200
    assert list_b.get_json()["data"]["count"] == 0

    # User B API access -> 404 Not Found (does not leak existence)
    assert client_b.get(f"/api/events/{event_id}").status_code == 404
    assert (
        client_b.patch(
            f"/api/events/{event_id}",
            json={"title": "Hijacked"},
            headers={"X-CSRFToken": token_b},
        ).status_code
        == 404
    )
    assert (
        client_b.put(
            f"/api/events/{event_id}",
            json=_valid_event_payload(title="Hijacked"),
            headers={"X-CSRFToken": token_b},
        ).status_code
        == 404
    )
    assert (
        client_b.delete(
            f"/api/events/{event_id}",
            headers={"X-CSRFToken": token_b},
        ).status_code
        == 404
    )

    # User B HTML access -> 404 Not Found
    assert client_b.get(f"/events/{event_id}").status_code == 404
    assert client_b.get(f"/events/{event_id}/edit").status_code == 404
    assert (
        client_b.post(
            f"/events/{event_id}/delete",
            data={"csrf_token": token_b},
        ).status_code
        == 404
    )

    # Invalid UUID -> 404
    assert client_a.get("/api/events/not-a-valid-uuid").status_code == 404


def test_event_database_check_constraints_enforced(app, client):
    user_id, _ = _register_and_get_csrf(client, email="dbchecks@example.com")
    owner_uuid = uuid.UUID(user_id)
    now = datetime.now(timezone.utc) + timedelta(days=5)

    with app.app_context():
        # end_at <= start_at rejected by model validation
        with pytest.raises(ValueError):
            Event(
                owner_user_id=owner_uuid,
                title="Bad Time",
                event_type="conference",
                start_at=now,
                end_at=now - timedelta(hours=1),
                timezone="UTC",
                location="Room 1",
                guest_count=10,
                budget_total=Decimal("500.00"),
            )

        # guest_count <= 0 rejected by model validation
        with pytest.raises(ValueError):
            Event(
                owner_user_id=owner_uuid,
                title="Bad Guests",
                event_type="conference",
                start_at=now,
                end_at=now + timedelta(hours=2),
                timezone="UTC",
                location="Room 1",
                guest_count=0,
                budget_total=Decimal("500.00"),
            )

        # budget_total <= 0 rejected by model validation
        with pytest.raises(ValueError):
            Event(
                owner_user_id=owner_uuid,
                title="Bad Budget",
                event_type="conference",
                start_at=now,
                end_at=now + timedelta(hours=2),
                timezone="UTC",
                location="Room 1",
                guest_count=10,
                budget_total=Decimal("0.00"),
            )


def test_html_event_crud_workflow(client):
    _register_and_get_csrf(client, email="htmluser@example.com", full_name="HTML Planner")

    # Open Create Event page
    new_page = client.get("/events/new")
    assert new_page.status_code == 200
    csrf_token = extract_csrf_token(new_page.get_data(as_text=True))

    # Submit Create Event form
    create_resp = client.post(
        "/events/new",
        data={
            "csrf_token": csrf_token,
            "title": "Spring Founders Dinner",
            "event_type": "private_dinner",
            "timezone": "UTC",
            "event_date": _future_date_str(12),
            "start_time": "19:00",
            "end_time": "22:00",
            "location": "The Conservatory",
            "guest_count": "45",
            "budget_total": "4200.00",
            "currency": "USD",
            "description": "Intimate founders celebration.",
        },
        follow_redirects=True,
    )
    assert create_resp.status_code == 200
    detail_html = create_resp.get_data(as_text=True)
    assert "Spring Founders Dinner" in detail_html
    assert "Event created successfully." in detail_html
    assert "AI Planning Studio" in detail_html

    # Dashboard shows created event and summary stats
    dash_html = client.get("/dashboard").get_data(as_text=True)
    assert "Spring Founders Dinner" in dash_html
    assert "$4,200.00" in dash_html

    # Find event ID from API and test Edit + Delete HTML flow
    event_id = client.get("/api/events").get_json()["data"]["events"][0]["id"]
    edit_page = client.get(f"/events/{event_id}/edit")
    assert edit_page.status_code == 200
    edit_csrf = extract_csrf_token(edit_page.get_data(as_text=True))

    edit_resp = client.post(
        f"/events/{event_id}/edit",
        data={
            "csrf_token": edit_csrf,
            "title": "Spring Founders Gala",
            "event_type": "gala",
            "timezone": "UTC",
            "event_date": _future_date_str(12),
            "start_time": "19:00",
            "end_time": "22:30",
            "location": "The Conservatory",
            "guest_count": "60",
            "budget_total": "6500.00",
            "currency": "USD",
            "description": "Expanded gala edition.",
        },
        follow_redirects=True,
    )
    assert edit_resp.status_code == 200
    updated_detail = edit_resp.get_data(as_text=True)
    assert "Spring Founders Gala" in updated_detail
    assert "Event updated successfully." in updated_detail

    # Delete via HTML POST
    del_csrf = extract_csrf_token(updated_detail)
    del_resp = client.post(
        f"/events/{event_id}/delete",
        data={"csrf_token": del_csrf},
        follow_redirects=True,
    )
    assert del_resp.status_code == 200
    assert "Event deleted." in del_resp.get_data(as_text=True)
    assert "No events yet" in del_resp.get_data(as_text=True)


def test_dashboard_groups_budgets_by_currency_without_mixing(client):
    _, token = _register_and_get_csrf(client, email="currencies@example.com")

    for title, currency, amount, offset in (
        ("US Summit", "USD", "1500.00", 10),
        ("US Workshop", "USD", "500.00", 12),
        ("Berlin Gala", "EUR", "2500.00", 14),
    ):
        resp = client.post(
            "/api/events",
            json=_valid_event_payload(
                title=title,
                currency=currency,
                budget_total=amount,
                event_date=_future_date_str(offset),
            ),
            headers={"X-CSRFToken": token},
        )
        assert resp.status_code == 201

    dash_html = client.get("/dashboard").get_data(as_text=True)
    assert "USD $2,000.00" in dash_html
    assert "EUR €2,500.00" in dash_html
    assert "4,500.00" not in dash_html


def test_past_event_can_be_edited_while_new_past_event_is_rejected(app, client):
    user_id, token = _register_and_get_csrf(client, email="past@example.com")
    owner_uuid = uuid.UUID(user_id)

    # Creating a new past event via API or HTML is still rejected
    past_date = (datetime.now(timezone.utc) - timedelta(days=5)).strftime("%Y-%m-%d")
    assert (
        client.post(
            "/api/events",
            json=_valid_event_payload(event_date=past_date),
            headers={"X-CSRFToken": token},
        ).status_code
        == 422
    )

    new_page = client.get("/events/new")
    new_csrf = extract_csrf_token(new_page.get_data(as_text=True))
    html_past_create = client.post(
        "/events/new",
        data={
            "csrf_token": new_csrf,
            "title": "Blocked Past Event",
            "event_type": "conference",
            "timezone": "UTC",
            "event_date": past_date,
            "start_time": "10:00",
            "end_time": "12:00",
            "location": "Old Hall",
            "guest_count": "20",
            "budget_total": "1000.00",
            "currency": "USD",
        },
    )
    assert html_past_create.status_code == 200
    assert "must be in the future" in html_past_create.get_data(as_text=True)

    # Existing past event in DB can be edited via PATCH, PUT, and HTML edit
    past_start = datetime.now(timezone.utc) - timedelta(days=10)
    past_end = past_start + timedelta(hours=3)
    with app.app_context():
        past_event = Event(
            owner_user_id=owner_uuid,
            title="Past Retro Event",
            description="Initial notes",
            event_type="workshop",
            start_at=past_start,
            end_at=past_end,
            timezone="UTC",
            location="Archive Room",
            guest_count=25,
            budget_total=Decimal("800.00"),
            currency="USD",
        )
        from app.db.mongo import get_mongo_db
        get_mongo_db()["events"].insert_one(past_event.to_doc())
        past_id = str(past_event.id)

    # PATCH on past event succeeds
    patch_resp = client.patch(
        f"/api/events/{past_id}",
        json={"description": "Post-event summary added", "guest_count": 30},
        headers={"X-CSRFToken": token},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.get_json()["data"]["event"]["guest_count"] == 30

    # PUT on past event still rejects end_at <= start_at
    bad_put = client.put(
        f"/api/events/{past_id}",
        json={
            "title": "Past Retro Event",
            "event_type": "workshop",
            "event_date": past_start.strftime("%Y-%m-%d"),
            "start_time": "15:00",
            "end_time": "13:00",
            "timezone": "UTC",
            "location": "Archive Room",
            "guest_count": 30,
            "budget_total": "800.00",
            "currency": "USD",
        },
        headers={"X-CSRFToken": token},
    )
    assert bad_put.status_code == 422

    # HTML edit on past event succeeds
    edit_page = client.get(f"/events/{past_id}/edit")
    assert edit_page.status_code == 200
    edit_csrf = extract_csrf_token(edit_page.get_data(as_text=True))
    edit_resp = client.post(
        f"/events/{past_id}/edit",
        data={
            "csrf_token": edit_csrf,
            "title": "Past Retro Event Updated",
            "event_type": "workshop",
            "timezone": "UTC",
            "event_date": past_start.strftime("%Y-%m-%d"),
            "end_date": past_end.strftime("%Y-%m-%d"),
            "start_time": past_start.strftime("%H:%M"),
            "end_time": past_end.strftime("%H:%M"),
            "location": "Archive Room",
            "guest_count": "35",
            "budget_total": "950.00",
            "currency": "USD",
            "description": "Updated via HTML",
        },
        follow_redirects=True,
    )
    assert edit_resp.status_code == 200
    assert "Past Retro Event Updated" in edit_resp.get_data(as_text=True)


def test_multiday_event_edit_preserves_dates_timezone_and_duration(client):
    _, token = _register_and_get_csrf(client, email="multiday@example.com")

    start_date = _future_date_str(30)
    end_date = _future_date_str(32)
    create_resp = client.post(
        "/api/events",
        json={
            "title": "Three-Day Global Retreat",
            "description": "Original multi-day agenda.",
            "event_type": "conference",
            "event_date": start_date,
            "end_date": end_date,
            "start_time": "10:00",
            "end_time": "16:30",
            "timezone": "America/New_York",
            "location": "Mountain Lodge",
            "guest_count": 85,
            "budget_total": "24000.00",
            "currency": "USD",
        },
        headers={"X-CSRFToken": token},
    )
    assert create_resp.status_code == 201
    created = create_resp.get_json()["data"]["event"]
    event_id = created["id"]
    original_duration = created["duration_minutes"]
    assert created["event_date"] == start_date
    assert created["end_date"] == end_date
    assert original_duration >= 2880  # >= 48 hours

    # Open edit page and confirm dates, times, and timezone are prefilled
    edit_page = client.get(f"/events/{event_id}/edit")
    assert edit_page.status_code == 200
    edit_html = edit_page.get_data(as_text=True)
    assert f'value="{start_date}"' in edit_html
    assert f'value="{end_date}"' in edit_html
    assert 'value="10:00"' in edit_html
    assert 'value="16:30"' in edit_html
    assert '<option value="America/New_York" selected>' in edit_html

    # Submit form without changing dates/times/timezone (updating only description)
    edit_csrf = extract_csrf_token(edit_html)
    save_resp = client.post(
        f"/events/{event_id}/edit",
        data={
            "csrf_token": edit_csrf,
            "title": "Three-Day Global Retreat",
            "event_type": "conference",
            "timezone": "America/New_York",
            "event_date": start_date,
            "end_date": end_date,
            "start_time": "10:00",
            "end_time": "16:30",
            "duration_minutes": "",
            "location": "Mountain Lodge",
            "guest_count": "85",
            "budget_total": "24000.00",
            "currency": "USD",
            "description": "Updated description only.",
        },
        follow_redirects=True,
    )
    assert save_resp.status_code == 200
    assert "Event updated successfully." in save_resp.get_data(as_text=True)

    # Confirm start_at, end_at, timezone, and duration_minutes are unchanged
    after = client.get(f"/api/events/{event_id}").get_json()["data"]["event"]
    assert after["start_at"] == created["start_at"]
    assert after["end_at"] == created["end_at"]
    assert after["timezone"] == "America/New_York"
    assert after["duration_minutes"] == original_duration
    assert after["description"] == "Updated description only."
