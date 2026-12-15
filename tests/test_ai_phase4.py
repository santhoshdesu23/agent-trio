"""Automated Phase 4 tests for the bounded three-agent correction loop."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import groq
import httpx
import pytest

from app.ai.prompts import build_workhorse_payload
from app.models.ai import AgentLog, EventPlan
from app.models.event import Event
from app.schemas.ai import DevilsAdvocateOutput, MastermindOutput, WorkhorseOutput
from app.services.planning_checks import (
    classify_actionable_issues,
    diff_review_issues,
    evaluate_plan_consistency,
    is_plan_approvable,
    merge_review_issues,
)
from tests.test_ai_phase3 import (
    _create_sample_event,
    _fake_groq_response,
    _install_mock_groq_sdk,
    _register_and_login,
    _sample_devils_advocate_dict,
    _sample_mastermind_dict,
    _sample_workhorse_dict,
)


def _clean_workhorse_dict() -> dict:
    """Return a Workhorse payload matching _create_sample_event ($15,000, setup + program + teardown)."""
    data = _sample_workhorse_dict()
    data["schedule_items"].append(
        {
            "title": "Venue Teardown and Strike",
            "category": "Teardown",
            "start_offset_minutes": 240,
            "duration_minutes": 30,
            "assigned_role": "Production Lead",
            "notes": "Pack AV gear and clear hall.",
        }
    )
    data["budget_allocations"][0]["estimated_amount"] = 8250.00
    return data


def _flawed_workhorse_dict() -> dict:
    """Return a Workhorse payload with budget mismatch ($13,250 vs $15,000) and missing teardown."""
    return _sample_workhorse_dict()


def _clean_da_dict(*, with_cosmetic_suggestion: bool = False) -> dict:
    issues = []
    if with_cosmetic_suggestion:
        issues.append(
            {
                "code": "COSMETIC_FONT_HINT",
                "category": "other",
                "severity": "low",
                "title": "Optional signage typography polish",
                "explanation": "Consider adding consistent branding colors to foyer directional signs.",
                "recommended_correction": "Optionally align foyer signage colors with slide deck theme.",
                "requires_correction": False,
            }
        )
    return {
        "review_status": "ready_for_backend_validation",
        "backend_validation_required": True,
        "overall_assessment": (
            "Schedule buffers, budget totals, and pre-event preparation tasks align with event constraints."
        ),
        "identified_issues": issues,
        "recommended_corrections": [],
        "non_blocking_suggestions": [
            "Consider placing water stations near both exit doors."
        ],
        "unresolved_assumptions": [
            "Venue capacity certificate and signed catering quotes remain pending."
        ],
    }


def _blocking_da_dict(code: str = "AV_BACKUP_MISSING", severity: str = "high") -> dict:
    return {
        "review_status": "needs_revision",
        "backend_validation_required": True,
        "overall_assessment": (
            "Critical or high-severity operational gaps require Workhorse revision before saving."
        ),
        "identified_issues": [
            {
                "code": code,
                "category": "resources",
                "severity": severity,
                "title": "Missing backup AV power and projector unit",
                "explanation": "Single-point AV failure risk exists for a 150-guest keynote without backup.",
                "recommended_correction": "Add backup projector and spare power strips to resource_requirements.",
                "requires_correction": True,
            }
        ],
        "recommended_corrections": [
            "Include redundant AV hardware in resource_requirements."
        ],
        "non_blocking_suggestions": [],
        "unresolved_assumptions": [],
    }


def _configure_ai(app, monkeypatch, k1: str, k2: str, k3: str) -> None:
    monkeypatch.setitem(app.config, "GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_1", k1)
    monkeypatch.setitem(app.config, "GROQ_API_KEY_2", k2)
    monkeypatch.setitem(app.config, "GROQ_API_KEY_3", k3)
    monkeypatch.setitem(app.config, "GROQ_MAX_RETRIES", 0)
    monkeypatch.setitem(app.config, "AI_MAX_CORRECTION_ATTEMPTS", 3)


# ==============================================================================
# Pure Unit Tests (Schemas, Classification, Prompt Contracts)
# ==============================================================================


def test_classify_actionable_issues_separates_blockers_from_cosmetic_and_external_gates():
    da = DevilsAdvocateOutput(
        **{
            "review_status": "needs_revision",
            "backend_validation_required": True,
            "overall_assessment": "Mixed findings with one high blocker, one low cosmetic tip, and external gates.",
            "identified_issues": [
                {
                    "code": "DA_HIGH_GAP",
                    "category": "schedule",
                    "severity": "high",
                    "title": "Missing speaker check-in buffer",
                    "explanation": "Speakers arrive at the exact keynote start offset without AV mic check.",
                    "recommended_correction": "Add a 15-minute speaker mic check block before keynote.",
                    "requires_correction": True,
                },
                {
                    "code": "DA_LOW_COSMETIC",
                    "category": "other",
                    "severity": "low",
                    "title": "Optional welcome banner wording",
                    "explanation": "Banner phrasing could be warmer for arriving attendees.",
                    "recommended_correction": "Optionally update welcome banner copy.",
                    "requires_correction": False,
                },
            ],
            "recommended_corrections": ["Add speaker mic check block."],
            "non_blocking_suggestions": ["Use warm lighting in registration foyer."],
            "unresolved_assumptions": [],
        }
    )
    backend_issues = [
        {
            "code": "UNVERIFIED_MARKET_PRICES",
            "category": "budget",
            "severity": "medium",
            "title": "Unverified prices",
            "explanation": "AI estimates only.",
            "recommended_correction": "Get quotes.",
            "source": "backend_audit",
        },
        {
            "code": "UNVERIFIED_VENUE_CAPACITY",
            "category": "capacity",
            "severity": "high",
            "title": "Unverified venue capacity",
            "explanation": "No capacity certificate.",
            "recommended_correction": "Confirm venue capacity.",
            "source": "backend_audit",
        },
        {
            "code": "BUDGET_ALLOCATION_MISMATCH",
            "category": "budget",
            "severity": "high",
            "title": "Budget mismatch",
            "explanation": "Does not sum to budget_total.",
            "recommended_correction": "Adjust allocations to sum exactly.",
            "source": "backend_audit",
        },
    ]

    merged = merge_review_issues(da, backend_issues)
    actionable, non_actionable = classify_actionable_issues(merged, da)

    assert {i["code"] for i in actionable} == {"DA_HIGH_GAP", "BUDGET_ALLOCATION_MISMATCH"}
    assert {i["code"] for i in non_actionable} == {
        "DA_LOW_COSMETIC",
        "UNVERIFIED_MARKET_PRICES",
        "UNVERIFIED_VENUE_CAPACITY",
    }

    resolved, remaining = diff_review_issues(
        actionable,
        [i for i in merged if i["code"] != "BUDGET_ALLOCATION_MISMATCH"],
    )
    assert [i["code"] for i in resolved] == ["BUDGET_ALLOCATION_MISMATCH"]
    assert any(i["code"] == "DA_HIGH_GAP" for i in remaining)


def test_workhorse_correction_payload_preserves_contract_and_context():
    event = Event(
        id=uuid.uuid4(),
        owner_user_id=uuid.uuid4(),
        title="Correction Contract Summit",
        event_type="conference",
        start_at=datetime(2027, 6, 10, 9, 0, tzinfo=timezone.utc),
        end_at=datetime(2027, 6, 10, 17, 0, tzinfo=timezone.utc),
        timezone="UTC",
        location="Main Hall",
        guest_count=150,
        budget_total=Decimal("15000.00"),
        currency="USD",
    )
    mastermind = MastermindOutput(**_sample_mastermind_dict())
    prev_workhorse = _flawed_workhorse_dict()
    payload = build_workhorse_payload(
        event,
        mastermind,
        correction_context={
            "attempt_number": 1,
            "max_attempts": 3,
            "previous_workhorse_output": prev_workhorse,
            "devils_advocate_findings": _blocking_da_dict()["identified_issues"],
            "backend_validation_findings": [{"code": "BUDGET_ALLOCATION_MISMATCH"}],
            "required_corrections": ["Adjust allocations to sum to USD 15000.00."],
        },
    )

    assert payload["event"]["title"] == "Correction Contract Summit"
    assert payload["mastermind_strategy"]["planning_strategy"] == mastermind.planning_strategy
    assert payload["previous_workhorse_output"] == prev_workhorse
    assert payload["devils_advocate_findings"]
    assert payload["backend_validation_findings"]
    assert payload["required_corrections"] == ["Adjust allocations to sum to USD 15000.00."]
    assert "Preserve" in payload["preservation_instruction"]
    assert payload["correction_attempt"] == 1
    assert payload["max_correction_attempts"] == 3


# ==============================================================================
# Integration Tests: Bounded 3-Attempt Correction Loop
# ==============================================================================


def test_clean_first_review_stops_without_correction_calls(app, client, csrf_client, monkeypatch):
    _configure_ai(app, monkeypatch, "gsk_clean_1", "gsk_clean_2", "gsk_clean_3")
    calls = _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_clean_1": lambda _: _fake_groq_response(_sample_mastermind_dict(), prompt_tokens=100, completion_tokens=50),
            "gsk_clean_2": lambda _: _fake_groq_response(_clean_workhorse_dict(), prompt_tokens=200, completion_tokens=100),
            "gsk_clean_3": lambda _: _fake_groq_response(_clean_da_dict(with_cosmetic_suggestion=True), prompt_tokens=90, completion_tokens=40),
        },
    )

    csrf_token = _register_and_login(client, csrf_client, email="clean_loop@example.com")
    event = _create_sample_event(client, csrf_token)

    resp = client.post(
        f"/api/events/{event['id']}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert resp.status_code == 201
    data = resp.get_json()["data"]
    run = data["run"]
    plan = data["plan"]

    # Mastermind -> Workhorse -> Devil's Advocate (no correction calls on cosmetic-only / external gates)
    assert len(calls) == 3
    assert [log["agent_role"] for log in run["logs"]] == ["mastermind", "workhorse", "devils_advocate"]
    assert [log["correction_attempt"] for log in run["logs"]] == [0, 0, 0]
    assert run["correction_attempts_used"] == 0
    assert run["correction_summary"]["workflow_outcome"] == "clean_first_pass"
    assert plan["ai_verified"] is False
    assert plan["status"] == "needs_review"


def test_failed_first_review_sends_feedback_and_re_reviews_corrected_plan(app, client, csrf_client, monkeypatch):
    _configure_ai(app, monkeypatch, "gsk_c1_1", "gsk_c1_2", "gsk_c1_3")
    wh_calls: list[dict] = []
    da_calls: list[dict] = []

    def workhorse_handler(kwargs):
        wh_calls.append(json.loads(kwargs["messages"][1]["content"]))
        if len(wh_calls) == 1:
            return _fake_groq_response(_flawed_workhorse_dict(), prompt_tokens=150, completion_tokens=80)
        return _fake_groq_response(_clean_workhorse_dict(), prompt_tokens=170, completion_tokens=90)

    def da_handler(kwargs):
        da_calls.append(json.loads(kwargs["messages"][1]["content"]))
        if len(da_calls) == 1:
            return _fake_groq_response(_blocking_da_dict(), prompt_tokens=110, completion_tokens=60)
        return _fake_groq_response(_clean_da_dict(), prompt_tokens=100, completion_tokens=50)

    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_c1_1": lambda _: _fake_groq_response(_sample_mastermind_dict(), prompt_tokens=100, completion_tokens=50),
            "gsk_c1_2": workhorse_handler,
            "gsk_c1_3": da_handler,
        },
    )

    csrf_token = _register_and_login(client, csrf_client, email="fix_once@example.com")
    event = _create_sample_event(client, csrf_token)

    resp = client.post(
        f"/api/events/{event['id']}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert resp.status_code == 201
    data = resp.get_json()["data"]
    run = data["run"]
    plan = data["plan"]

    # Mastermind once, Workhorse twice (initial + attempt 1), Devil's Advocate twice
    assert len(wh_calls) == 2
    assert len(da_calls) == 2
    assert [log["agent_role"] for log in run["logs"]] == [
        "mastermind",
        "workhorse",
        "devils_advocate",
        "workhorse",
        "devils_advocate",
    ]
    assert [log["correction_attempt"] for log in run["logs"]] == [0, 0, 0, 1, 1]
    assert run["correction_attempts_used"] == 1
    assert run["correction_summary"]["workflow_outcome"] == "corrected"
    assert run["correction_summary"]["stage_statuses"]["workhorse"] == "corrected"
    assert run["correction_summary"]["stage_statuses"]["devils_advocate"] == "passed"

    # Verify structured correction input sent to Workhorse on attempt 1
    second_wh_input = wh_calls[1]
    assert second_wh_input["correction_attempt"] == 1
    assert second_wh_input["previous_workhorse_output"]["budget_allocations"][0]["estimated_amount"] == 6500.0
    assert any(i["code"] == "BUDGET_ALLOCATION_MISMATCH" for i in second_wh_input["backend_validation_findings"])
    assert any(i["code"] == "AV_BACKUP_MISSING" for i in second_wh_input["devils_advocate_findings"])
    assert second_wh_input["required_corrections"]
    assert "Preserve" in second_wh_input["preservation_instruction"]

    # Verify resolved issues tracked and plan saved with latest corrected output
    resolved_codes = {i["code"] for i in run["correction_summary"]["resolved_issues"]}
    assert "BUDGET_ALLOCATION_MISMATCH" in resolved_codes
    assert "AV_BACKUP_MISSING" in resolved_codes
    assert plan["total_estimated_cost"] == "15000.00"
    assert plan["ai_verified"] is False


def test_second_correction_works_and_deterministic_validation_catches_ai_false_pass(
    app, client, csrf_client, monkeypatch
):
    """Even if Devil's Advocate claims ready_for_backend_validation, backend validation triggers correction."""
    _configure_ai(app, monkeypatch, "gsk_c2_1", "gsk_c2_2", "gsk_c2_3")
    wh_count = {"n": 0}
    da_count = {"n": 0}

    def workhorse_handler(_):
        wh_count["n"] += 1
        if wh_count["n"] < 3:
            # Attempts 0 and 1 still have flawed budget/teardown
            return _fake_groq_response(_flawed_workhorse_dict())
        # Attempt 2 fixes everything
        return _fake_groq_response(_clean_workhorse_dict())

    def da_handler(_):
        da_count["n"] += 1
        # Devil's Advocate falsely says "ready_for_backend_validation" on every call!
        return _fake_groq_response(_clean_da_dict())

    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_c2_1": lambda _: _fake_groq_response(_sample_mastermind_dict()),
            "gsk_c2_2": workhorse_handler,
            "gsk_c2_3": da_handler,
        },
    )

    csrf_token = _register_and_login(client, csrf_client, email="two_loops@example.com")
    event = _create_sample_event(client, csrf_token)

    resp = client.post(
        f"/api/events/{event['id']}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert resp.status_code == 201
    run = resp.get_json()["data"]["run"]

    assert wh_count["n"] == 3
    assert da_count["n"] == 3
    assert run["correction_attempts_used"] == 2
    assert [log["correction_attempt"] for log in run["logs"]] == [0, 0, 0, 1, 1, 2, 2]
    assert run["correction_summary"]["workflow_outcome"] == "corrected"


def test_loop_never_exceeds_three_attempts_and_saves_needs_review(app, client, csrf_client, monkeypatch):
    _configure_ai(app, monkeypatch, "gsk_max_1", "gsk_max_2", "gsk_max_3")
    calls = _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_max_1": lambda _: _fake_groq_response(_sample_mastermind_dict()),
            "gsk_max_2": lambda _: _fake_groq_response(_flawed_workhorse_dict()),
            "gsk_max_3": lambda _: _fake_groq_response(_blocking_da_dict()),
        },
    )

    csrf_token = _register_and_login(client, csrf_client, email="max_cap@example.com")
    event = _create_sample_event(client, csrf_token)

    resp = client.post(
        f"/api/events/{event['id']}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert resp.status_code == 201
    data = resp.get_json()["data"]
    run = data["run"]
    plan = data["plan"]

    # 1 Mastermind + 4 Workhorse (0,1,2,3) + 4 Devil's Advocate (0,1,2,3) = 9 calls total
    assert len(calls) == 9
    assert run["correction_attempts_used"] == 3
    assert run["max_correction_attempts"] == 3
    assert [log["correction_attempt"] for log in run["logs"]] == [0, 0, 0, 1, 1, 2, 2, 3, 3]
    assert run["correction_summary"]["workflow_outcome"] == "needs_review_after_limit"
    assert run["correction_summary"]["stage_statuses"]["devils_advocate"] == "issues_detected"

    # Saved honestly as needs_review, never approved/verified, with unresolved issues preserved
    assert plan["status"] == "needs_review"
    assert plan["ai_verified"] is False
    assert plan["approvable"] is False
    codes = {i["code"] for i in plan["review_issues"]}
    assert "BUDGET_ALLOCATION_MISMATCH" in codes
    assert "AV_BACKUP_MISSING" in codes

    # Verify approval gate blocks even if ai_verified were forced
    ok, _ = is_plan_approvable(ai_verified=True, review_issues=plan["review_issues"])
    assert ok is False

    # Verify UI shows 3/3 correction attempt and feedback without false success
    detail_html = client.get(f"/events/{event['id']}").get_data(as_text=True)
    assert "Correction Attempt 3/3" in detail_html
    assert "Issues Detected" in detail_html
    assert "Needs Review" in detail_html


def test_invalid_correction_output_fails_safely_and_preserves_previous_plan_version(
    app, client, csrf_client, monkeypatch
):
    _configure_ai(app, monkeypatch, "gsk_inv_1", "gsk_inv_2", "gsk_inv_3")

    # First run succeeds and creates v1
    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_inv_1": lambda _: _fake_groq_response(_sample_mastermind_dict()),
            "gsk_inv_2": lambda _: _fake_groq_response(_clean_workhorse_dict()),
            "gsk_inv_3": lambda _: _fake_groq_response(_clean_da_dict()),
        },
    )
    csrf_token = _register_and_login(client, csrf_client, email="preserve_v1@example.com")
    event = _create_sample_event(client, csrf_token)
    v1_resp = client.post(
        f"/api/events/{event['id']}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert v1_resp.status_code == 201
    v1_id = v1_resp.get_json()["data"]["plan"]["id"]

    # Second run triggers correction attempt 1, where Workhorse returns invalid JSON
    wh_attempt = {"n": 0}

    def flawed_then_invalid_workhorse(_):
        wh_attempt["n"] += 1
        if wh_attempt["n"] == 1:
            return _fake_groq_response(_flawed_workhorse_dict())
        return _fake_groq_response("{broken json during correction")

    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_inv_1": lambda _: _fake_groq_response(_sample_mastermind_dict()),
            "gsk_inv_2": flawed_then_invalid_workhorse,
            "gsk_inv_3": lambda _: _fake_groq_response(_blocking_da_dict()),
        },
    )
    fail_resp = client.post(
        f"/api/events/{event['id']}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert fail_resp.status_code == 502
    err = fail_resp.get_json()["error"]
    assert err["code"] == "AI_INVALID_OUTPUT"
    failed_run = err["details"]["run"]
    assert failed_run["status"] == "failed"
    assert failed_run["logs"][-1]["agent_role"] == "workhorse"
    assert failed_run["logs"][-1]["correction_attempt"] == 1
    assert failed_run["logs"][-1]["status"] == "validation_error"

    # Previous v1 plan remains intact and current!
    latest_resp = client.get(f"/api/events/{event['id']}/plans/latest")
    assert latest_resp.status_code == 200
    assert latest_resp.get_json()["data"]["plan"]["id"] == v1_id
    assert latest_resp.get_json()["data"]["plan"]["is_current"] is True


def test_transient_provider_retry_does_not_count_as_correction_attempt(app, client, csrf_client, monkeypatch):
    _configure_ai(app, monkeypatch, "gsk_ret_1", "gsk_ret_2", "gsk_ret_3")
    monkeypatch.setitem(app.config, "GROQ_MAX_RETRIES", 1)

    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    resp429 = httpx.Response(429, request=req, headers={"retry-after": "0"})
    wh_calls = {"n": 0}

    def flaky_then_clean_workhorse(_):
        wh_calls["n"] += 1
        if wh_calls["n"] == 1:
            raise groq.RateLimitError("Transient TPM", response=resp429, body=None)
        return _fake_groq_response(_clean_workhorse_dict())

    monkeypatch.setattr("app.ai.client.time.sleep", lambda *_: None)
    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_ret_1": lambda _: _fake_groq_response(_sample_mastermind_dict()),
            "gsk_ret_2": flaky_then_clean_workhorse,
            "gsk_ret_3": lambda _: _fake_groq_response(_clean_da_dict()),
        },
    )

    csrf_token = _register_and_login(client, csrf_client, email="retry_not_loop@example.com")
    event = _create_sample_event(client, csrf_token)
    resp = client.post(
        f"/api/events/{event['id']}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert resp.status_code == 201
    run = resp.get_json()["data"]["run"]
    assert wh_calls["n"] == 2
    assert run["correction_attempts_used"] == 0
    assert len(run["logs"]) == 3


def test_devils_advocate_timeout_during_correction_fails_safely(app, client, csrf_client, monkeypatch):
    _configure_ai(app, monkeypatch, "gsk_to_1", "gsk_to_2", "gsk_to_3")
    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    da_calls = {"n": 0}

    def smart_handler(kwargs):
        schema_name = kwargs["response_format"]["json_schema"]["name"]
        if schema_name == "mastermind_output":
            return _fake_groq_response(_sample_mastermind_dict())
        if schema_name == "workhorse_output":
            return _fake_groq_response(_flawed_workhorse_dict())
        da_calls["n"] += 1
        if da_calls["n"] == 1:
            return _fake_groq_response(_blocking_da_dict())
        raise groq.APITimeoutError(request=req)

    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_to_1": smart_handler,
            "gsk_to_2": smart_handler,
            "gsk_to_3": smart_handler,
        },
    )

    csrf_token = _register_and_login(client, csrf_client, email="da_timeout@example.com")
    event = _create_sample_event(client, csrf_token)
    resp = client.post(
        f"/api/events/{event['id']}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert resp.status_code == 504
    err = resp.get_json()["error"]
    assert err["code"] == "AI_TIMEOUT"
    run = err["details"]["run"]
    assert run["status"] == "failed"
    assert run["logs"][-1]["agent_role"] == "devils_advocate"
    assert run["logs"][-1]["correction_attempt"] == 1
    assert run["logs"][-1]["status"] == "timeout"
