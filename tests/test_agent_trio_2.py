"""Comprehensive regression and feature tests for Agent Trio 2.0 (Phases 1-12)."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace

from tests.test_ai_phase3 import (
    _create_sample_event,
    _fake_groq_response,
    _install_mock_groq_sdk,
    _register_and_login,
    _sample_mastermind_dict,
)
from tests.test_ai_phase4 import _clean_da_dict, _clean_workhorse_dict


def _setup_event_with_plan(app, client, csrf_client, monkeypatch, *, email: str):
    app.config["GROQ_API_KEY"] = ""
    app.config["GROQ_API_KEY_1"] = "gsk_t2_1"
    app.config["GROQ_API_KEY_2"] = "gsk_t2_2"
    app.config["GROQ_API_KEY_3"] = "gsk_t2_3"

    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_t2_1": lambda _: _fake_groq_response(_sample_mastermind_dict()),
            "gsk_t2_2": lambda _: _fake_groq_response(_clean_workhorse_dict()),
            "gsk_t2_3": lambda _: _fake_groq_response(_clean_da_dict()),
        },
    )
    token = _register_and_login(client, csrf_client, email=email)
    event = _create_sample_event(client, token, title="Agent Trio 2.0 Summit")
    run_resp = client.post(
        f"/api/v1/events/{event['id']}/ai/runs",
        headers={"X-CSRFToken": token},
        json={},
    )
    assert run_resp.status_code == 201
    plan = run_resp.get_json()["data"]["plan"]
    return token, event, plan


def test_phase1_intake_metadata_and_phase2_cancel_run(app, client, csrf_client):
    token = _register_and_login(client, csrf_client, email="p1_owner@example.com")
    resp = client.post(
        "/api/v1/events",
        headers={"X-CSRFToken": token},
        json={
            "title": "Gala Intake Test",
            "event_type": "other",
            "custom_event_type": "Charity Auction",
            "event_date": "2027-11-20",
            "location": "Pune",
            "guest_count": 120,
            "budget_total": "250000.00",
            "style_vibe": "Modern minimalist",
            "priorities": ["Catering", "Audio"],
            "special_requirements": ["Wheelchair access"],
        },
    )
    assert resp.status_code == 201
    ev = resp.get_json()["data"]["event"]
    assert ev["style_vibe"] == "Modern minimalist"
    assert ev["priorities"] == ["Catering", "Audio"]
    assert ev["custom_event_type"] == "Charity Auction"
    assert ev["special_requirements"] == ["Wheelchair access"]

    # Reserve a pending run and cancel it
    from app.services.ai_orchestrator import reserve_event_planning_run
    import uuid

    with app.app_context():
        run, _ = reserve_event_planning_run(ev["id"], uuid.UUID(ev["owner_user_id"]))
    cancel_resp = client.post(
        f"/api/v1/events/{ev['id']}/ai/runs/{run.id}/cancel",
        headers={"X-CSRFToken": token},
        json={},
    )
    assert cancel_resp.status_code == 200
    assert cancel_resp.get_json()["data"]["run"]["status"] == "cancelled"


def test_phase3_4_5_schedule_budget_locking_and_checklist_exports(app, client, csrf_client, monkeypatch):
    token, event, plan = _setup_event_with_plan(app, client, csrf_client, monkeypatch, email="p345@example.com")
    eid, pid = event["id"], plan["id"]

    # Schedule impact preview
    imp = client.post(
        f"/api/v1/events/{eid}/plans/{pid}/schedule/impact",
        headers={"X-CSRFToken": token},
        json={"item_index": 0, "start_offset_minutes": 30, "duration_minutes": 180},
    )
    assert imp.status_code == 200
    assert "affected_items" in imp.get_json()["data"]["impact"]

    # Budget category lock + paid/committed + rejection on locked estimate edit
    lock_resp = client.patch(
        f"/api/v1/events/{eid}/plans/{pid}/budget/0",
        headers={"X-CSRFToken": token},
        json={"locked": True, "committed_amount": "500.00", "paid_amount": "250.00"},
    )
    assert lock_resp.status_code == 200
    updated_plan = lock_resp.get_json()["data"]["plan"]
    assert updated_plan["workspace_metrics"]["budget"]["total_committed"] == "500.00"
    assert updated_plan["workspace_metrics"]["budget"]["total_paid"] == "250.00"

    blocked_edit = client.patch(
        f"/api/v1/events/{eid}/plans/{pid}/budget/0",
        headers={"X-CSRFToken": token},
        json={"estimated_amount": "999.00"},
    )
    assert blocked_edit.status_code == 422

    # Checklist: separate done vs approved + delay impact
    st_resp = client.patch(
        f"/api/v1/events/{eid}/plans/{pid}/checklist/0/status",
        headers={"X-CSRFToken": token},
        json={"status": "approved"},
    )
    assert st_resp.status_code == 200
    assert st_resp.get_json()["data"]["plan"]["workspace_metrics"]["checklist"]["approved"] == 1

    delay_resp = client.post(
        f"/api/v1/events/{eid}/plans/{pid}/checklist/0/delay-impact",
        headers={"X-CSRFToken": token},
        json={"delay_days": 5},
    )
    assert delay_resp.status_code == 200

    # Exports (.md, .ics, .csv)
    assert client.get(f"/api/v1/events/{eid}/exports/schedule.md").status_code == 200
    ics_resp = client.get(f"/api/v1/events/{eid}/exports/schedule.ics")
    assert ics_resp.status_code == 200
    assert "BEGIN:VCALENDAR" in ics_resp.get_data(as_text=True)
    assert client.get(f"/api/v1/events/{eid}/exports/budget.csv").status_code == 200
    assert client.get(f"/api/v1/events/{eid}/exports/checklist.csv").status_code == 200
    assert client.get(f"/api/v1/events/{eid}/exports/checklist.ics").status_code == 200


def test_phase6_7_vendor_quote_extraction_decisions_and_brainstorm(app, client, csrf_client, monkeypatch):
    token, event, _ = _setup_event_with_plan(app, client, csrf_client, monkeypatch, email="p67@example.com")
    eid = event["id"]

    # Reject disallowed file extension
    bad_file = client.post(
        f"/api/v1/events/{eid}/vendors/extract-quote",
        headers={"X-CSRFToken": token},
        data={"quote_file": (io.BytesIO(b"binary"), "quote.exe")},
        content_type="multipart/form-data",
    )
    assert bad_file.status_code == 422

    # Mock AI for quote extraction and brainstorming
    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_t2_1": lambda _: _fake_groq_response(
                {
                    "vendor_name": "Royal Caterers",
                    "category": "Catering",
                    "quoted_price": 45000.0,
                    "currency": "INR",
                    "included_services": ["Buffet lunch", "Servers"],
                    "excluded_services": ["Valet"],
                    "cancellation_terms": "50% refund 14 days prior",
                    "additional_fees": "GST extra",
                    "confidence": "high",
                }
            ),
            "gsk_t2_2": lambda _: _fake_groq_response(
                {
                    "category": "themes",
                    "ideas": [
                        {
                            "title": "Interactive Demo Pods",
                            "description": "Set up 3 live product pods near networking lounge.",
                            "estimated_impact": "Higher attendee engagement",
                            "target_section": "schedule",
                        }
                    ],
                    "disclaimer": "AI-generated recommendation.",
                }
            ),
            "gsk_t2_3": lambda _: _fake_groq_response(
                {
                    "category": "themes",
                    "ideas": [
                        {
                            "title": "Interactive Demo Pods",
                            "description": "Set up 3 live product pods near networking lounge.",
                            "estimated_impact": "Higher attendee engagement",
                            "target_section": "schedule",
                        }
                    ],
                    "disclaimer": "AI-generated recommendation.",
                }
            ),
        },
    )

    ext_resp = client.post(
        f"/api/v1/events/{eid}/vendors/extract-quote",
        headers={"X-CSRFToken": token},
        data={"quote_file": (io.BytesIO(b"Royal Caterers quote: 45000 INR for Buffet lunch."), "quote.txt")},
        content_type="multipart/form-data",
    )
    assert ext_resp.status_code == 200
    extracted = ext_resp.get_json()["data"]["extracted_quote"]
    assert extracted["vendor_name"] == "Royal Caterers"
    assert extracted["quote_verified"] is False

    # Create vendor and record accept + verify_quote decisions
    v_resp = client.post(
        f"/api/v1/events/{eid}/vendors",
        headers={"X-CSRFToken": token},
        json={"name": "Royal Caterers", "category": "Catering", "quoted_price": "45000.00", "currency": "INR"},
    )
    assert v_resp.status_code == 201
    vid = v_resp.get_json()["data"]["vendor"]["id"]

    dec_resp = client.post(
        f"/api/v1/events/{eid}/vendors/{vid}/decision",
        headers={"X-CSRFToken": token},
        json={"action": "accept", "note": "Signed proposal"},
    )
    assert dec_resp.status_code == 200
    assert dec_resp.get_json()["data"]["vendor"]["booking_status"] == "confirmed"
    assert len(dec_resp.get_json()["data"]["vendor"]["decision_history"]) == 1

    # Brainstorm
    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            k: (lambda _: _fake_groq_response(
                {
                    "category": "themes",
                    "ideas": [
                        {
                            "title": "Interactive Demo Pods",
                            "description": "Set up 3 live product pods near networking lounge.",
                            "estimated_impact": "Higher attendee engagement",
                            "target_section": "schedule",
                        }
                    ],
                    "disclaimer": "AI-generated recommendation.",
                }
            ))
            for k in ("gsk_t2_1", "gsk_t2_2", "gsk_t2_3")
        },
    )
    bs_resp = client.post(
        f"/api/v1/events/{eid}/assistant/brainstorm",
        headers={"X-CSRFToken": token},
        json={"category": "themes", "count": 1},
    )
    assert bs_resp.status_code == 200
    assert bs_resp.get_json()["data"]["brainstorm"]["ideas"][0]["title"] == "Interactive Demo Pods"


def test_phase8_9_10_readiness_sharing_restore_simulator_and_approvals(app, client, csrf_client, monkeypatch):
    token, event, plan = _setup_event_with_plan(app, client, csrf_client, monkeypatch, email="p8910@example.com")
    eid, pid = event["id"], plan["id"]

    # Decision Room readiness score
    dr = client.get(f"/api/v1/events/{eid}/decision-room").get_json()["data"]["decision_room"]
    assert 0 <= dr["readiness"]["score"] <= 100
    assert dr["readiness"]["verdict"] in ("ready", "needs_attention", "not_ready")

    # Printable report (HTML & JSON)
    assert client.get(f"/events/{eid}/report").status_code == 200
    assert client.get(f"/api/v1/events/{eid}/report").status_code == 200

    # Share link creation, public read-only access (no private email leaked), and revocation
    sh_resp = client.post(
        f"/api/v1/events/{eid}/share",
        headers={"X-CSRFToken": token},
        json={"expires_days": 5},
    )
    assert sh_resp.status_code == 201
    share_url = sh_resp.get_json()["data"]["share"]["share_url"]

    anon = app.test_client()
    pub = anon.get(share_url)
    assert pub.status_code == 200
    assert "p8910@example.com" not in pub.get_data(as_text=True)

    rev = client.delete(f"/api/v1/events/{eid}/share", headers={"X-CSRFToken": token})
    assert rev.status_code == 200
    assert anon.get(share_url).status_code == 404

    # Restore plan version creates v2 without deleting v1
    rest = client.post(f"/api/v1/events/{eid}/plans/{pid}/restore", headers={"X-CSRFToken": token}, json={})
    assert rest.status_code == 201
    assert rest.get_json()["data"]["plan"]["version_number"] == 2

    # Intelligence (risks + cost forecast) & isolated What-If Simulator
    intel = client.get(f"/api/v1/events/{eid}/intelligence")
    assert intel.status_code == 200
    assert intel.get_json()["data"]["forecast"]["label"] == "Estimate — Not Confirmed Final Cost"

    sim = client.post(
        f"/api/v1/events/{eid}/simulate",
        headers={"X-CSRFToken": token},
        json={"guest_count_delta": 50, "budget_delta": "1000.00", "duration_days_delta": 1},
    )
    assert sim.status_code == 200
    assert sim.get_json()["data"]["simulation"]["isolated"] is True
    # Original event guest count must remain unchanged
    ev_after = client.get(f"/api/v1/events/{eid}").get_json()["data"]["event"]
    assert ev_after["guest_count"] == event["guest_count"]

    # Human approval workflow + Dashboard Command Center
    appr = client.post(
        f"/api/v1/events/{eid}/approvals",
        headers={"X-CSRFToken": token},
        json={"action_type": "budget_cap", "summary": "Approved final catering cap"},
    )
    assert appr.status_code == 201
    assert appr.get_json()["data"]["approval"]["summary"] == "Approved final catering cap"

    dash = client.get("/dashboard")
    assert dash.status_code == 200
    assert "Event Command Center" in dash.get_data(as_text=True)


def test_security_idor_csrf_legacy_compat_and_csv_safety(app, client, csrf_client, monkeypatch):
    """Verify cross-user IDOR blocking, CSRF enforcement, legacy doc loading, and CSV formula sanitization."""
    import uuid
    from datetime import datetime, timezone
    from app.models.event import Event
    from app.models.vendor import EventVendor
    from app.services.reporting_service import export_budget_csv

    token_a, event_a, plan_a = _setup_event_with_plan(app, client, csrf_client, monkeypatch, email="sec_a@example.com")
    eid, pid = event_a["id"], plan_a["id"]

    # Create a vendor for event A
    v_resp = client.post(
        f"/api/v1/events/{eid}/vendors",
        headers={"X-CSRFToken": token_a},
        json={"name": "Secure Vendor", "category": "Venue"},
    )
    vid = v_resp.get_json()["data"]["vendor"]["id"]

    # CSRF enforcement on new POST/DELETE endpoints
    assert client.post(f"/api/v1/events/{eid}/share", json={"expires_days": 3}).status_code == 400
    assert client.post(f"/api/v1/events/{eid}/approvals", json={"action_type": "x", "summary": "valid summary"}).status_code == 400
    assert client.post(f"/api/v1/events/{eid}/simulate", json={}).status_code == 400

    # Cross-user IDOR: User B must get 404 on all endpoints for User A's event
    client_b = app.test_client()
    token_b = _register_and_login(
        client_b,
        lambda: client_b.get("/api/v1/auth/csrf").get_json()["data"]["csrf_token"],
        email="sec_b@example.com",
    )
    assert client_b.get(f"/api/v1/events/{eid}/intelligence").status_code == 404
    assert client_b.get(f"/api/v1/events/{eid}/report").status_code == 404
    assert client_b.get(f"/events/{eid}/report").status_code == 404
    assert client_b.get(f"/api/v1/events/{eid}/exports/budget.csv").status_code == 404
    assert client_b.post(f"/api/v1/events/{eid}/share", headers={"X-CSRFToken": token_b}, json={}).status_code == 404
    assert client_b.delete(f"/api/v1/events/{eid}/share", headers={"X-CSRFToken": token_b}).status_code == 404
    assert client_b.post(f"/api/v1/events/{eid}/simulate", headers={"X-CSRFToken": token_b}, json={}).status_code == 404
    assert client_b.post(
        f"/api/v1/events/{eid}/approvals",
        headers={"X-CSRFToken": token_b},
        json={"action_type": "budget", "summary": "Unauthorized approval"},
    ).status_code == 404
    assert client_b.post(
        f"/api/v1/events/{eid}/vendors/{vid}/decision",
        headers={"X-CSRFToken": token_b},
        json={"action": "accept"},
    ).status_code == 404
    assert client_b.post(
        f"/api/v1/events/{eid}/plans/{pid}/restore",
        headers={"X-CSRFToken": token_b},
        json={},
    ).status_code == 404

    # Legacy MongoDB Event & EventVendor docs (without 2.0 fields) load with safe defaults
    legacy_ev = Event.from_doc(
        {
            "id": str(uuid.uuid4()),
            "owner_user_id": str(uuid.uuid4()),
            "title": "Legacy Event",
            "event_type": "conference",
            "start_at": datetime(2027, 5, 1, 9, 0, tzinfo=timezone.utc),
            "end_at": datetime(2027, 5, 1, 17, 0, tzinfo=timezone.utc),
            "location": "Mumbai",
            "guest_count": 50,
            "budget_total": "100000.00",
        }
    )
    assert legacy_ev.style_vibe == ""
    assert legacy_ev.priorities == []

    legacy_vendor = EventVendor.from_doc(
        {
            "id": str(uuid.uuid4()),
            "event_id": str(legacy_ev.id),
            "created_by_user_id": str(legacy_ev.owner_user_id),
            "name": "Legacy Caterer",
            "category": "Catering",
        }
    )
    assert legacy_vendor.quote_verified is False
    assert legacy_vendor.decision_history == []

    # CSV formula injection neutralization
    csv_out = export_budget_csv(
        legacy_ev,
        SimpleNamespace(budget_items=[{"category": "=CMD|'/C calc'!A0", "estimated_amount": "100.00", "rationale": "+SUM(1,2)"}]),
    )
    assert "'=CMD" in csv_out
    assert "'+SUM" in csv_out


def test_ui_intake_form_cancel_button_and_cancelled_stage_guard(app, client, csrf_client, monkeypatch):
    """Verify HTML intake form optional fields, Cancel Run UI markup, and stage cancellation guard."""
    import uuid
    from app.db.mongo import get_mongo_db
    from app.services.ai_orchestrator import cancel_event_agent_run, execute_reserved_run, reserve_event_planning_run

    token = _register_and_login(client, csrf_client, email="ui_comp@example.com")

    # 1. GET /events/new includes optional intake controls without re-introducing removed fields
    form_page = client.get("/events/new")
    assert form_page.status_code == 200
    form_html = form_page.get_data(as_text=True)
    for expected_name in ("style_vibe", "custom_event_type", "priorities", "special_requirements"):
        assert f'name="{expected_name}"' in form_html

    # 2. POST /events/new saves intake metadata cleanly
    app.config["AI_AUTO_START_ON_CREATE"] = False
    post_resp = client.post(
        "/events/new",
        data={
            "csrf_token": token,
            "title": "UI Intake Gala",
            "event_type": "other",
            "custom_event_type": "Award Night",
            "event_date": "2027-12-05",
            "location": "Chennai",
            "guest_count": "150",
            "budget_total": "300000.00",
            "description": "Annual awards evening",
            "style_vibe": "Formal black-tie",
            "priorities": ["Catering", "Audio/AV"],
            "priorities_text": "Stage Lighting",
            "special_requirements": "Wheelchair access, Live stream",
        },
        follow_redirects=False,
    )
    assert post_resp.status_code == 302
    event_id = post_resp.headers["Location"].rstrip("/").split("/")[-1]

    ev_json = client.get(f"/api/v1/events/{event_id}").get_json()["data"]["event"]
    assert ev_json["custom_event_type"] == "Award Night"
    assert ev_json["style_vibe"] == "Formal black-tie"
    assert "Stage Lighting" in ev_json["priorities"]
    assert "Wheelchair access" in ev_json["special_requirements"]

    # 3. Detail page includes Cancel Planning Run button & Intelligence tab
    detail_html = client.get(f"/events/{event_id}").get_data(as_text=True)
    assert 'id="ai-cancel-run-btn"' in detail_html
    assert "data-cancel-url-template=" in detail_html
    assert 'data-studio-tab="intelligence"' in detail_html

    # 4. Cancelled run halts cleanly without saving a plan
    with app.app_context():
        uid = uuid.UUID(ev_json["owner_user_id"])
        run, _ = reserve_event_planning_run(event_id, uid)
        cancel_event_agent_run(event_id, run.id, uid)
        # Re-open run status to pending only? No — verify execute_reserved_run refuses cancelled run
        outcome = execute_reserved_run(run.id, event_id, uid)
        assert outcome is None
        assert get_mongo_db()["event_plans"].count_documents({"event_id": event_id}) == 0


