"""Tests for automatic three-agent planning after event creation."""

from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

from app.db.mongo import get_mongo_db
from app.models.ai import AgentRun
from app.services.ai_orchestrator import (
    execute_reserved_run,
    recover_stale_runs_for_event,
    reserve_event_planning_run,
)
from tests.conftest import extract_csrf_token
from tests.test_ai_phase3 import (
    _clean_devils_advocate_for_sample_event,
    _clean_workhorse_for_sample_event,
    _fake_groq_response,
    _install_mock_groq_sdk,
    _register_and_login,
    _sample_devils_advocate_dict,
    _sample_mastermind_dict,
    _sample_workhorse_dict,
)


def _configure_mock_groq_keys(app, monkeypatch, handlers_by_key: dict):
    monkeypatch.setitem(app.config, "AI_AUTO_START_ON_CREATE", True)
    monkeypatch.setitem(app.config, "AI_PROVIDER", "groq")
    monkeypatch.setitem(app.config, "GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_1", "gsk_auto_m")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_2", "gsk_auto_w")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_3", "gsk_auto_d")
    return _install_mock_groq_sdk(monkeypatch, handlers_by_key=handlers_by_key)


def _wait_for_run_terminal(app, event_id: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    with app.app_context():
        while time.monotonic() < deadline:
            doc = get_mongo_db()["agent_runs"].find_one({"event_id": str(event_id)})
            if doc and doc.get("status") in ("completed", "failed"):
                return doc
            time.sleep(0.05)
        return get_mongo_db()["agent_runs"].find_one({"event_id": str(event_id)}) or {}


def test_event_creation_auto_starts_three_agent_pipeline_in_order(app, client, csrf_client, monkeypatch):
    call_order: list[str] = []

    def _m(_):
        call_order.append("mastermind")
        return _fake_groq_response(_sample_mastermind_dict())

    def _w(_):
        call_order.append("workhorse")
        return _fake_groq_response(_clean_workhorse_for_sample_event())

    def _d(_):
        call_order.append("devils_advocate")
        return _fake_groq_response(_clean_devils_advocate_for_sample_event())

    _configure_mock_groq_keys(
        app,
        monkeypatch,
        {"gsk_auto_m": _m, "gsk_auto_w": _w, "gsk_auto_d": _d},
    )

    token = _register_and_login(client, csrf_client, email="autostart_api@example.com")
    resp = client.post(
        "/api/v1/events",
        headers={"X-CSRFToken": token},
        json={
            "title": "Auto Start Summit",
            "description": "Automatic planning test event.",
            "event_type": "conference",
            "event_date": "2027-07-10",
            "start_time": "09:00",
            "end_time": "17:00",
            "timezone": "UTC",
            "location": "Bengaluru",
            "guest_count": 100,
            "budget_total": "15000.00",
            "currency": "USD",
        },
    )
    assert resp.status_code == 201
    data = resp.get_json()["data"]
    event_id = data["event"]["id"]
    assert "ai_run" in data
    assert data["ai_run"]["status"] in ("pending", "running", "completed")

    final_run = _wait_for_run_terminal(app, event_id)
    assert final_run["status"] == "completed"
    assert final_run["current_stage"] == "completed"
    assert call_order == ["mastermind", "workhorse", "devils_advocate"]

    with app.app_context():
        db = get_mongo_db()
        plan_doc = db["event_plans"].find_one({"event_id": event_id, "is_current": True})
        assert plan_doc is not None
        assert plan_doc["ai_verified"] is False
        logs = list(db["agent_logs"].find({"agent_run_id": final_run["id"]}).sort("execution_order", 1))
        assert [log["agent_role"] for log in logs] == ["mastermind", "workhorse", "devils_advocate"]

    # Refreshing the event detail page must NOT regenerate a completed plan
    runs_before = client.get(f"/api/v1/events/{event_id}/ai/runs").get_json()["data"]["count"]
    detail_html = client.get(f"/events/{event_id}").get_data(as_text=True)
    assert "Auto Start Summit" in detail_html
    assert "Refresh Event Plan" in detail_html
    runs_after = client.get(f"/api/v1/events/{event_id}/ai/runs").get_json()["data"]["count"]
    assert runs_before == runs_after == 1


def test_web_create_event_redirects_and_preserves_event_on_ai_failure(app, client, csrf_client, monkeypatch):
    def _fail_m(_):
        raise RuntimeError("Simulated provider outage")

    _configure_mock_groq_keys(
        app,
        monkeypatch,
        {
            "gsk_auto_m": _fail_m,
            "gsk_auto_w": lambda _: _fake_groq_response(_sample_workhorse_dict()),
            "gsk_auto_d": lambda _: _fake_groq_response(_sample_devils_advocate_dict()),
        },
    )

    _register_and_login(client, csrf_client, email="autostart_web@example.com")
    new_page = client.get("/events/new").get_data(as_text=True)
    form_csrf = extract_csrf_token(new_page)

    post_resp = client.post(
        "/events/new",
        data={
            "csrf_token": form_csrf,
            "title": "Web Auto Fail Safe Event",
            "description": "Event must remain saved if AI later fails.",
            "event_type": "workshop",
            "event_date": "2027-08-12",
            "start_time": "10:00",
            "end_time": "16:00",
            "timezone": "UTC",
            "location": "Pune",
            "guest_count": "60",
            "budget_total": "5000.00",
            "currency": "USD",
        },
        follow_redirects=False,
    )
    assert post_resp.status_code == 302
    location = post_resp.headers["Location"]
    event_id = location.rstrip("/").split("/")[-1]

    final_run = _wait_for_run_terminal(app, event_id)
    assert final_run["status"] == "failed"

    # Event must still exist and detail page must offer Retry Planning
    detail_html = client.get(f"/events/{event_id}").get_data(as_text=True)
    assert "Web Auto Fail Safe Event" in detail_html
    assert "Retry Planning" in detail_html


def test_duplicate_run_reservation_reuses_active_run_and_recovers_stale_worker(app, client, csrf_client, monkeypatch):
    token = _register_and_login(client, csrf_client, email="dedup_auto@example.com")
    # Create event without AI keys first -> manual Generate Event Plan remains available
    create_resp = client.post(
        "/api/v1/events",
        headers={"X-CSRFToken": token},
        json={
            "title": "Legacy Manual Event",
            "description": "Created before AI configured.",
            "event_type": "conference",
            "event_date": "2027-09-01",
            "start_time": "09:00",
            "end_time": "17:00",
            "timezone": "UTC",
            "location": "Delhi",
            "guest_count": 80,
            "budget_total": "9000.00",
            "currency": "USD",
        },
    )
    assert create_resp.status_code == 201
    event_data = create_resp.get_json()["data"]
    assert "ai_run" not in event_data
    event_id = event_data["event"]["id"]

    # Existing event without plan shows manual Generate Event Plan button
    html_no_plan = client.get(f"/events/{event_id}").get_data(as_text=True)
    assert "Generate Event Plan" in html_no_plan

    with app.app_context():
        user_doc = get_mongo_db()["users"].find_one({"email": "dedup_auto@example.com"})
        user_id = uuid.UUID(user_doc["id"])

        # Reserve run #1 -> created=True
        run1, created1 = reserve_event_planning_run(event_id, user_id)
        assert created1 is True
        assert run1.status == "pending"
        assert run1.current_stage == "queued"

        # Duplicate reservation while active -> reuses run1 without creating run2
        run2, created2 = reserve_event_planning_run(event_id, user_id)
        assert created2 is False
        assert run2.id == run1.id
        assert get_mongo_db()["agent_runs"].count_documents({"event_id": event_id}) == 1

        # Active run prevents duplicate manual POST /ai/runs (409)
        dup_post = client.post(
            f"/api/v1/events/{event_id}/ai/runs",
            headers={"X-CSRFToken": token},
            json={},
        )
        assert dup_post.status_code == 409

        # Active run renders Planning in Progress & disabled button
        html_active = client.get(f"/events/{event_id}").get_data(as_text=True)
        assert "Planning in Progress..." in html_active
        assert 'data-latest-run-status="pending"' in html_active

        # Simulate worker interruption: backdate started_at/created_at past lease window
        stale_ts = datetime.now(timezone.utc) - timedelta(hours=2)
        get_mongo_db()["agent_runs"].update_one(
            {"id": str(run1.id)},
            {"$set": {"started_at": stale_ts, "created_at": stale_ts, "status": "running"}},
        )
        recovered = recover_stale_runs_for_event(event_id, user_id)
        assert recovered == 1

        stale_doc = get_mongo_db()["agent_runs"].find_one({"id": str(run1.id)})
        assert stale_doc["status"] == "failed"

        # After stale worker recovery, manual retry succeeds
        _configure_mock_groq_keys(
            app,
            monkeypatch,
            {
                "gsk_auto_m": lambda _: _fake_groq_response(_sample_mastermind_dict()),
                "gsk_auto_w": lambda _: _fake_groq_response(_sample_workhorse_dict()),
                "gsk_auto_d": lambda _: _fake_groq_response(_sample_devils_advocate_dict()),
            },
        )
        retry_resp = client.post(
            f"/api/v1/events/{event_id}/ai/runs",
            headers={"X-CSRFToken": token},
            json={},
        )
        assert retry_resp.status_code == 201
        assert retry_resp.get_json()["data"]["run"]["status"] == "completed"


def test_auto_start_correction_loop_stays_bounded_and_enforces_ownership_csrf(app, client, csrf_client, monkeypatch):
    workhorse_calls = {"n": 0}

    def _always_bad_w(_):
        workhorse_calls["n"] += 1
        return _fake_groq_response(_sample_workhorse_dict())

    def _always_blocker_d(_):
        bad_review = _sample_devils_advocate_dict()
        bad_review["review_status"] = "needs_revision"
        bad_review["identified_issues"] = [
            {
                "code": "BUDGET_CRITICAL",
                "severity": "critical",
                "category": "budget",
                "title": "Critical mismatch",
                "explanation": "Needs correction",
                "recommended_correction": "Adjust budget",
            }
        ]
        return _fake_groq_response(bad_review)

    _configure_mock_groq_keys(
        app,
        monkeypatch,
        {
            "gsk_auto_m": lambda _: _fake_groq_response(_sample_mastermind_dict()),
            "gsk_auto_w": _always_bad_w,
            "gsk_auto_d": _always_blocker_d,
        },
    )

    owner_token = _register_and_login(client, csrf_client, email="bounded_owner@example.com")
    # CSRF check on event creation
    no_csrf = client.post("/api/v1/events", json={"title": "No CSRF"})
    assert no_csrf.status_code == 400

    resp = client.post(
        "/api/v1/events",
        headers={"X-CSRFToken": owner_token},
        json={
            "title": "Bounded Auto Event",
            "description": "Ensure auto-start respects max 3 correction attempts.",
            "event_type": "conference",
            "event_date": "2027-10-10",
            "start_time": "09:00",
            "end_time": "17:00",
            "timezone": "UTC",
            "location": "Hyderabad",
            "guest_count": 100,
            "budget_total": "15000.00",
            "currency": "USD",
        },
    )
    assert resp.status_code == 201
    event_id = resp.get_json()["data"]["event"]["id"]

    final_run = _wait_for_run_terminal(app, event_id, timeout=8.0)
    assert final_run["status"] == "completed"
    # Initial Workhorse + max 3 correction attempts = 4 calls total
    assert workhorse_calls["n"] == 4

    with app.app_context():
        plan_doc = get_mongo_db()["event_plans"].find_one({"event_id": event_id, "is_current": True})
        assert plan_doc["status"] == "needs_review"
        assert plan_doc["ai_verified"] is False

    # Cross-user ownership check on runs endpoint
    other_token = _register_and_login(client, csrf_client, email="other_user_auto@example.com")
    cross_resp = client.get(
        f"/api/v1/events/{event_id}/ai/runs",
        headers={"X-CSRFToken": other_token},
    )
    assert cross_resp.status_code == 404


def test_issue_classification_dedup_suggestions_and_no_improvement_early_stop(app, client, csrf_client, monkeypatch):
    from app.services.planning_checks import classify_actionable_issues, merge_review_issues
    from app.schemas.ai import DevilsAdvocateOutput

    # 1. Duplicate issues and suggestions-only -> deduplicated and zero actionable triggers
    da_suggestions_and_dups = DevilsAdvocateOutput(
        review_status="ready_for_backend_validation",
        backend_validation_required=True,
        overall_assessment="Looks solid; only optional suggestions.",
        identified_issues=[
            {
                "code": "CAP_VERIFY",
                "category": "capacity",
                "severity": "medium",
                "title": "Confirm venue capacity",
                "explanation": "No written venue quote yet.",
                "recommended_correction": "Request written capacity confirmation.",
                "requires_correction": False,
            },
            {
                "code": "CAP_VERIFY",
                "category": "capacity",
                "severity": "medium",
                "title": "Confirm venue capacity",
                "explanation": "Duplicate entry.",
                "recommended_correction": "Request written capacity confirmation.",
                "requires_correction": False,
            },
        ],
        recommended_corrections=[],
        non_blocking_suggestions=["Add welcome signage at entrance."],
        unresolved_assumptions=["Venue capacity unverified."],
    )
    merged = merge_review_issues(
        da_suggestions_and_dups,
        [
            {
                "code": "UNVERIFIED_MARKET_PRICES",
                "category": "budget",
                "severity": "medium",
                "title": "Unverified AI estimates",
                "explanation": "AI estimates only.",
                "recommended_correction": "Collect vendor quotes.",
                "source": "backend_audit",
            }
        ],
    )
    assert len(merged) == 2
    actionable, non_actionable = classify_actionable_issues(merged, da_suggestions_and_dups)
    assert actionable == []
    assert len(non_actionable) == 2

    # 2. Low total budget + catering warning does NOT trigger hopeless correction loop
    low_budget_merged = [
        {
            "code": "LOW_TOTAL_BUDGET_PER_GUEST",
            "category": "budget",
            "severity": "high",
            "title": "Total budget per guest may be insufficient",
            "explanation": "Tight budget.",
            "recommended_correction": "Confirm pricing.",
            "source": "backend_audit",
        },
        {
            "code": "UNREALISTIC_PER_PERSON_CATERING",
            "category": "budget",
            "severity": "high",
            "title": "Per-person catering budget appears unrealistic",
            "explanation": "Below baseline.",
            "recommended_correction": "Verify quotes.",
            "source": "backend_audit",
        },
    ]
    act_low, non_act_low = classify_actionable_issues(low_budget_merged)
    assert act_low == []
    assert len(non_act_low) == 2

    # 3. Genuine critical issue resolved on attempt 1 -> stops after 1 correction attempt
    workhorse_calls = {"n": 0}

    def _w(_):
        workhorse_calls["n"] += 1
        return _fake_groq_response(_clean_workhorse_for_sample_event())

    da_calls = {"n": 0}

    def _d_resolved_after_one(_):
        da_calls["n"] += 1
        if da_calls["n"] == 1:
            bad = _sample_devils_advocate_dict()
            bad["review_status"] = "needs_revision"
            bad["identified_issues"] = [
                {
                    "code": "FIXABLE_BLOCKER",
                    "severity": "critical",
                    "category": "budget",
                    "title": "Fixable blocker",
                    "explanation": "Needs one correction",
                    "recommended_correction": "Fix blocker",
                }
            ]
            return _fake_groq_response(bad)
        return _fake_groq_response(_clean_devils_advocate_for_sample_event())

    _configure_mock_groq_keys(
        app,
        monkeypatch,
        {
            "gsk_auto_m": lambda _: _fake_groq_response(_sample_mastermind_dict()),
            "gsk_auto_w": _w,
            "gsk_auto_d": _d_resolved_after_one,
        },
    )
    token = _register_and_login(client, csrf_client, email="earlystop@example.com")
    resp = client.post(
        "/api/v1/events",
        headers={"X-CSRFToken": token},
        json={
            "title": "Early Stop Event",
            "description": "Tests stopping immediately once resolved.",
            "event_type": "conference",
            "event_date": "2027-11-11",
            "start_time": "09:00",
            "end_time": "17:00",
            "timezone": "UTC",
            "location": "Pune",
            "guest_count": 100,
            "budget_total": "15000.00",
            "currency": "USD",
        },
    )
    assert resp.status_code == 201
    event_id = resp.get_json()["data"]["event"]["id"]
    final_run = _wait_for_run_terminal(app, event_id, timeout=6.0)
    assert final_run["status"] == "completed"
    # Initial Workhorse + 1 correction attempt = 2 calls (no unnecessary 2nd/3rd correction)
    assert workhorse_calls["n"] == 2
    with app.app_context():
        plan_doc = get_mongo_db()["event_plans"].find_one({"event_id": event_id, "is_current": True})
        assert plan_doc["status"] in ("draft", "needs_review")
        assert plan_doc["ai_verified"] is False


def test_active_planning_ui_never_shows_no_event_plan_yet(app, client, csrf_client):
    token = _register_and_login(client, csrf_client, email="ui_active_state@example.com")
    resp = client.post(
        "/api/v1/events",
        headers={"X-CSRFToken": token},
        json={
            "title": "UI Active State Event",
            "description": "Check active planning UI copy.",
            "event_type": "conference",
            "event_date": "2027-11-15",
            "start_time": "09:00",
            "end_time": "17:00",
            "timezone": "UTC",
            "location": "Bengaluru",
            "guest_count": 80,
            "budget_total": "10000.00",
            "currency": "USD",
        },
    )
    assert resp.status_code == 201
    event_id = resp.get_json()["data"]["event"]["id"]
    with app.app_context():
        user_doc = get_mongo_db()["users"].find_one({"email": "ui_active_state@example.com"})
        reserve_event_planning_run(event_id, uuid.UUID(user_doc["id"]))

    html = client.get(f"/events/{event_id}").get_data(as_text=True)
    assert "AI Planning in Progress" in html
    assert "No Event Plan Yet" not in html
    assert "Planning in Progress..." in html


def test_simplified_create_event_form_eight_fields_defaults_and_auto_planning(app, client, csrf_client, monkeypatch):
    import re

    def _wh_inr(_):
        wh = _clean_workhorse_for_sample_event()
        wh["currency"] = "INR"
        return _fake_groq_response(wh)

    _configure_mock_groq_keys(
        app,
        monkeypatch,
        {
            "gsk_auto_m": lambda _: _fake_groq_response(_sample_mastermind_dict()),
            "gsk_auto_w": _wh_inr,
            "gsk_auto_d": lambda _: _fake_groq_response(_clean_devils_advocate_for_sample_event()),
        },
    )

    _register_and_login(client, csrf_client, email="simple_form@example.com")
    create_html = client.get("/events/new").get_data(as_text=True)
    form_csrf = extract_csrf_token(create_html)

    # Confirm ONLY the 8 specified fields appear in the <form> in exact order
    form_match = re.search(
        r"<form\b[^>]*data-simple-event-form[^>]*>.*?</form>",
        create_html,
        flags=re.DOTALL,
    )
    assert form_match is not None
    form_html = form_match.group(0)
    field_names = re.findall(r'name="(?!csrf_token)([a-z_]+)"', form_html)
    assert field_names == [
        "title",
        "event_type",
        "event_date",
        "end_date",
        "location",
        "guest_count",
        "budget_total",
        "description",
    ]
    for removed in ("timezone", "start_time", "end_time", "duration_minutes", "currency"):
        assert f'name="{removed}"' not in form_html

    # 1. End date earlier than start date must be rejected
    bad_dates_resp = client.post(
        "/events/new",
        data={
            "csrf_token": form_csrf,
            "title": "Invalid Dates Event",
            "event_type": "conference",
            "event_date": "2027-12-10",
            "end_date": "2027-12-08",
            "location": "Bengaluru",
            "guest_count": "100",
            "budget_total": "15000.00",
            "description": "",
        },
        follow_redirects=False,
    )
    assert bad_dates_resp.status_code == 200
    assert "End date cannot be earlier than start date." in bad_dates_resp.get_data(as_text=True)

    # 2. Single-day event (optional end_date omitted) defaults to start date and starts AI planning
    single_resp = client.post(
        "/events/new",
        data={
            "csrf_token": form_csrf,
            "title": "Single Day Simple Event",
            "event_type": "conference",
            "event_date": "2027-12-15",
            "end_date": "",
            "location": "Bengaluru",
            "guest_count": "100",
            "budget_total": "15000.00",
            "description": "",
        },
        follow_redirects=False,
    )
    assert single_resp.status_code == 302
    single_id = single_resp.headers["Location"].rstrip("/").split("/")[-1]
    single_run = _wait_for_run_terminal(app, single_id, timeout=6.0)
    assert single_run["status"] == "completed"

    with app.app_context():
        ev = get_mongo_db()["events"].find_one({"id": single_id})
        assert ev is not None
        assert ev["currency"] == "INR"
        assert ev["timezone"] == "UTC"
        assert ev["start_at"].date().isoformat() == "2027-12-15"
        assert ev["end_at"].date().isoformat() == "2027-12-15"

    # 3. Multi-day event succeeds and saves end_date properly
    multi_resp = client.post(
        "/events/new",
        data={
            "csrf_token": form_csrf,
            "title": "Multi Day Simple Event",
            "event_type": "workshop",
            "event_date": "2027-12-20",
            "end_date": "2027-12-22",
            "location": "Pune",
            "guest_count": "50",
            "budget_total": "8000.00",
            "description": "Two-day workshop.",
        },
        follow_redirects=False,
    )
    assert multi_resp.status_code == 302
    multi_id = multi_resp.headers["Location"].rstrip("/").split("/")[-1]
    multi_run = _wait_for_run_terminal(app, multi_id, timeout=6.0)
    assert multi_run["status"] == "completed"

    with app.app_context():
        ev2 = get_mongo_db()["events"].find_one({"id": multi_id})
        assert ev2 is not None
        assert ev2["start_at"].date().isoformat() == "2027-12-20"
        assert ev2["end_at"].date().isoformat() == "2027-12-22"


def test_date_based_planning_window_all_agents_and_currency_compatibility(app, client, csrf_client, monkeypatch):
    import json as json_lib
    from app.ai.prompts import build_event_context_payload
    from app.models.event import Event
    from app.schemas.ai import WorkhorseOutput
    from app.services.planning_checks import evaluate_plan_consistency
    from decimal import Decimal

    uid = uuid.uuid4()

    # 1. Planning windows: 1-day = 1440m, 2-day = 2880m, 3-day = 4320m
    ev_1d = Event(
        id=uuid.uuid4(),
        owner_user_id=uid,
        title="1-Day Event",
        event_type="conference",
        start_at=datetime(2027, 7, 1, 0, 0, tzinfo=timezone.utc),
        end_at=datetime(2027, 7, 1, 23, 59, tzinfo=timezone.utc),
        timezone="UTC",
        location="Bengaluru",
        guest_count=100,
        budget_total=Decimal("100000.00"),
        currency="INR",
    )
    ev_2d = Event(
        id=uuid.uuid4(),
        owner_user_id=uid,
        title="2-Day Event",
        event_type="conference",
        start_at=datetime(2027, 7, 1, 0, 0, tzinfo=timezone.utc),
        end_at=datetime(2027, 7, 2, 23, 59, tzinfo=timezone.utc),
        timezone="UTC",
        location="Bengaluru",
        guest_count=100,
        budget_total=Decimal("200000.00"),
        currency="INR",
    )
    ev_3d = Event(
        id=uuid.uuid4(),
        owner_user_id=uid,
        title="3-Day Event",
        event_type="conference",
        start_at=datetime(2027, 7, 1, 0, 0, tzinfo=timezone.utc),
        end_at=datetime(2027, 7, 3, 23, 59, tzinfo=timezone.utc),
        timezone="UTC",
        location="Bengaluru",
        guest_count=100,
        budget_total=Decimal("300000.00"),
        currency="USD",
    )

    c1 = build_event_context_payload(ev_1d)
    c2 = build_event_context_payload(ev_2d)
    c3 = build_event_context_payload(ev_3d)
    assert (c1["event_days"], c1["planning_window_minutes"]) == (1, 1440)
    assert (c2["event_days"], c2["planning_window_minutes"]) == (2, 2880)
    assert (c3["event_days"], c3["planning_window_minutes"]) == (3, 4320)
    assert c3["currency"] == "USD"  # Existing stored USD event retains USD

    for ctx in (c1, c2, c3):
        serialized = json_lib.dumps(ctx)
        assert "09:00" not in serialized
        assert "17:00" not in serialized
        for forbidden in ("event_id", "status", "timezone", "start_at_utc", "end_at_utc", "local_start", "local_end"):
            assert forbidden not in ctx

    # 2. Multi-day schedule offsets within 2880m pass bounds & setup/teardown checks;
    #    USD event uses USD budget validation rather than INR.
    wh_2d = WorkhorseOutput(
        plan_summary="Two-day schedule across Day 1 and Day 2.",
        currency="INR",
        schedule_items=[
            {"title": "Day 1 Setup", "category": "Setup", "start_offset_minutes": 0, "duration_minutes": 60, "assigned_role": "Ops", "notes": "Load-in"},
            {"title": "Day 1 Keynote", "category": "Program", "start_offset_minutes": 60, "duration_minutes": 180, "assigned_role": "Host", "notes": "Day 1"},
            {"title": "Day 2 Workshop", "category": "Program", "start_offset_minutes": 1500, "duration_minutes": 180, "assigned_role": "Host", "notes": "Day 2"},
            {"title": "Day 2 Teardown", "category": "Teardown", "start_offset_minutes": 1700, "duration_minutes": 45, "assigned_role": "Ops", "notes": "Strike"},
        ],
        budget_allocations=[
            {"category": "Venue", "estimated_amount": 100000.00, "price_source": "ai_estimate", "rationale": "Venue rental fee"},
            {"category": "Catering", "estimated_amount": 100000.00, "price_source": "ai_estimate", "rationale": "Catering meals"},
        ],
        checklist_tasks=[
            {"title": "Confirm venue", "category": "Venue", "priority": "high", "due_days_before_event": 30, "assigned_role": "Lead", "dependencies": []},
        ],
        resource_requirements=[{"name": "AV", "category": "Tech", "quantity": 1, "unit": "set", "notes": ""}],
        planning_assumptions=["Standard AV."],
    )
    issues_2d = evaluate_plan_consistency(ev_2d, wh_2d)
    codes_2d = {i["code"] for i in issues_2d}
    assert "SCHEDULE_EXCEEDS_EVENT_WINDOW" not in codes_2d
    assert "INSUFFICIENT_SETUP_DURATION" not in codes_2d
    assert "INSUFFICIENT_TEARDOWN_DURATION" not in codes_2d
    assert "CURRENCY_MISMATCH" not in codes_2d

    # Stored USD event rejects INR plan with CURRENCY_MISMATCH
    issues_usd = evaluate_plan_consistency(ev_3d, wh_2d)
    assert any(i["code"] == "CURRENCY_MISMATCH" for i in issues_usd)

    # 3. Verify all 3 agents and correction call receive the identical date-based event context
    seen_event_contexts: list[dict] = []

    def _capture_ctx(req_kwargs, payload_dict):
        user_msg = json_lib.loads(req_kwargs["messages"][1]["content"])
        if "event" in user_msg:
            seen_event_contexts.append(user_msg["event"])
        return _fake_groq_response(payload_dict)

    da_calls = {"n": 0}

    def _da_once_then_clean(req_kwargs):
        da_calls["n"] += 1
        if da_calls["n"] == 1:
            bad = _sample_devils_advocate_dict()
            bad["review_status"] = "needs_revision"
            bad["identified_issues"] = [
                {
                    "code": "FIX_ONCE",
                    "severity": "critical",
                    "category": "budget",
                    "title": "Fix once",
                    "explanation": "Trigger 1 correction pass",
                    "recommended_correction": "Adjust allocation to fix",
                }
            ]
            return _capture_ctx(req_kwargs, bad)
        return _capture_ctx(req_kwargs, _clean_devils_advocate_for_sample_event())

    def _clean_wh_inr(kw):
        wh = _clean_workhorse_for_sample_event()
        wh["currency"] = "INR"
        return _capture_ctx(kw, wh)

    _configure_mock_groq_keys(
        app,
        monkeypatch,
        {
            "gsk_auto_m": lambda kw: _capture_ctx(kw, _sample_mastermind_dict()),
            "gsk_auto_w": _clean_wh_inr,
            "gsk_auto_d": _da_once_then_clean,
        },
    )

    _register_and_login(client, csrf_client, email="ctx_all_agents@example.com")
    form_csrf = extract_csrf_token(client.get("/events/new").get_data(as_text=True))
    post_resp = client.post(
        "/events/new",
        data={
            "csrf_token": form_csrf,
            "title": "Date Context Summit",
            "event_type": "conference",
            "event_date": "2027-08-01",
            "end_date": "2027-08-02",
            "location": "Bengaluru",
            "guest_count": "10",
            "budget_total": "15000.00",
            "description": "Two-day conference.",
        },
        follow_redirects=False,
    )
    assert post_resp.status_code == 302
    ev_id = post_resp.headers["Location"].rstrip("/").split("/")[-1]
    final_run = _wait_for_run_terminal(app, ev_id, timeout=6.0)
    assert final_run["status"] == "completed"

    # Mastermind + Workhorse + DA + Correction Workhorse + Correction DA = 5 calls
    assert len(seen_event_contexts) == 5
    for ctx in seen_event_contexts:
        assert ctx["event_days"] == 2
        assert ctx["planning_window_minutes"] == 2880
        assert ctx["currency"] == "INR"
        assert "09:00" not in json_lib.dumps(ctx)
        assert "17:00" not in json_lib.dumps(ctx)
        assert "timezone" not in ctx
