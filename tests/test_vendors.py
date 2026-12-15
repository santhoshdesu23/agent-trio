"""Tests for Increment 3: EventVendor Management, Budget Integration & AI Context."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.ai.prompts import build_event_context_payload, build_vendor_context_summary
from app.models.event import Event
from app.models.vendor import EventVendor
from app.schemas.vendor import (
    VendorCreateInput,
    VendorQuotationInput,
    VendorStatusInput,
    VendorUpdateInput,
)
from app.services.vendor_service import (
    compute_vendor_budget_summary,
    group_vendors_for_comparison,
)
from tests.test_ai_phase3 import (
    _create_sample_event,
    _fake_groq_response,
    _install_mock_groq_sdk,
    _register_and_login,
    _sample_mastermind_dict,
)
from tests.test_ai_phase4 import _clean_da_dict, _clean_workhorse_dict


# ==============================================================================
# Pure-Python Unit Tests (Schemas, Budget Integration, Comparison, AI Context)
# ==============================================================================


def test_vendor_schemas_validate_status_currency_and_decimal_price():
    v = VendorCreateInput(
        name="Royal Catering",
        category="Catering",
        email="quotes@royal.example",
        quoted_price="2500.456",
        currency="inr",
        booking_status="quotation_received",
    )
    assert v.quoted_price == Decimal("2500.46")
    assert v.currency == "INR"

    with pytest.raises(ValidationError):
        VendorCreateInput(name="X", category="Catering")  # name < 2 chars
    with pytest.raises(ValidationError):
        VendorCreateInput(name="Royal", category="Catering", quoted_price="-10")
    with pytest.raises(ValidationError):
        VendorStatusInput(booking_status="paid_in_full")
    with pytest.raises(ValidationError):
        VendorQuotationInput(currency="US")


def test_vendor_budget_integration_and_same_category_comparison():
    event = Event(
        id=uuid.uuid4(),
        owner_user_id=uuid.uuid4(),
        title="Vendor Budget Summit",
        event_type="conference",
        start_at=datetime(2027, 7, 1, 9, 0, tzinfo=timezone.utc),
        end_at=datetime(2027, 7, 1, 17, 0, tzinfo=timezone.utc),
        timezone="UTC",
        location="Main Hall",
        guest_count=100,
        budget_total=Decimal("10000.00"),
        currency="USD",
    )
    plan_dict = {
        "budget_items": [
            {"category": "Catering", "estimated_amount": "4000.00", "actual_amount": "500.00"},
            {"category": "AV", "estimated_amount": "3000.00"},
        ]
    }
    vendors = [
        {
            "id": "v1",
            "name": "Alpha Catering",
            "category": "Catering",
            "budget_category": "Catering",
            "quoted_price": "3200.00",
            "currency": "USD",
            "booking_status": "confirmed",
            "notes": "Confirmed menu",
        },
        {
            "id": "v2",
            "name": "Beta Catering",
            "category": "Catering",
            "budget_category": "Catering",
            "quoted_price": "1500.00",
            "currency": "USD",
            "booking_status": "quotation_received",
            "notes": "Dessert quote",
        },
        {
            "id": "v3",
            "name": "Euro Decor",
            "category": "Decor",
            "budget_category": "Decor",
            "quoted_price": "900.00",
            "currency": "EUR",
            "booking_status": "quotation_received",
            "notes": "EUR quote",
        },
        {
            "id": "v4",
            "name": "Cancelled Caterer",
            "category": "Catering",
            "budget_category": "Catering",
            "quoted_price": "9999.00",
            "currency": "USD",
            "booking_status": "cancelled",
            "notes": "",
        },
    ]

    summary = compute_vendor_budget_summary(event, vendors, plan_dict)
    assert summary["confirmed_commitments_total"] == "3200.00"
    assert summary["pending_quotations_total"] == "1500.00"
    assert summary["categories_without_quotation"] == ["AV"]
    assert len(summary["overspent_categories"]) == 1
    assert summary["overspent_categories"][0]["category"] == "Catering"
    assert summary["overspent_categories"][0]["vendor_exposure"] == "4700.00"
    # Different currency kept separate
    assert summary["other_currencies"] == [
        {"currency": "EUR", "confirmed_commitments_total": "0.00", "pending_quotations_total": "900.00"}
    ]

    # Confirmation does not mutate plan actual_amount
    assert plan_dict["budget_items"][0]["actual_amount"] == "500.00"

    comparisons = group_vendors_for_comparison(vendors)
    catering_group = next(c for c in comparisons if c["category"] == "Catering")
    assert catering_group["vendor_count"] == 2  # excludes cancelled


def test_ai_context_includes_real_vendors_and_omits_fabricated_ones():
    ev = Event(
        id=uuid.uuid4(),
        owner_user_id=uuid.uuid4(),
        title="Context Event",
        event_type="conference",
        start_at=datetime(2027, 7, 1, 9, 0, tzinfo=timezone.utc),
        end_at=datetime(2027, 7, 1, 17, 0, tzinfo=timezone.utc),
        timezone="UTC",
        location="NYC",
        guest_count=50,
        budget_total=Decimal("5000.00"),
        currency="USD",
    )
    assert build_vendor_context_summary(ev) == []
    ctx = build_event_context_payload(ev)
    assert "recorded_vendors" not in ctx


# ==============================================================================
# Integration Tests (DB Constraints, Vendor CRUD, Auth/CSRF/IDOR, AI Context)
# ==============================================================================


def test_vendor_model_db_constraints(app, client, csrf_client):
    token = _register_and_login(client, csrf_client, email="v_model@example.com")
    event = _create_sample_event(client, token)
    event_uuid = uuid.UUID(event["id"])

    with pytest.raises(ValueError):
        EventVendor(
            event_id=event_uuid,
            created_by_user_id=uuid.uuid4(),
            name="Bad Status Vendor",
            category="AV",
            currency="USD",
            booking_status="invalid_status",
        )


def test_vendor_crud_security_and_ai_isolation(app, client, csrf_client, monkeypatch):
    token_a = _register_and_login(client, csrf_client, email="vendor_a@example.com")
    event_a = _create_sample_event(client, token_a, title="Vendor Summit A")
    event_id = event_a["id"]

    # Unauthenticated blocked (401)
    anon_client = app.test_client()
    anon_csrf = anon_client.get("/api/v1/auth/csrf").get_json()["data"]["csrf_token"]
    assert anon_client.get(f"/api/events/{event_id}/vendors").status_code == 401
    assert anon_client.post(
        f"/api/events/{event_id}/vendors",
        headers={"X-CSRFToken": anon_csrf},
        json={"name": "Test", "category": "AV"},
    ).status_code == 401

    # Missing CSRF blocked (400)
    assert client.post(
        f"/api/events/{event_id}/vendors",
        json={"name": "Test", "category": "AV"},
    ).status_code == 400

    # Vendor CRUD works even when AI keys are unconfigured!
    monkeypatch.setitem(app.config, "GROQ_API_KEY_1", "")
    create_resp = client.post(
        f"/api/events/{event_id}/vendors",
        headers={"X-CSRFToken": token_a},
        json={
            "name": "SoundPro AV",
            "category": "AV",
            "contact_person": "Sam",
            "email": "sam@soundpro.example",
            "quoted_price": "3500.00",
            "currency": "USD",
            "budget_category": "Venue & AV",
            "booking_status": "quotation_received",
            "notes": "Includes 4 wireless mics",
        },
    )
    assert create_resp.status_code == 201
    vendor_id = create_resp.get_json()["data"]["vendor"]["id"]

    # List, get, edit, quotation, status
    assert client.get(f"/api/events/{event_id}/vendors").get_json()["data"]["count"] == 1
    assert client.get(f"/api/events/{event_id}/vendors/{vendor_id}").status_code == 200
    assert client.patch(
        f"/api/events/{event_id}/vendors/{vendor_id}/quotation",
        headers={"X-CSRFToken": token_a},
        json={"quoted_price": "3800.00"},
    ).status_code == 200
    assert client.patch(
        f"/api/events/{event_id}/vendors/{vendor_id}/status",
        headers={"X-CSRFToken": token_a},
        json={"booking_status": "confirmed"},
    ).status_code == 200

    # Cross-user IDOR blocked with 404
    client_b = app.test_client()
    token_b = _register_and_login(
        client_b,
        lambda: client_b.get("/api/v1/auth/csrf").get_json()["data"]["csrf_token"],
        email="vendor_b@example.com",
    )
    assert client_b.get(f"/api/events/{event_id}/vendors").status_code == 404
    assert client_b.get(f"/api/events/{event_id}/vendors/{vendor_id}").status_code == 404
    assert client_b.delete(
        f"/api/events/{event_id}/vendors/{vendor_id}",
        headers={"X-CSRFToken": token_b},
    ).status_code == 404

    # Verify AI orchestration passes real recorded_vendors to agents
    monkeypatch.setitem(app.config, "GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_1", "gsk_v_1")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_2", "gsk_v_2")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_3", "gsk_v_3")
    captured_payloads: list[dict] = []

    def m_handler(kwargs):
        captured_payloads.append(json.loads(kwargs["messages"][1]["content"]))
        return _fake_groq_response(_sample_mastermind_dict())

    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_v_1": m_handler,
            "gsk_v_2": lambda _: _fake_groq_response(_clean_workhorse_dict()),
            "gsk_v_3": lambda _: _fake_groq_response(_clean_da_dict()),
        },
    )
    ai_resp = client.post(
        f"/api/events/{event_id}/ai/runs",
        headers={"X-CSRFToken": token_a},
        json={},
    )
    assert ai_resp.status_code == 201
    assert captured_payloads[0]["event"]["recorded_vendors"][0]["name"] == "SoundPro AV"

    # Delete vendor
    assert client.delete(
        f"/api/events/{event_id}/vendors/{vendor_id}",
        headers={"X-CSRFToken": token_a},
    ).status_code == 200
    assert client.get(f"/api/events/{event_id}/vendors").get_json()["data"]["count"] == 0
