"""Automated Phase 3 tests for Groq integration, three-agent workflow, persistence, and APIs."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import groq
import httpx
import pytest
from pydantic import ValidationError

from app import create_app
from app.ai import (
    AIAuthenticationError,
    AIConfigurationError,
    AIQuotaExceededError,
    AIRateLimitError,
    AITimeoutError,
    AITokenLimitError,
    AIValidationError,
    DevilsAdvocateAgent,
    GroqClient,
    MastermindAgent,
    WorkhorseAgent,
    build_strict_json_schema,
    extract_retry_after_from_exception,
    parse_duration_seconds,
)
from app.ai.prompts import build_event_context_payload
from app.db.mongo import get_mongo_db
from app.logging_config import redact_sensitive_text
from app.models.ai import AgentLog, AgentRun, EventPlan
from app.models.event import Event
from app.schemas.ai import DevilsAdvocateOutput, MastermindOutput, WorkhorseOutput
from app.services.ai_orchestrator import run_event_planning
from app.services.planning_checks import (
    evaluate_plan_consistency,
    is_plan_approvable,
    merge_review_issues,
    verify_event_timing_and_timezone,
)


# ==============================================================================
# Valid Sample Payloads & Mock Helpers
# ==============================================================================


def _sample_mastermind_dict() -> dict:
    return {
        "event_analysis": (
            "Mid-sized product summit for 150 attendees requiring AV setup, "
            "catering, speaker coordination, and strict registration flow."
        ),
        "planning_strategy": (
            "Anchor venue logistics and keynote AV early, maintain a 10% contingency "
            "reserve, and sequence vendor bookings by long-lead dependency."
        ),
        "task_categories": [
            {
                "name": "Venue & AV",
                "priority": "critical",
                "description": "Main auditorium rental, microphones, projection, and livestreaming.",
                "target_budget_share_percent": 45.0,
            },
            {
                "name": "Catering & Hospitality",
                "priority": "high",
                "description": "Breakfast, lunch buffet, hydration, and dietary accommodations.",
                "target_budget_share_percent": 35.0,
            },
            {
                "name": "Contingency Buffer",
                "priority": "medium",
                "description": "Reserve allocation for unexpected onsite vendor overtime or staffing.",
                "target_budget_share_percent": 20.0,
            },
        ],
        "dependencies": [
            {
                "task": "Stage lighting cue sheet",
                "depends_on": "Venue technical walkthrough",
                "reason": "Ceiling rigging points and power load limits must be verified onsite first.",
            }
        ],
        "assumptions": [
            "Venue includes tables and seating for 150 guests.",
            "Speakers deliver slide decks 48 hours prior to event start.",
        ],
        "instructions_for_workhorse": [
            "Schedule load-in and sound check before guest registration opens.",
            "Keep every budget category explicitly marked as ai_estimate.",
        ],
    }


def _sample_workhorse_dict() -> dict:
    return {
        "plan_summary": (
            "Full execution blueprint covering morning setup, registration, keynote "
            "sessions, catering service, breakdown, and AI-estimated budget categories."
        ),
        "currency": "USD",
        "schedule_items": [
            {
                "title": "Venue Load-In and AV Soundcheck",
                "category": "Venue & AV",
                "start_offset_minutes": 0,
                "duration_minutes": 90,
                "assigned_role": "Production Lead",
                "notes": "Test wireless mics and backup HDMI feeds.",
            },
            {
                "title": "Registration & Keynote Session",
                "category": "Program",
                "start_offset_minutes": 90,
                "duration_minutes": 150,
                "assigned_role": "Event Host",
                "notes": "Badges scanned at main foyer.",
            },
        ],
        "budget_allocations": [
            {
                "category": "Venue & AV",
                "estimated_amount": 6500.00,
                "price_source": "ai_estimate",
                "rationale": "Estimated auditorium and basic AV package for 150 attendees.",
            },
            {
                "category": "Catering & Hospitality",
                "estimated_amount": 5250.00,
                "price_source": "ai_estimate",
                "rationale": "Estimated $35 per guest refreshments and boxed lunch.",
            },
            {
                "category": "Contingency Buffer",
                "estimated_amount": 1500.00,
                "price_source": "ai_estimate",
                "rationale": "Estimated reserve for day-of incidentals.",
            },
        ],
        "checklist_tasks": [
            {
                "title": "Confirm venue contract & floor plan",
                "category": "Venue & AV",
                "priority": "critical",
                "due_days_before_event": 45,
                "assigned_role": "Organizer",
                "dependencies": [],
            },
            {
                "title": "Finalize catering dietary headcount",
                "category": "Catering & Hospitality",
                "priority": "high",
                "due_days_before_event": 7,
                "assigned_role": "Catering Coordinator",
                "dependencies": ["Confirm venue contract & floor plan"],
            },
        ],
        "resource_requirements": [
            {
                "name": "Wireless lapel microphones",
                "category": "AV",
                "quantity": 4,
                "unit": "units",
                "notes": "Include spare battery packs.",
            },
            {
                "name": "Registration check-in tablets",
                "category": "Operations",
                "quantity": 3,
                "unit": "devices",
                "notes": "Offline QR cache enabled.",
            },
        ],
        "planning_assumptions": [
            "All vendor pricing remains AI-estimated pending signed vendor quotes.",
        ],
    }


def _sample_devils_advocate_dict() -> dict:
    return {
        "review_status": "needs_revision",
        "backend_validation_required": True,
        "overall_assessment": (
            "The draft covers core logistics cleanly, but load-in and catering buffer times "
            "require deterministic verification against total venue rental hours."
        ),
        "identified_issues": [
            {
                "code": "SCHED_SETUP_BUFFER",
                "category": "schedule",
                "severity": "medium",
                "title": "Limited buffer between AV check and registration",
                "explanation": "Zero transition gap separates load-in end from guest doors opening.",
                "recommended_correction": "Insert a 15-minute readiness buffer before badge pickup.",
            }
        ],
        "recommended_corrections": [
            "Confirm total venue overtime fee structure before signing final contract.",
        ],
        "unresolved_assumptions": [
            "Guest parking capacity and loading dock access hours remain unconfirmed.",
        ],
    }


def _clean_workhorse_for_sample_event() -> dict:
    """Workhorse payload matching _create_sample_event ($15,000, setup + program + teardown)."""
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


def _clean_devils_advocate_for_sample_event() -> dict:
    """Devil's Advocate payload with only a non-blocking medium warning."""
    data = _sample_devils_advocate_dict()
    data["review_status"] = "ready_for_backend_validation"
    data["identified_issues"][0]["requires_correction"] = False
    return data


def _fake_groq_response(
    payload: dict | str,
    *,
    prompt_tokens: int = 120,
    completion_tokens: int = 80,
):
    content = payload if isinstance(payload, str) else json.dumps(payload)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        ),
    )


def _register_and_login(client, csrf_client, email: str = "planner@example.com") -> str:
    token = csrf_client()
    resp = client.post(
        "/api/v1/auth/register",
        headers={"X-CSRFToken": token},
        json={
            "full_name": "Planner User",
            "email": email,
            "password": "StrongPassword123!",
            "confirm_password": "StrongPassword123!",
            "timezone": "UTC",
        },
    )
    assert resp.status_code == 201
    return csrf_client()


def _create_sample_event(client, token: str, title: str = "Annual Tech Forum") -> dict:
    resp = client.post(
        "/api/events",
        headers={"X-CSRFToken": token},
        json={
            "title": title,
            "description": "Three-track summit with catering and keynote AV.",
            "event_type": "conference",
            "event_date": "2027-05-15",
            "start_time": "09:00",
            "end_time": "17:00",
            "timezone": "UTC",
            "location": "San Francisco Convention Center",
            "guest_count": 150,
            "budget_total": "15000.00",
            "currency": "USD",
        },
    )
    assert resp.status_code == 201
    return resp.get_json()["data"]["event"]


def _install_mock_groq_sdk(monkeypatch, *, handlers_by_key: dict[str, callable]):
    """Patch groq.Groq so each agent key slot invokes its deterministic mock handler."""
    captured_calls: list[dict] = []

    class FakeGroq:
        def __init__(self, *, api_key=None, timeout=None, max_retries=0, **kwargs):
            self.api_key = api_key
            self.timeout = timeout
            self.max_retries = max_retries
            outer = self

            class _Completions:
                @staticmethod
                def create(**create_kwargs):
                    captured_calls.append(
                        {
                            "api_key": outer.api_key,
                            "timeout": outer.timeout,
                            "max_retries": outer.max_retries,
                            **create_kwargs,
                        }
                    )
                    handler = handlers_by_key[outer.api_key]
                    return handler(create_kwargs)

            self.chat = SimpleNamespace(completions=_Completions())

    monkeypatch.setattr(groq, "Groq", FakeGroq)
    return captured_calls


# ==============================================================================
# Unit Tests: Schemas, Client, Retry/Error Handling & Independent Agents
# ==============================================================================


def test_pydantic_schemas_reject_invalid_values_and_fake_quotes():
    MastermindOutput(**_sample_mastermind_dict())
    workhorse = WorkhorseOutput(**_sample_workhorse_dict())
    assert workhorse.compute_total_estimated_cost() == Decimal("13250.00")
    DevilsAdvocateOutput(**_sample_devils_advocate_dict())

    # Workhorse must never accept fabricated verified quotes.
    bad_workhorse = _sample_workhorse_dict()
    bad_workhorse["budget_allocations"][0]["price_source"] = "verified_quote"
    with pytest.raises(ValidationError):
        WorkhorseOutput(**bad_workhorse)

    # Devil's Advocate must never declare a plan approved or bypass backend verification.
    bad_review = _sample_devils_advocate_dict()
    bad_review["review_status"] = "approved"
    with pytest.raises(ValidationError):
        DevilsAdvocateOutput(**bad_review)

    bad_review_flag = _sample_devils_advocate_dict()
    bad_review_flag["backend_validation_required"] = False
    with pytest.raises(ValidationError):
        DevilsAdvocateOutput(**bad_review_flag)


def test_each_agent_works_independently_and_uses_assigned_key(app, monkeypatch):
    calls = _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_key_one": lambda _: _fake_groq_response(_sample_mastermind_dict(), prompt_tokens=100, completion_tokens=50),
            "gsk_key_two": lambda _: _fake_groq_response(_sample_workhorse_dict(), prompt_tokens=150, completion_tokens=90),
            "gsk_key_three": lambda _: _fake_groq_response(_sample_devils_advocate_dict(), prompt_tokens=110, completion_tokens=60),
        },
    )

    client = GroqClient(model="openai/gpt-oss-120b", timeout=30.0, max_retries=2, retry_backoff_seconds=0.0)
    with app.app_context():
        event = Event(
            id=uuid.uuid4(),
            owner_user_id=uuid.uuid4(),
            title="Independent Test Summit",
            event_type="conference",
            start_at=datetime(2027, 5, 15, 9, 0, tzinfo=timezone.utc),
            end_at=datetime(2027, 5, 15, 17, 0, tzinfo=timezone.utc),
            timezone="UTC",
            location="NYC",
            guest_count=120,
            budget_total=Decimal("14000.00"),
            currency="USD",
        )

        _, m_res = MastermindAgent(client, "gsk_key_one").run(event)
        _, w_res = WorkhorseAgent(client, "gsk_key_two").run(event, m_res.parsed)
        _, d_res = DevilsAdvocateAgent(client, "gsk_key_three").run(event, m_res.parsed, w_res.parsed)

    assert len(calls) == 3
    assert [c["api_key"] for c in calls] == ["gsk_key_one", "gsk_key_two", "gsk_key_three"]
    assert all(c["model"] == "openai/gpt-oss-120b" for c in calls)
    assert all(c["response_format"]["type"] == "json_schema" for c in calls)
    assert all(c["response_format"]["json_schema"]["strict"] is True for c in calls)
    assert m_res.total_tokens == 150
    assert w_res.parsed.budget_allocations[0].price_source == "ai_estimate"
    assert d_res.parsed.backend_validation_required is True


def test_groq_client_handles_missing_key_malformed_json_and_retries(monkeypatch):
    # 1. Missing API key fails immediately without invoking SDK.
    sdk_calls = []

    class ShouldNotBeCalled:
        def __init__(self, **kwargs):
            sdk_calls.append(kwargs)

    client = GroqClient(
        model="openai/gpt-oss-120b",
        max_retries=2,
        retry_backoff_seconds=0.0,
        client_factory=ShouldNotBeCalled,
    )
    with pytest.raises(AIConfigurationError):
        client.generate_structured(
            api_key="",
            api_key_slot="GROQ_API_KEY_1",
            schema_name="mastermind_output",
            response_schema=MastermindOutput,
            system_prompt="test",
            user_payload={},
        )
    assert sdk_calls == []

    # 2. Malformed JSON fails immediately without retrying.
    calls = _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={"gsk_bad_json": lambda _: _fake_groq_response("{not valid json")},
    )
    client_malformed = GroqClient(model="openai/gpt-oss-120b", max_retries=2, retry_backoff_seconds=0.0)
    with pytest.raises(AIValidationError):
        client_malformed.generate_structured(
            api_key="gsk_bad_json",
            api_key_slot="GROQ_API_KEY_1",
            schema_name="mastermind_output",
            response_schema=MastermindOutput,
            system_prompt="test",
            user_payload={},
        )
    assert len(calls) == 1

    # 3. Timeout retries bounded to max_retries + 1 attempts.
    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")

    def raise_timeout(_):
        raise groq.APITimeoutError(request=req)

    calls_timeout = _install_mock_groq_sdk(monkeypatch, handlers_by_key={"gsk_timeout": raise_timeout})
    client_retry = GroqClient(model="openai/gpt-oss-120b", max_retries=2, retry_backoff_seconds=0.0)
    with pytest.raises(AITimeoutError):
        client_retry.generate_structured(
            api_key="gsk_timeout",
            api_key_slot="GROQ_API_KEY_1",
            schema_name="mastermind_output",
            response_schema=MastermindOutput,
            system_prompt="test",
            user_payload={},
        )
    assert len(calls_timeout) == 3

    # 4. RateLimitError recovers on transient retry, or fails cleanly if exhausted.
    attempts = {"count": 0}
    resp429 = httpx.Response(429, request=req)

    def flaky_rate_limit(_):
        attempts["count"] += 1
        if attempts["count"] < 2:
            raise groq.RateLimitError("Rate limit hit", response=resp429, body=None)
        return _fake_groq_response(_sample_mastermind_dict())

    _install_mock_groq_sdk(monkeypatch, handlers_by_key={"gsk_rl": flaky_rate_limit})
    recovered = client_retry.generate_structured(
        api_key="gsk_rl",
        api_key_slot="GROQ_API_KEY_1",
        schema_name="mastermind_output",
        response_schema=MastermindOutput,
        system_prompt="test",
        user_payload={},
    )
    assert recovered.attempts == 2

    def always_rate_limited(_):
        raise groq.RateLimitError("Rate limit hit", response=resp429, body=None)

    _install_mock_groq_sdk(monkeypatch, handlers_by_key={"gsk_rl_always": always_rate_limited})
    with pytest.raises(AIRateLimitError):
        client_retry.generate_structured(
            api_key="gsk_rl_always",
            api_key_slot="GROQ_API_KEY_1",
            schema_name="mastermind_output",
            response_schema=MastermindOutput,
            system_prompt="test",
            user_payload={},
        )

    # 5. Auth failure fails immediately without retry and redacts secret keys.
    resp401 = httpx.Response(401, request=req)

    def bad_auth(_):
        raise groq.AuthenticationError("Invalid token gsk_secret_token_xyz99", response=resp401, body=None)

    calls_auth = _install_mock_groq_sdk(monkeypatch, handlers_by_key={"gsk_secret_token_xyz99": bad_auth})
    with pytest.raises(AIAuthenticationError) as exc_info:
        client_retry.generate_structured(
            api_key="gsk_secret_token_xyz99",
            api_key_slot="GROQ_API_KEY_1",
            schema_name="mastermind_output",
            response_schema=MastermindOutput,
            system_prompt="test",
            user_payload={},
        )
    assert len(calls_auth) == 1
    assert "gsk_secret_token_xyz99" not in str(exc_info.value)
    assert "[REDACTED]" in redact_sensitive_text("Bearer gsk_secret_token_xyz99")


# ==============================================================================
# Integration & REST API Tests: Orchestration, DB Persistence, Security & UI
# ==============================================================================


def test_full_orchestration_api_and_versioning(app, client, csrf_client, monkeypatch):
    monkeypatch.setitem(app.config, "GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_1", "gsk_test_mastermind_key")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_2", "gsk_test_workhorse_key")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_3", "gsk_test_devils_key")
    monkeypatch.setitem(app.config, "GROQ_MAX_RETRIES", 0)

    calls = _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_test_mastermind_key": lambda _: _fake_groq_response(_sample_mastermind_dict(), prompt_tokens=100, completion_tokens=50),
            "gsk_test_workhorse_key": lambda _: _fake_groq_response(_clean_workhorse_for_sample_event(), prompt_tokens=200, completion_tokens=120),
            "gsk_test_devils_key": lambda _: _fake_groq_response(_clean_devils_advocate_for_sample_event(), prompt_tokens=90, completion_tokens=60),
        },
    )

    csrf_token = _register_and_login(client, csrf_client)
    event = _create_sample_event(client, csrf_token)
    event_id = event["id"]

    # Missing CSRF token must be rejected.
    no_csrf = client.post(f"/api/events/{event_id}/ai/runs", json={})
    assert no_csrf.status_code == 400
    assert no_csrf.get_json()["error"]["code"] == "CSRF_INVALID"

    # Trigger full 3-agent workflow.
    run_resp = client.post(
        f"/api/events/{event_id}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert run_resp.status_code == 201
    payload = run_resp.get_json()["data"]
    assert payload["run"]["status"] == "completed"
    assert payload["run"]["current_stage"] == "completed"
    assert payload["run"]["total_tokens"] == 620
    assert [log["agent_role"] for log in payload["run"]["logs"]] == [
        "mastermind",
        "workhorse",
        "devils_advocate",
    ]
    assert [log["api_key_slot"] for log in payload["run"]["logs"]] == [
        "GROQ_API_KEY_1",
        "GROQ_API_KEY_2",
        "GROQ_API_KEY_3",
    ]
    assert payload["plan"]["version_number"] == 1
    assert payload["plan"]["ai_verified"] is False
    assert payload["plan"]["status"] == "needs_review"
    assert payload["plan"]["total_estimated_cost"] == "15000.00"

    # Verify agent-to-agent structured communication in persisted logs.
    with app.app_context():
        logs = [
            AgentLog.from_doc(d)
            for d in get_mongo_db()["agent_logs"].find().sort("execution_order", 1)
        ]
        assert len(logs) == 3
        assert "mastermind_strategy" in logs[1].input_payload
        assert "mastermind_strategy" in logs[2].input_payload
        assert "workhorse_plan" in logs[2].input_payload
        assert [c["api_key"] for c in calls] == [
            "gsk_test_mastermind_key",
            "gsk_test_workhorse_key",
            "gsk_test_devils_key",
        ]

    # Re-run via /api/v1 alias to verify v2 plan creation and is_current rotation.
    rerun_resp = client.post(
        f"/api/v1/events/{event_id}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert rerun_resp.status_code == 201
    assert rerun_resp.get_json()["data"]["plan"]["version_number"] == 2

    # List & inspect runs and plans.
    runs_list = client.get(f"/api/events/{event_id}/ai/runs")
    assert runs_list.status_code == 200
    assert runs_list.get_json()["data"]["count"] == 2

    run_id = payload["run"]["id"]
    run_detail = client.get(f"/api/events/{event_id}/ai/runs/{run_id}")
    assert run_detail.status_code == 200
    assert run_detail.get_json()["data"]["run"]["id"] == run_id

    plans_list = client.get(f"/api/events/{event_id}/plans")
    assert plans_list.status_code == 200
    assert plans_list.get_json()["data"]["count"] == 2

    latest_plan = client.get(f"/api/events/{event_id}/plans/latest")
    assert latest_plan.status_code == 200
    assert latest_plan.get_json()["data"]["plan"]["version_number"] == 2

    v1_plan_id = payload["plan"]["id"]
    v1_detail = client.get(f"/api/events/{event_id}/plans/{v1_plan_id}")
    assert v1_detail.status_code == 200
    assert v1_detail.get_json()["data"]["plan"]["is_current"] is False

    # Verify UI event detail page renders the Planning Studio cleanly without technical leaks.
    detail_html = client.get(f"/events/{event_id}").get_data(as_text=True)
    assert "Agent Trio Collaboration Studio" in detail_html
    assert "Mastermind" in detail_html
    assert "Workhorse" in detail_html
    assert "Devil&#39;s Advocate" in detail_html or "Devil's Advocate" in detail_html
    assert "Annual Tech Forum" in detail_html
    assert "SCHED_SETUP_BUFFER" in detail_html
    assert "AI Estimate" in detail_html
    assert "Key Slot" not in detail_html
    assert "GROQ_API_KEY" not in detail_html
    assert "openai/gpt-oss-120b" not in detail_html
    assert 'meta name="csrf-token"' in detail_html


def test_failed_agent_execution_saves_failure_log_without_partial_plan(app, client, csrf_client, monkeypatch):
    monkeypatch.setitem(app.config, "GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_1", "gsk_stage1_ok")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_2", "gsk_stage2_bad_json")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_3", "gsk_stage3_unused")
    monkeypatch.setitem(app.config, "GROQ_MAX_RETRIES", 0)

    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_stage1_ok": lambda _: _fake_groq_response(_sample_mastermind_dict(), prompt_tokens=75, completion_tokens=25),
            "gsk_stage2_bad_json": lambda _: _fake_groq_response("{broken json output from workhorse"),
            "gsk_stage3_unused": lambda _: _fake_groq_response(_sample_devils_advocate_dict()),
        },
    )

    csrf_token = _register_and_login(client, csrf_client)
    event = _create_sample_event(client, csrf_token)
    event_id = event["id"]

    resp = client.post(
        f"/api/events/{event_id}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert resp.status_code == 502
    err = resp.get_json()["error"]
    assert err["code"] == "AI_INVALID_OUTPUT"
    run_data = err["details"]["run"]
    assert run_data["status"] == "failed"
    assert run_data["current_stage"] == "failed"
    assert run_data["total_tokens"] == 300
    assert len(run_data["logs"]) == 2
    assert run_data["logs"][0]["status"] == "success"
    assert run_data["logs"][1]["status"] == "validation_error"
    assert run_data["logs"][1]["total_tokens"] == 200

    # Never save an incomplete EventPlan on mid-run failure.
    with app.app_context():
        assert get_mongo_db()["event_plans"].count_documents({"event_id": str(event_id)}) == 0

    latest_resp = client.get(f"/api/events/{event_id}/plans/latest")
    assert latest_resp.status_code == 404
    assert latest_resp.get_json()["error"]["code"] == "PLAN_NOT_FOUND"


def test_duplicate_active_run_is_blocked_with_409(app, client, csrf_client):
    csrf_token = _register_and_login(client, csrf_client)
    event = _create_sample_event(client, csrf_token)
    event_id = uuid.UUID(event["id"])

    with app.app_context():
        ev = Event.from_doc(get_mongo_db()["events"].find_one({"id": str(event_id)}))
        active_run = AgentRun(
            event_id=ev.id,
            triggered_by_user_id=ev.owner_user_id,
            status="running",
            current_stage="workhorse",
            ai_provider="groq",
            ai_model="openai/gpt-oss-120b",
        )
        get_mongo_db()["agent_runs"].insert_one(active_run.to_doc())

    dup_resp = client.post(
        f"/api/events/{event_id}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert dup_resp.status_code == 409
    assert dup_resp.get_json()["error"]["code"] == "DUPLICATE_RUN"


def test_ai_endpoints_enforce_auth_and_404_ownership(app, client, csrf_client, monkeypatch):
    # Unauthenticated access must fail with 401 (with valid session CSRF for POST).
    anon_csrf = csrf_client()
    unauth = client.post(
        f"/api/events/{uuid.uuid4()}/ai/runs",
        headers={"X-CSRFToken": anon_csrf},
        json={},
    )
    assert unauth.status_code == 401
    assert client.get(f"/api/events/{uuid.uuid4()}/ai/runs").status_code == 401
    assert client.get(f"/api/events/{uuid.uuid4()}/plans/latest").status_code == 401

    monkeypatch.setitem(app.config, "GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_1", "gsk_owner_1")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_2", "gsk_owner_2")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_3", "gsk_owner_3")
    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_owner_1": lambda _: _fake_groq_response(_sample_mastermind_dict()),
            "gsk_owner_2": lambda _: _fake_groq_response(_sample_workhorse_dict()),
            "gsk_owner_3": lambda _: _fake_groq_response(_sample_devils_advocate_dict()),
        },
    )

    # User A creates an event and generates a plan.
    token_a = _register_and_login(client, csrf_client, email="owner_a@example.com")
    event_a = _create_sample_event(client, token_a, title="Owner A Gala")
    run_a_resp = client.post(
        f"/api/events/{event_a['id']}/ai/runs",
        headers={"X-CSRFToken": token_a},
        json={},
    )
    assert run_a_resp.status_code == 201
    run_a_id = run_a_resp.get_json()["data"]["run"]["id"]
    plan_a_id = run_a_resp.get_json()["data"]["plan"]["id"]

    # Switch session to User B.
    client_b = app.test_client()
    token_b = _register_and_login(
        client_b,
        lambda: client_b.get("/api/v1/auth/csrf").get_json()["data"]["csrf_token"],
        email="other_b@example.com",
    )

    # User B receives 404 across all AI endpoints for User A's event/run/plan.
    assert client_b.post(
        f"/api/events/{event_a['id']}/ai/runs",
        headers={"X-CSRFToken": token_b},
        json={},
    ).status_code == 404
    assert client_b.get(f"/api/events/{event_a['id']}/ai/runs").status_code == 404
    assert client_b.get(f"/api/events/{event_a['id']}/ai/runs/{run_a_id}").status_code == 404
    assert client_b.get(f"/api/events/{event_a['id']}/plans").status_code == 404
    assert client_b.get(f"/api/events/{event_a['id']}/plans/latest").status_code == 404
    assert client_b.get(f"/api/events/{event_a['id']}/plans/{plan_a_id}").status_code == 404
    assert client_b.get(f"/events/{event_a['id']}").status_code == 404


def test_missing_server_groq_keys_returns_503_without_exposing_secrets(app, client, csrf_client, monkeypatch):
    monkeypatch.setitem(app.config, "GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_1", "")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_2", "")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_3", "")

    csrf_token = _register_and_login(client, csrf_client)
    event = _create_sample_event(client, csrf_token)

    resp = client.post(
        f"/api/events/{event['id']}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert resp.status_code == 503
    body = resp.get_json()
    assert body["error"]["code"] == "AI_NOT_CONFIGURED"
    assert "not configured" in body["error"]["message"].lower()
    assert body["error"]["details"]["run"]["status"] == "failed"

    # Also test orchestrator directly when called cleanly.
    with app.app_context():
        ev = Event.from_doc(get_mongo_db()["events"].find_one({"id": str(event["id"])}))
        outcome = run_event_planning(ev.id, ev.owner_user_id)
        assert outcome.succeeded is False
        assert isinstance(outcome.error, AIConfigurationError)


def test_rate_limit_header_parsing_backoff_jitter_and_recovery(monkeypatch):
    assert parse_duration_seconds("18.9375s") == pytest.approx(18.9375)
    assert parse_duration_seconds("1m5.5s") == pytest.approx(65.5)
    assert parse_duration_seconds("500ms") == pytest.approx(0.5)
    assert parse_duration_seconds("14") == pytest.approx(14.0)

    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    # Real-world Groq TPM error message contains a billing upsell link; must stay retryable.
    tpm_resp = httpx.Response(
        429,
        request=req,
        headers={"retry-after": "19", "x-ratelimit-reset-tokens": "18.9375s"},
    )
    tpm_exc = groq.RateLimitError(
        "Rate limit reached for model `openai/gpt-oss-120b` on tokens per minute (TPM): "
        "Limit 8000, Used 5881, Requested 4644. Please try again in 18.9375s. "
        "Need more tokens? Upgrade to Dev Tier today at https://console.groq.com/settings/billing",
        response=tpm_resp,
        body=None,
    )
    assert extract_retry_after_from_exception(tpm_exc) == pytest.approx(19.0)

    sleep_log: list[float] = []
    attempts = {"count": 0}

    def retry_then_succeed(_):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise tpm_exc
        return _fake_groq_response(_sample_mastermind_dict())

    _install_mock_groq_sdk(monkeypatch, handlers_by_key={"gsk_tpm": retry_then_succeed})
    client = GroqClient(
        model="openai/gpt-oss-120b",
        max_retries=2,
        retry_backoff_seconds=1.5,
        retry_max_wait_seconds=25.0,
        sleep_fn=sleep_log.append,
        jitter_fn=lambda low, high: (low + high) / 2.0,
    )
    res = client.generate_structured(
        api_key="gsk_tpm",
        api_key_slot="GROQ_API_KEY_1",
        schema_name="mastermind_output",
        response_schema=MastermindOutput,
        system_prompt="test",
        user_payload={},
    )
    assert res.attempts == 2
    assert len(sleep_log) == 1
    # Respects Retry-After (19.0s) plus midpoint jitter pad (0.55s).
    assert sleep_log[0] == pytest.approx(19.55)

    # Exceeding retry_max_wait_seconds fails cleanly without sleeping 120s.
    long_resp = httpx.Response(429, request=req, headers={"retry-after": "120"})
    long_exc = groq.RateLimitError("Please try again in 2m.", response=long_resp, body=None)
    _install_mock_groq_sdk(monkeypatch, handlers_by_key={"gsk_long": lambda _: (_ for _ in ()).throw(long_exc)})
    short_cap_sleeps: list[float] = []
    short_cap_client = GroqClient(
        model="openai/gpt-oss-120b",
        max_retries=3,
        retry_backoff_seconds=1.0,
        retry_max_wait_seconds=20.0,
        sleep_fn=short_cap_sleeps.append,
    )
    with pytest.raises(AIRateLimitError) as exc_info:
        short_cap_client.generate_structured(
            api_key="gsk_long",
            api_key_slot="GROQ_API_KEY_1",
            schema_name="mastermind_output",
            response_schema=MastermindOutput,
            system_prompt="test",
            user_payload={},
        )
    assert short_cap_sleeps == []
    assert "120s" in exc_info.value.user_message


def test_quota_exhaustion_fails_fast_without_retries(app, client, csrf_client, monkeypatch):
    monkeypatch.setitem(app.config, "GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_1", "gsk_quota_1")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_2", "gsk_quota_2")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_3", "gsk_quota_3")
    monkeypatch.setitem(app.config, "GROQ_MAX_RETRIES", 3)

    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    resp429 = httpx.Response(429, request=req)
    quota_exc = groq.RateLimitError(
        "Rate limit reached on tokens per day (TPD): You exceeded your current quota.",
        response=resp429,
        body={"error": {"code": "insufficient_quota", "type": "insufficient_quota"}},
    )

    calls = _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_quota_1": lambda _: (_ for _ in ()).throw(quota_exc),
            "gsk_quota_2": lambda _: (_ for _ in ()).throw(quota_exc),
            "gsk_quota_3": lambda _: (_ for _ in ()).throw(quota_exc),
        },
    )

    csrf_token = _register_and_login(client, csrf_client, email="quota@example.com")
    event = _create_sample_event(client, csrf_token)

    resp = client.post(
        f"/api/events/{event['id']}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert resp.status_code == 429
    body = resp.get_json()
    assert body["error"]["code"] == "AI_QUOTA_EXHAUSTED"
    # Permanent quota exhaustion must not waste retries per key (at most 1 attempt per pool key).
    assert len(calls) <= 3


def test_proactive_tpm_pacing_pauses_before_next_stage_when_headers_low(app, client, csrf_client, monkeypatch):
    monkeypatch.setitem(app.config, "GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_1", "gsk_pace_1")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_2", "gsk_pace_2")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_3", "gsk_pace_3")

    sleep_log: list[float] = []

    class FakeRawGroq:
        def __init__(self, *, api_key=None, **kwargs):
            self.api_key = api_key

            class _RawCompletions:
                @staticmethod
                def create(**_):
                    if api_key == "gsk_pace_1":
                        parsed = _fake_groq_response(_sample_mastermind_dict())
                        headers = {"x-ratelimit-remaining-tokens": "6200", "x-ratelimit-reset-tokens": "2s"}
                    elif api_key == "gsk_pace_2":
                        parsed = _fake_groq_response(_clean_workhorse_for_sample_event())
                        headers = {"x-ratelimit-remaining-tokens": "900", "x-ratelimit-reset-tokens": "4.5s"}
                    else:
                        parsed = _fake_groq_response(_clean_devils_advocate_for_sample_event())
                        headers = {"x-ratelimit-remaining-tokens": "5000", "x-ratelimit-reset-tokens": "1s"}
                    return SimpleNamespace(headers=headers, parse=lambda p=parsed: p)

            class _Completions:
                with_raw_response = _RawCompletions()

            self.chat = SimpleNamespace(completions=_Completions())

    monkeypatch.setattr(groq, "Groq", FakeRawGroq)
    monkeypatch.setattr("app.ai.client.time.sleep", sleep_log.append)

    csrf_token = _register_and_login(client, csrf_client, email="pacing@example.com")
    event = _create_sample_event(client, csrf_token)
    resp = client.post(
        f"/api/events/{event['id']}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert resp.status_code == 201
    # Paused proactively between Stage 2 (remaining=900 < 3000) and Stage 3 (4.5s + 0.35s).
    assert len(sleep_log) == 1
    assert sleep_log[0] == pytest.approx(4.85)


def test_stale_abandoned_run_recovers_cleanly(app, client, csrf_client, monkeypatch):
    monkeypatch.setitem(app.config, "GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_1", "gsk_stale_1")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_2", "gsk_stale_2")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_3", "gsk_stale_3")
    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_stale_1": lambda _: _fake_groq_response(_sample_mastermind_dict()),
            "gsk_stale_2": lambda _: _fake_groq_response(_sample_workhorse_dict()),
            "gsk_stale_3": lambda _: _fake_groq_response(_sample_devils_advocate_dict()),
        },
    )

    csrf_token = _register_and_login(client, csrf_client, email="stale@example.com")
    event = _create_sample_event(client, csrf_token)
    event_id = uuid.UUID(event["id"])

    with app.app_context():
        ev = Event.from_doc(get_mongo_db()["events"].find_one({"id": str(event_id)}))
        abandoned = AgentRun(
            event_id=ev.id,
            triggered_by_user_id=ev.owner_user_id,
            status="running",
            current_stage="workhorse",
            ai_provider="groq",
            ai_model="openai/gpt-oss-120b",
            started_at=datetime.now(timezone.utc) - timedelta(minutes=15),
        )
        get_mongo_db()["agent_runs"].insert_one(abandoned.to_doc())
        abandoned_id = abandoned.id

    resp = client.post(
        f"/api/events/{event_id}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert resp.status_code == 201
    with app.app_context():
        old_run = AgentRun.from_doc(get_mongo_db()["agent_runs"].find_one({"id": str(abandoned_id)}))
        assert old_run.status == "failed"
        assert old_run.current_stage == "failed"


def test_json_validate_failed_bad_request_maps_to_validation_error(app, client, csrf_client, monkeypatch):
    # Ensure strict schema strips 'default' and 'title' metadata for Groq compatibility.
    strict_schema = build_strict_json_schema(WorkhorseOutput)
    assert "title" not in strict_schema
    sched_props = strict_schema["$defs"]["WorkhorseScheduleItem"]["properties"]
    assert "default" not in sched_props["notes"]

    monkeypatch.setitem(app.config, "GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_1", "gsk_badreq_1")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_2", "gsk_badreq_2")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_3", "gsk_badreq_3")

    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    resp400 = httpx.Response(400, request=req)
    bad_req = groq.BadRequestError(
        "Error code: 400 - {'error': {'code': 'json_validate_failed'}}",
        response=resp400,
        body={
            "error": {
                "code": "json_validate_failed",
                "failed_generation": '{"event_analysis":"truncated gsk_secret_999',
            }
        },
    )

    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={"gsk_badreq_1": lambda _: (_ for _ in ()).throw(bad_req)},
    )

    csrf_token = _register_and_login(client, csrf_client, email="jvf@example.com")
    event = _create_sample_event(client, csrf_token)
    resp = client.post(
        f"/api/events/{event['id']}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert resp.status_code == 502
    err = resp.get_json()["error"]
    assert err["code"] == "AI_INVALID_OUTPUT"
    log_entry = err["details"]["run"]["logs"][0]
    assert log_entry["status"] == "validation_error"
    assert "gsk_secret_999" not in (log_entry["raw_response_excerpt"] or "")
    assert "gsk_[REDACTED]" in (log_entry["raw_response_excerpt"] or "")


def test_retry_wait_never_exceeds_configured_max_wait(monkeypatch):
    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    near_cap_resp = httpx.Response(429, request=req, headers={"retry-after": "24.8"})
    near_cap_exc = groq.RateLimitError("Rate limit near cap", response=near_cap_resp, body=None)

    sleeps: list[float] = []
    attempts = {"count": 0}

    def retry_once(_):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise near_cap_exc
        return _fake_groq_response(_sample_mastermind_dict())

    _install_mock_groq_sdk(monkeypatch, handlers_by_key={"gsk_cap": retry_once})
    client = GroqClient(
        model="openai/gpt-oss-120b",
        max_retries=2,
        retry_backoff_seconds=1.5,
        retry_max_wait_seconds=25.0,
        sleep_fn=sleeps.append,
        jitter_fn=lambda _lo, hi: hi,
    )
    client.generate_structured(
        api_key="gsk_cap",
        api_key_slot="GROQ_API_KEY_1",
        schema_name="mastermind_output",
        response_schema=MastermindOutput,
        system_prompt="test",
        user_payload={},
    )
    assert len(sleeps) == 1
    assert sleeps[0] <= 25.0
    assert sleeps[0] == pytest.approx(25.0)


def test_active_stage_heartbeat_prevents_false_stale_recovery(app, client, csrf_client):
    csrf_token = _register_and_login(client, csrf_client, email="heartbeat@example.com")
    event = _create_sample_event(client, csrf_token)
    event_id = uuid.UUID(event["id"])

    with app.app_context():
        ev = Event.from_doc(get_mongo_db()["events"].find_one({"id": str(event_id)}))
        now = datetime.now(timezone.utc)
        # Started 15m ago (older than 10m floor), but Stage 1 logged 30s ago -> still active.
        active = AgentRun(
            event_id=ev.id,
            triggered_by_user_id=ev.owner_user_id,
            status="running",
            current_stage="workhorse",
            ai_provider="groq",
            ai_model="openai/gpt-oss-120b",
            started_at=now - timedelta(minutes=15),
        )
        get_mongo_db()["agent_runs"].insert_one(active.to_doc())
        log_doc = AgentLog(
            agent_run_id=active.id,
            agent_role="mastermind",
            execution_order=1,
            api_key_slot="GROQ_API_KEY_1",
            prompt_version="mastermind_v1",
            status="success",
            input_payload={"event_id": str(ev.id)},
            output_payload=_sample_mastermind_dict(),
            created_at=now - timedelta(seconds=30),
        ).to_doc()
        get_mongo_db()["agent_logs"].insert_one(log_doc)

    resp = client.post(
        f"/api/events/{event_id}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert resp.status_code == 409
    assert resp.get_json()["error"]["code"] == "DUPLICATE_RUN"


def test_env_overrides_and_bearer_json_secret_redaction(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "test-override-secret-key-at-least-32-chars")
    monkeypatch.setenv("MONGODB_URI", "mongodb://127.0.0.1:27017/agent_trio_test")
    monkeypatch.setenv("AI_PROVIDER", "")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setenv("GROQ_TIMEOUT", "75")
    monkeypatch.setenv("GROQ_MAX_RETRIES", "4")
    monkeypatch.setenv("GROQ_MAX_RETRY_WAIT", "30")
    monkeypatch.setenv("GROQ_MAX_COMPLETION_TOKENS", "4096")

    import mongomock
    created = create_app({"FLASK_ENV": "testing", "TESTING": True, "MONGO_CLIENT_OVERRIDE": mongomock.MongoClient(tz_aware=True)})
    assert created.config["AI_PROVIDER"] == "auto"
    assert created.config["GROQ_MODEL"] == "openai/gpt-oss-120b"
    assert created.config["GROQ_TIMEOUT"] == 75.0
    assert created.config["GROQ_MAX_RETRIES"] == 4
    assert created.config["GROQ_MAX_RETRY_WAIT"] == 30.0
    assert created.config["GROQ_MAX_COMPLETION_TOKENS"] == 4096

    scrubbed = redact_sensitive_text('Authorization: Bearer super_secret_tok {"api_key": "abc123"}')
    assert "super_secret_tok" not in scrubbed
    assert "abc123" not in scrubbed
    assert "[REDACTED]" in scrubbed
    assert redact_sensitive_text("Bearer tok_xyz_123") == "Bearer [REDACTED]"


def test_per_agent_token_limits_and_truncation_exhaustion(app, client, csrf_client, monkeypatch):
    monkeypatch.setitem(app.config, "GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_1", "gsk_tok_1")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_2", "gsk_tok_2")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_3", "gsk_tok_3")
    monkeypatch.setitem(app.config, "GROQ_MAX_TOKENS_MASTERMIND", 2400)
    monkeypatch.setitem(app.config, "GROQ_MAX_TOKENS_WORKHORSE", 4500)
    monkeypatch.setitem(app.config, "GROQ_MAX_TOKENS_DEVILS_ADVOCATE", 2600)

    # 1. Successful run passes distinct completion caps per agent.
    calls = _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_tok_1": lambda _: _fake_groq_response(_sample_mastermind_dict()),
            "gsk_tok_2": lambda _: _fake_groq_response(_clean_workhorse_for_sample_event()),
            "gsk_tok_3": lambda _: _fake_groq_response(_clean_devils_advocate_for_sample_event()),
        },
    )
    csrf_token = _register_and_login(client, csrf_client, email="tokens@example.com")
    event = _create_sample_event(client, csrf_token)
    ok_resp = client.post(
        f"/api/events/{event['id']}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert ok_resp.status_code == 201
    assert [c["max_completion_tokens"] for c in calls] == [2400, 4500, 2600]

    # 2. HTTP 200 finish_reason='length' rejects partial JSON cleanly and records usage.
    truncated_resp = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="length",
                message=SimpleNamespace(content='{"plan_summary":"partial...'),
            )
        ],
        usage=SimpleNamespace(prompt_tokens=600, completion_tokens=4500, total_tokens=5100),
    )
    calls_len = _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_tok_1": lambda _: _fake_groq_response(_sample_mastermind_dict(), prompt_tokens=100, completion_tokens=150),
            "gsk_tok_2": lambda _: truncated_resp,
            "gsk_tok_3": lambda _: _fake_groq_response(_sample_devils_advocate_dict()),
        },
    )
    fail_resp = client.post(
        f"/api/events/{event['id']}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert fail_resp.status_code == 502
    err = fail_resp.get_json()["error"]
    assert err["code"] == "AI_TOKEN_LIMIT_REACHED"
    assert len(calls_len) == 2
    run_info = err["details"]["run"]
    assert run_info["total_tokens"] == 5350
    assert run_info["logs"][1]["status"] == "validation_error"
    assert run_info["logs"][1]["completion_tokens"] == 4500

    # 3. Groq HTTP 400 max completion tokens reached triggers AITokenLimitError with zero retries.
    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    trunc_400 = groq.BadRequestError(
        "Error code: 400 - {'error': {'message': 'max completion tokens reached before generating a valid document', 'code': 'json_validate_failed'}}",
        response=httpx.Response(400, request=req),
        body={
            "error": {
                "code": "json_validate_failed",
                "message": "max completion tokens reached before generating a valid document: missing properties: 'resource_requirements', 'planning_assumptions'",
                "failed_generation": '{"plan_summary":"truncated"}',
            }
        },
    )
    calls_400 = _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_tok_1": lambda _: _fake_groq_response(_sample_mastermind_dict()),
            "gsk_tok_2": lambda _: (_ for _ in ()).throw(trunc_400),
            "gsk_tok_3": lambda _: _fake_groq_response(_sample_devils_advocate_dict()),
        },
    )
    fail_400 = client.post(
        f"/api/events/{event['id']}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert fail_400.status_code == 502
    assert fail_400.get_json()["error"]["code"] == "AI_TOKEN_LIMIT_REACHED"
    assert len(calls_400) == 2


def test_missing_title_in_schedule_and_checklist_rejected_strictly(app, client, csrf_client, monkeypatch):
    monkeypatch.setitem(app.config, "GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_1", "gsk_miss_1")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_2", "gsk_miss_2")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_3", "gsk_miss_3")

    missing_titles = _sample_workhorse_dict()
    del missing_titles["schedule_items"][0]["title"]
    del missing_titles["checklist_tasks"][0]["title"]

    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_miss_1": lambda _: _fake_groq_response(_sample_mastermind_dict()),
            "gsk_miss_2": lambda _: _fake_groq_response(missing_titles),
            "gsk_miss_3": lambda _: _fake_groq_response(_sample_devils_advocate_dict()),
        },
    )

    csrf_token = _register_and_login(client, csrf_client, email="missing_title@example.com")
    event = _create_sample_event(client, csrf_token)
    resp = client.post(
        f"/api/events/{event['id']}/ai/runs",
        headers={"X-CSRFToken": csrf_token},
        json={},
    )
    assert resp.status_code == 502
    err = resp.get_json()["error"]
    assert err["code"] == "AI_INVALID_OUTPUT"
    assert "schedule_items" in err["details"]["run"]["logs"][1]["error_detail"]
    assert "checklist_tasks" in err["details"]["run"]["logs"][1]["error_detail"]
    with app.app_context():
        assert get_mongo_db()["event_plans"].count_documents({"event_id": str(event["id"])}) == 0


def test_planning_checks_enforce_budget_catering_schedule_timezone_and_approval_gates(app):
    with app.app_context():
        # Pune event mirroring real 200-guest, 160m, INR 10,000 edge case + Asia/Kolkata TZ
        pune_event = Event(
            id=uuid.uuid4(),
            owner_user_id=uuid.uuid4(),
            title="Pune Founders Meetup",
            event_type="conference",
            start_at=datetime(2027, 6, 20, 4, 30, tzinfo=timezone.utc),  # 10:00 IST
            end_at=datetime(2027, 6, 20, 7, 10, tzinfo=timezone.utc),    # 12:40 IST (160m)
            timezone="Asia/Kolkata",
            location="Community Hall Pune",
            guest_count=200,
            budget_total=Decimal("10000.00"),
            currency="INR",
        )

        ctx = build_event_context_payload(pune_event)
        assert ctx["start_date"] == "2027-06-20"
        assert ctx["end_date"] == "2027-06-20"
        assert ctx["event_days"] == 1
        assert ctx["planning_window_minutes"] == 1440
        assert ctx["currency"] == "INR"
        for removed in ("timezone", "local_start", "local_end", "start_at_utc", "end_at_utc", "event_id", "status"):
            assert removed not in ctx

        bad_workhorse = WorkhorseOutput(
            plan_summary="Draft schedule with budget mismatch, overlaps, missing teardown, and low catering.",
            currency="INR",
            schedule_items=[
                {
                    "title": "Quick Room Prep",
                    "category": "Setup",
                    "start_offset_minutes": 0,
                    "duration_minutes": 10,  # Too short (<15m)
                    "assigned_role": "Ops",
                    "notes": "Short prep",
                },
                {
                    "title": "Main Talk & Q&A",
                    "category": "Program",
                    "start_offset_minutes": 5,  # Overlaps setup
                    "duration_minutes": 1450,   # Ends at 1455m > 1440m date-based planning window
                    "assigned_role": "Host",
                    "notes": "Keynote",
                },
            ],
            budget_allocations=[
                {
                    "category": "Venue",
                    "estimated_amount": 5000.00,
                    "price_source": "ai_estimate",
                    "rationale": "Hall fee",
                },
                {
                    "category": "Catering Refreshments",
                    "estimated_amount": 2000.00,  # 2000 / 200 = 10 INR/guest < 150 INR threshold!
                    "price_source": "ai_estimate",
                    "rationale": "Tea and snacks",
                },
            ],
            checklist_tasks=[
                {
                    "title": "Book community hall contract",
                    "category": "Venue",
                    "priority": "critical",
                    "due_days_before_event": 0,  # Pre-event booking wrongly scheduled on day 0
                    "assigned_role": "Organizer",
                    "dependencies": [],
                }
            ],
            resource_requirements=[
                {"name": "Chairs", "category": "Seating", "quantity": 200, "unit": "units", "notes": ""}
            ],
            planning_assumptions=["Community hall fits 200 attendees."],
        )

        issues = evaluate_plan_consistency(pune_event, bad_workhorse)
        codes = {issue["code"]: issue["severity"] for issue in issues}
        assert codes["BUDGET_ALLOCATION_MISMATCH"] == "high"
        assert codes["UNREALISTIC_PER_PERSON_CATERING"] == "critical"
        assert codes["UNVERIFIED_MARKET_PRICES"] == "medium"
        assert codes["UNVERIFIED_VENUE_CAPACITY"] == "high"
        assert codes["SCHEDULE_EXCEEDS_EVENT_WINDOW"] == "critical"
        assert codes["SCHEDULE_OVERLAP"] == "critical"
        assert codes["INSUFFICIENT_SETUP_DURATION"] == "high"
        assert codes["INSUFFICIENT_TEARDOWN_DURATION"] == "high"
        assert codes["PRE_EVENT_TASK_DUE_DAY_ZERO"] == "medium"

        # Invalid timezone is caught explicitly
        bad_tz_event = Event(
            id=uuid.uuid4(),
            owner_user_id=uuid.uuid4(),
            title="Bad TZ",
            event_type="conference",
            start_at=datetime(2027, 6, 20, 4, 30, tzinfo=timezone.utc),
            end_at=datetime(2027, 6, 20, 7, 10, tzinfo=timezone.utc),
            timezone="Invalid/Zone_Name",
            location="Hall",
            guest_count=50,
            budget_total=Decimal("5000.00"),
            currency="USD",
        )
        tz_issues = verify_event_timing_and_timezone(bad_tz_event)
        assert tz_issues[0]["code"] == "INVALID_EVENT_TIMEZONE"

        # Preserve Devil's Advocate issues and enforce approval block even if ai_verified were toggled
        da = DevilsAdvocateOutput(**_sample_devils_advocate_dict())
        merged = merge_review_issues(da, issues)
        assert any(m["code"] == "SCHED_SETUP_BUFFER" and m["source"] == "devils_advocate" for m in merged)
        ok_unverified, _ = is_plan_approvable(ai_verified=False, review_issues=merged)
        assert ok_unverified is False
        ok_critical, reason = is_plan_approvable(ai_verified=True, review_issues=merged)
        assert ok_critical is False
        assert "critical" in reason.lower()

        # Verify clean schedule + exact Decimal budget still preserves unverified gates without math/schedule issues
        clean_event = Event(
            id=uuid.uuid4(),
            owner_user_id=uuid.uuid4(),
            title="Clean Budget Summit",
            event_type="conference",
            start_at=datetime(2027, 6, 20, 9, 0, tzinfo=timezone.utc),
            end_at=datetime(2027, 6, 20, 14, 0, tzinfo=timezone.utc),  # 300m
            timezone="UTC",
            location="Main Hall",
            guest_count=100,
            budget_total=Decimal("10000.00"),
            currency="USD",
        )
        clean_workhorse = WorkhorseOutput(
            plan_summary="Aligned schedule with proper setup, catering, keynote, and teardown blocks.",
            currency="USD",
            schedule_items=[
                {
                    "title": "Venue Setup & Soundcheck",
                    "category": "Setup",
                    "start_offset_minutes": 0,
                    "duration_minutes": 30,
                    "assigned_role": "Production Lead",
                    "notes": "Load-in",
                },
                {
                    "title": "Main Summit Session",
                    "category": "Program",
                    "start_offset_minutes": 30,
                    "duration_minutes": 240,
                    "assigned_role": "Host",
                    "notes": "Keynote and lunch",
                },
                {
                    "title": "Venue Teardown & Strike",
                    "category": "Teardown",
                    "start_offset_minutes": 270,
                    "duration_minutes": 30,
                    "assigned_role": "Production Lead",
                    "notes": "Close-out",
                },
            ],
            budget_allocations=[
                {
                    "category": "Venue Rental",
                    "estimated_amount": 5000.00,
                    "price_source": "ai_estimate",
                    "rationale": "Estimated venue fee",
                },
                {
                    "category": "Catering & Beverages",
                    "estimated_amount": 3500.00,  # $35/guest >= $12 threshold
                    "price_source": "ai_estimate",
                    "rationale": "Estimated lunch and coffee",
                },
                {
                    "category": "Contingency Buffer",
                    "estimated_amount": 1500.00,
                    "price_source": "ai_estimate",
                    "rationale": "15% buffer",
                },
            ],
            checklist_tasks=[
                {
                    "title": "Sign venue agreement",
                    "category": "Venue",
                    "priority": "critical",
                    "due_days_before_event": 30,
                    "assigned_role": "Organizer",
                    "dependencies": [],
                }
            ],
            resource_requirements=[
                {"name": "Projector & PA", "category": "AV", "quantity": 1, "unit": "system", "notes": ""}
            ],
            planning_assumptions=["Catering quote pending."],
        )
        clean_issues = evaluate_plan_consistency(clean_event, clean_workhorse)
        assert {i["code"] for i in clean_issues} == {"UNVERIFIED_MARKET_PRICES", "UNVERIFIED_VENUE_CAPACITY"}
        ok_unverified_evidence, _ = is_plan_approvable(ai_verified=True, review_issues=clean_issues, has_verified_evidence=False)
        assert ok_unverified_evidence is False
        ok_verified_evidence, _ = is_plan_approvable(ai_verified=True, review_issues=clean_issues, has_verified_evidence=True)
        assert ok_verified_evidence is True
