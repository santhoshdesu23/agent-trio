"""Tests for Increment 2: Schedule, Budget & Checklist Workspace Editing + Revalidation."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.models.event import Event
from app.schemas.plan_workspace import (
    BudgetItemPatchInput,
    ChecklistTaskInput,
    ChecklistTaskStatusInput,
    ScheduleItemInput,
    ScheduleReorderInput,
)
from app.services.planning_checks import (
    compute_workspace_metrics,
    evaluate_plan_items_consistency,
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
# Pure-Python Unit Tests (Schemas, Decimal Budget Math, Conflicts, Overdue)
# ==============================================================================


def test_workspace_schemas_reject_invalid_durations_negative_money_and_bad_status():
    # Invalid duration (<5m) rejected
    with pytest.raises(ValidationError):
        ScheduleItemInput(
            title="Too Short",
            category="Program",
            start_offset_minutes=0,
            duration_minutes=2,
            assigned_role="Host",
        )

    # Negative estimated or actual budget rejected
    with pytest.raises(ValidationError):
        BudgetItemPatchInput(estimated_amount="-10.00")
    with pytest.raises(ValidationError):
        BudgetItemPatchInput(actual_amount="-0.01")
    with pytest.raises(ValidationError):
        BudgetItemPatchInput(actual_amount="not_a_number")

    # Decimal quantization
    ok_budget = BudgetItemPatchInput(estimated_amount="1234.567", actual_amount="500.1")
    assert ok_budget.estimated_amount == Decimal("1234.57")
    assert ok_budget.actual_amount == Decimal("500.10")

    # Invalid checklist status rejected
    with pytest.raises(ValidationError):
        ChecklistTaskStatusInput(status="completed_invalid")

    ScheduleReorderInput(ordered_indices=[1, 0])
    ChecklistTaskInput(title="Verify AV", category="AV", due_days_before_event=2)


def test_deterministic_workspace_metrics_and_revalidation():
    now = datetime(2027, 5, 14, 12, 0, tzinfo=timezone.utc)
    event = Event(
        id=uuid.uuid4(),
        owner_user_id=uuid.uuid4(),
        title="Workspace Audit Event",
        event_type="conference",
        start_at=datetime(2027, 5, 15, 9, 0, tzinfo=timezone.utc),
        end_at=datetime(2027, 5, 15, 13, 0, tzinfo=timezone.utc),  # 240m
        timezone="UTC",
        location="Main Hall",
        guest_count=100,
        budget_total=Decimal("10000.00"),
        currency="USD",
    )

    schedule_items = [
        {"title": "Setup", "category": "Setup", "start_offset_minutes": 0, "duration_minutes": 30, "assigned_role": "Ops"},
        {"title": "Overlap Keynote", "category": "Program", "start_offset_minutes": 15, "duration_minutes": 1450, "assigned_role": "Host"},
    ]
    budget_items = [
        {"category": "Venue", "estimated_amount": "6000.00", "actual_amount": "7500.00", "price_source": "user_input", "rationale": "Hall"},
        {"category": "Catering", "estimated_amount": "4000.00", "actual_amount": "3500.00", "price_source": "ai_estimate", "rationale": "Food"},
    ]
    checklist_tasks = [
        {"title": "Done task", "category": "Venue", "priority": "high", "due_days_before_event": 5, "assigned_role": "Ops", "status": "done"},
        {"title": "Overdue todo", "category": "AV", "priority": "critical", "due_days_before_event": 2, "assigned_role": "Ops", "status": "todo"},
        {"title": "Blocked task", "category": "Ops", "priority": "medium", "due_days_before_event": 0, "assigned_role": "Ops", "status": "blocked"},
    ]

    metrics = compute_workspace_metrics(
        event,
        schedule_items=schedule_items,
        budget_items=budget_items,
        checklist_tasks=checklist_tasks,
        now_utc=now,
    )
    assert metrics["schedule"]["has_conflicts"] is True
    assert metrics["schedule"]["conflict_indices"] == [0, 1]
    assert metrics["budget"]["total_estimated"] == "10000.00"
    assert metrics["budget"]["total_actual"] == "11000.00"
    assert metrics["budget"]["remaining_actual"] == "-1000.00"
    assert metrics["budget"]["is_actual_over_budget"] is True
    assert metrics["budget"]["categories"][0]["is_overspent"] is True
    assert metrics["checklist"]["total"] == 3
    assert metrics["checklist"]["completed"] == 1
    assert metrics["checklist"]["pending"] == 1
    assert metrics["checklist"]["blocked"] == 1
    assert metrics["checklist"]["overdue"] == 1
    assert metrics["checklist"]["completion_percent"] == 33

    issues = evaluate_plan_items_consistency(
        event,
        schedule_items=schedule_items,
        budget_items=budget_items,
        checklist_tasks=checklist_tasks,
        currency="USD",
    )
    codes = {i["code"] for i in issues}
    assert "SCHEDULE_OVERLAP" in codes
    assert "SCHEDULE_EXCEEDS_EVENT_WINDOW" in codes
    assert "ACTUAL_BUDGET_EXCEEDED" in codes


# ==============================================================================
# Integration Tests: Workspace APIs, Security, Optimistic Concurrency & Integrity
# ==============================================================================


def _setup_event_with_plan(app, client, csrf_client, monkeypatch, email: str = "ws@example.com"):
    monkeypatch.setitem(app.config, "GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_1", "gsk_ws_1")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_2", "gsk_ws_2")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_3", "gsk_ws_3")
    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_ws_1": lambda _: _fake_groq_response(_sample_mastermind_dict()),
            "gsk_ws_2": lambda _: _fake_groq_response(_clean_workhorse_dict()),
            "gsk_ws_3": lambda _: _fake_groq_response(_clean_da_dict()),
        },
    )
    token = _register_and_login(client, csrf_client, email=email)
    event = _create_sample_event(client, token)
    run_resp = client.post(
        f"/api/events/{event['id']}/ai/runs",
        headers={"X-CSRFToken": token},
        json={},
    )
    assert run_resp.status_code == 201
    plan = run_resp.get_json()["data"]["plan"]
    return token, event, plan


def test_workspace_schedule_budget_checklist_and_integrity(app, client, csrf_client, monkeypatch):
    token, event, plan = _setup_event_with_plan(app, client, csrf_client, monkeypatch)
    event_id = event["id"]
    plan_id = plan["id"]
    orig_workhorse = plan["workhorse_output"]

    # 1. Schedule: add, edit, reorder, delete + overlap detection
    add_resp = client.post(
        f"/api/events/{event_id}/plans/{plan_id}/schedule",
        headers={"X-CSRFToken": token},
        json={
            "title": "Overlapping Break",
            "category": "Hospitality",
            "start_offset_minutes": 10,
            "duration_minutes": 30,
            "assigned_role": "Ops",
            "notes": "Overlap test",
            "expected_updated_at": plan["updated_at"],
        },
    )
    assert add_resp.status_code == 200
    updated = add_resp.get_json()["data"]["plan"]
    assert updated["ai_verified"] is False
    assert updated["workspace_metrics"]["schedule"]["has_conflicts"] is True
    assert any(i["code"] == "SCHEDULE_OVERLAP" for i in updated["review_issues"])

    # Stale expected_updated_at triggers 409 conflict
    stale_resp = client.patch(
        f"/api/events/{event_id}/plans/{plan_id}/schedule/0",
        headers={"X-CSRFToken": token},
        json={
            "title": "Stale Edit",
            "category": "Setup",
            "start_offset_minutes": 0,
            "duration_minutes": 30,
            "assigned_role": "Ops",
            "expected_updated_at": plan["updated_at"],
        },
    )
    assert stale_resp.status_code == 409
    assert stale_resp.get_json()["error"]["code"] == "PLAN_CONFLICT"

    # Reorder schedule items
    count = len(updated["schedule_items"])
    reorder_resp = client.post(
        f"/api/events/{event_id}/plans/{plan_id}/schedule/reorder",
        headers={"X-CSRFToken": token},
        json={"ordered_indices": list(reversed(range(count)))},
    )
    assert reorder_resp.status_code == 200

    # Delete the overlapping item (which is now at index 0 after reverse)
    del_resp = client.delete(
        f"/api/events/{event_id}/plans/{plan_id}/schedule/0",
        headers={"X-CSRFToken": token},
    )
    assert del_resp.status_code == 200
    assert del_resp.get_json()["data"]["plan"]["workspace_metrics"]["schedule"]["has_conflicts"] is False

    # 2. Budget: Decimal actual spend & overspend detection
    budget_resp = client.patch(
        f"/api/events/{event_id}/plans/{plan_id}/budget/0",
        headers={"X-CSRFToken": token},
        json={"actual_amount": "16000.00", "price_source": "user_input"},
    )
    assert budget_resp.status_code == 200
    b_plan = budget_resp.get_json()["data"]["plan"]
    assert b_plan["workspace_metrics"]["budget"]["is_actual_over_budget"] is True
    assert any(i["code"] == "ACTUAL_BUDGET_EXCEEDED" for i in b_plan["review_issues"])

    # Negative amount rejected cleanly
    bad_budget = client.patch(
        f"/api/events/{event_id}/plans/{plan_id}/budget/0",
        headers={"X-CSRFToken": token},
        json={"actual_amount": "-50.00"},
    )
    assert bad_budget.status_code == 422

    # 3. Checklist: status update & completion %
    chk_resp = client.patch(
        f"/api/events/{event_id}/plans/{plan_id}/checklist/0/status",
        headers={"X-CSRFToken": token},
        json={"status": "done"},
    )
    assert chk_resp.status_code == 200
    c_plan = chk_resp.get_json()["data"]["plan"]
    assert c_plan["workspace_metrics"]["checklist"]["completed"] == 1
    assert c_plan["workspace_metrics"]["checklist"]["completion_percent"] == 50

    # Original AI workhorse_output was never mutated
    assert c_plan["workhorse_output"] == orig_workhorse
    assert c_plan["ai_verified"] is False


def test_workspace_security_auth_csrf_and_ownership(app, client, csrf_client, monkeypatch):
    token_a, event_a, plan_a = _setup_event_with_plan(app, client, csrf_client, monkeypatch, email="ws_a@example.com")

    # Unauthenticated
    anon_client = app.test_client()
    anon_csrf = anon_client.get("/api/v1/auth/csrf").get_json()["data"]["csrf_token"]
    assert anon_client.post(
        f"/api/events/{event_a['id']}/plans/{plan_a['id']}/schedule",
        headers={"X-CSRFToken": anon_csrf},
        json={},
    ).status_code == 401

    # Missing CSRF
    assert client.patch(
        f"/api/events/{event_a['id']}/plans/{plan_a['id']}/checklist/0/status",
        json={"status": "done"},
    ).status_code == 400

    # Cross-user IDOR blocked with 404
    client_b = app.test_client()
    token_b = _register_and_login(
        client_b,
        lambda: client_b.get("/api/v1/auth/csrf").get_json()["data"]["csrf_token"],
        email="ws_b@example.com",
    )
    assert client_b.patch(
        f"/api/events/{event_a['id']}/plans/{plan_a['id']}/checklist/0/status",
        headers={"X-CSRFToken": token_b},
        json={"status": "done"},
    ).status_code == 404
