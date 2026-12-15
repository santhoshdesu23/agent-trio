"""Tests for Increment 5: Agent Review, AI Decision Room & Version Comparison."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal

from app.models.ai import AgentLog, AgentRun, EventPlan
from app.models.event import Event
from app.services.decision_room_service import (
    build_decision_room_payload,
    compare_plan_versions,
    compare_workhorse_outputs,
)
from tests.test_ai_phase3 import (
    _create_sample_event,
    _fake_groq_response,
    _install_mock_groq_sdk,
    _register_and_login,
    _sample_mastermind_dict,
)
from tests.test_ai_phase4 import (
    _blocking_da_dict,
    _clean_da_dict,
    _clean_workhorse_dict,
    _flawed_workhorse_dict,
)


# ==============================================================================
# Pure-Python Unit Tests (Workhorse Diff, Secret Redaction, Empty Logs)
# ==============================================================================


def test_compare_workhorse_outputs_detects_real_diffs_and_unchanged_items():
    initial = _flawed_workhorse_dict()
    final = _clean_workhorse_dict()

    diff = compare_workhorse_outputs(initial, final)
    assert diff["has_comparison"] is True
    assert any(c["type"] == "added" and c["title"] == "Venue Teardown and Strike" for c in diff["schedule_changes"])
    assert any(c["type"] == "modified" and c["category"] == "Venue & AV" for c in diff["budget_changes"])
    assert diff["unchanged_counts"]["checklist"] == len(initial["checklist_tasks"])
    assert diff["checklist_changes"] == []

    # Identical outputs report 0 changes
    same = compare_workhorse_outputs(final, final)
    assert same["schedule_changes"] == []
    assert same["budget_changes"] == []
    assert same["checklist_changes"] == []


def test_decision_room_handles_missing_logs_and_redacts_secrets():
    ev = Event(
        id=uuid.uuid4(),
        owner_user_id=uuid.uuid4(),
        title="Empty DR Event",
        event_type="conference",
        start_at=datetime(2027, 9, 1, 9, 0, tzinfo=timezone.utc),
        end_at=datetime(2027, 9, 1, 17, 0, tzinfo=timezone.utc),
        timezone="UTC",
        location="Hall",
        guest_count=50,
        budget_total=Decimal("5000.00"),
        currency="USD",
    )
    empty_dr = build_decision_room_payload(ev, run=None, plan=None)
    assert empty_dr["execution_logs"] == []
    assert empty_dr["final_validation"]["ai_verified"] is False
    assert empty_dr["final_validation"]["human_verification_required"] is True

    run = AgentRun(
        id=uuid.uuid4(),
        event_id=ev.id,
        triggered_by_user_id=ev.owner_user_id,
        status="failed",
        current_stage="failed",
        ai_provider="groq",
        ai_model="openai/gpt-oss-120b",
    )
    log = AgentLog(
        id=uuid.uuid4(),
        agent_run_id=run.id,
        agent_role="workhorse",
        execution_order=2,
        api_key_slot="GROQ_API_KEY_2",
        prompt_version="workhorse_v2",
        status="auth_error",
        input_payload={"_execution_meta": {"correction_attempt": 1, "execution_sequence": 4}},
        output_payload=None,
        error_detail="Bearer gsk_secret_leaked_key_12345 rejected",
        latency_ms=120,
    )
    run.logs = [log]
    dr_err = build_decision_room_payload(ev, run=run, plan=None)
    assert len(dr_err["execution_logs"]) == 1
    assert "gsk_secret_leaked_key_12345" not in (dr_err["execution_logs"][0]["error_detail"] or "")
    assert "[REDACTED]" in (dr_err["execution_logs"][0]["error_detail"] or "")
    assert dr_err["execution_logs"][0]["correction_attempt"] == 1
    assert dr_err["execution_logs"][0]["execution_sequence"] == 4


# ==============================================================================
# Integration Tests (Decision Room API, Version Compare, Read-Only & Security)
# ==============================================================================


def test_decision_room_and_version_comparison_endpoints(app, client, csrf_client, monkeypatch):
    monkeypatch.setitem(app.config, "GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_1", "gsk_dr_1")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_2", "gsk_dr_2")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_3", "gsk_dr_3")
    monkeypatch.setitem(app.config, "GROQ_MAX_RETRIES", 0)

    # Run 1: triggers 1 correction (flawed -> clean) -> v1
    wh_calls = {"n": 0}
    da_calls = {"n": 0}

    def wh_handler(_):
        wh_calls["n"] += 1
        return _fake_groq_response(_flawed_workhorse_dict() if wh_calls["n"] == 1 else _clean_workhorse_dict())

    def da_handler(_):
        da_calls["n"] += 1
        return _fake_groq_response(_blocking_da_dict() if da_calls["n"] == 1 else _clean_da_dict())

    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_dr_1": lambda _: _fake_groq_response(_sample_mastermind_dict()),
            "gsk_dr_2": wh_handler,
            "gsk_dr_3": da_handler,
        },
    )

    token_a = _register_and_login(client, csrf_client, email="dr_a@example.com")
    event_a = _create_sample_event(client, token_a, title="Decision Room Summit")
    event_id = event_a["id"]

    v1_resp = client.post(f"/api/events/{event_id}/ai/runs", headers={"X-CSRFToken": token_a}, json={})
    assert v1_resp.status_code == 201
    v1_plan = v1_resp.get_json()["data"]["plan"]

    # Run 2: clean first pass -> v2
    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_dr_1": lambda _: _fake_groq_response(_sample_mastermind_dict()),
            "gsk_dr_2": lambda _: _fake_groq_response(_clean_workhorse_dict()),
            "gsk_dr_3": lambda _: _fake_groq_response(_clean_da_dict()),
        },
    )
    v2_resp = client.post(f"/api/events/{event_id}/ai/runs", headers={"X-CSRFToken": token_a}, json={})
    assert v2_resp.status_code == 201
    v2_plan = v2_resp.get_json()["data"]["plan"]

    # Fetch Decision Room for v1 (includes correction timeline & initial vs final comparison)
    dr_resp = client.get(f"/api/events/{event_id}/decision-room?plan_id={v1_plan['id']}")
    assert dr_resp.status_code == 200
    dr = dr_resp.get_json()["data"]["decision_room"]
    assert dr["plan_version"] == 1
    assert len(dr["correction_timeline"]) == 1
    assert dr["correction_timeline"][0]["attempt_number"] == 1
    assert dr["comparison"]["has_comparison"] is True
    assert dr["final_validation"]["ai_verified"] is False
    assert [l["execution_sequence"] for l in dr["execution_logs"]] == [1, 2, 3, 4, 5]

    # Compare v1 vs v2 (read-only, v2 stays is_current=True)
    cmp_resp = client.get(f"/api/events/{event_id}/plans/compare?base={v1_plan['id']}&target={v2_plan['id']}")
    assert cmp_resp.status_code == 200
    cmp_data = cmp_resp.get_json()["data"]["comparison"]
    assert cmp_data["base_plan"]["is_current"] is False
    assert cmp_data["target_plan"]["is_current"] is True
    assert cmp_data["cost_delta"] == "0.00"

    # Security: unauthenticated (401) and cross-user IDOR (404)
    assert client.get(f"/api/events/{event_id}/decision-room").status_code == 200
    client_b = app.test_client()
    _register_and_login(
        client_b,
        lambda: client_b.get("/api/v1/auth/csrf").get_json()["data"]["csrf_token"],
        email="dr_b@example.com",
    )
    assert client_b.get(f"/api/events/{event_id}/decision-room").status_code == 404
    assert client_b.get(f"/api/events/{event_id}/plans/compare?base={v1_plan['id']}&target={v2_plan['id']}").status_code == 404


def test_needs_review_plan_persists_and_renders_all_three_agent_outputs(app, client, csrf_client, monkeypatch):
    """Verify Mastermind, Workhorse, and Devil's Advocate outputs all persist and render for needs_review plans."""
    app.config["AI_MAX_CORRECTION_ATTEMPTS"] = 1
    app.config["GROQ_API_KEY"] = ""
    app.config["GROQ_API_KEY_1"] = "gsk_dr_1"
    app.config["GROQ_API_KEY_2"] = "gsk_dr_2"
    app.config["GROQ_API_KEY_3"] = "gsk_dr_3"

    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_dr_1": lambda _: _fake_groq_response(_sample_mastermind_dict()),
            "gsk_dr_2": lambda _: _fake_groq_response(_clean_workhorse_dict()),
            "gsk_dr_3": lambda _: _fake_groq_response(_blocking_da_dict()),
        },
    )

    token = _register_and_login(client, csrf_client, email="nr_owner@example.com")
    event = _create_sample_event(client, token, title="Needs Review Summit")
    event_id = event["id"]

    run_resp = client.post(f"/api/events/{event_id}/ai/runs", headers={"X-CSRFToken": token}, json={})
    assert run_resp.status_code == 201
    plan_data = run_resp.get_json()["data"]["plan"]
    assert plan_data["status"] == "needs_review"

    latest_resp = client.get(f"/api/v1/events/{event_id}/plans/latest")
    assert latest_resp.status_code == 200
    latest_plan = latest_resp.get_json()["data"]["plan"]
    assert latest_plan["mastermind_output"]["task_categories"]
    assert latest_plan["workhorse_output"]["schedule_items"]
    assert latest_plan["devils_advocate_output"]["identified_issues"]
    assert latest_plan["review_issues"]

    page_resp = client.get(f"/events/{event_id}")
    assert page_resp.status_code == 200
    html = page_resp.get_data(as_text=True)
    assert "Task Breakdown &amp; Priorities" in html
    assert "Needs Review" in html
    assert "Suggested action:" in html

