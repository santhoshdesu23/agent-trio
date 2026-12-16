"""Comprehensive tests for Complete Event Details & Server-Side PDF Export."""

from __future__ import annotations

import re
import zlib

from tests.test_ai_phase3 import (
    _create_sample_event,
    _fake_groq_response,
    _install_mock_groq_sdk,
    _register_and_login,
    _sample_mastermind_dict,
)
from tests.test_ai_phase4 import _clean_da_dict, _clean_workhorse_dict


def _extract_pdf_text(pdf_bytes: bytes) -> str:
    """Decompress ReportLab ASCII85/FlateDecode PDF streams using stdlib to inspect rendered PDF text."""
    import base64

    chunks: list[str] = [pdf_bytes.decode("latin-1", errors="ignore")]
    for match in re.finditer(rb"stream\r?\n(.*?)endstream", pdf_bytes, flags=re.DOTALL):
        raw = match.group(1).strip()
        decoded = raw
        if raw.endswith(b"~>"):
            try:
                decoded = base64.a85decode(raw[:-2])
            except Exception:
                decoded = raw
        try:
            text_stream = zlib.decompress(decoded).decode("latin-1", errors="ignore")
        except Exception:
            text_stream = decoded.decode("latin-1", errors="ignore")
        chunks.append(text_stream)
        literals = re.findall(r"\(([^()\\]*(?:\\.[^()\\]*)*)\)", text_stream)
        if literals:
            chunks.append(" ".join(literals))
            chunks.append("".join(literals))
    return "\n".join(chunks)


def test_complete_pdf_export_full_dossier_security_and_detail_ui(app, client, csrf_client, monkeypatch):
    app.config["GROQ_API_KEY"] = ""
    app.config["GROQ_API_KEY_1"] = "gsk_pdf_1"
    app.config["GROQ_API_KEY_2"] = "gsk_pdf_2"
    app.config["GROQ_API_KEY_3"] = "gsk_pdf_3"

    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_pdf_1": lambda _: _fake_groq_response(_sample_mastermind_dict()),
            "gsk_pdf_2": lambda _: _fake_groq_response(_clean_workhorse_dict()),
            "gsk_pdf_3": lambda _: _fake_groq_response(_clean_da_dict()),
        },
    )

    token_a = _register_and_login(client, csrf_client, email="pdf_owner@example.com")
    ev_resp = client.post(
        "/api/v1/events",
        headers={"X-CSRFToken": token_a},
        json={
            "title": "Annual PDF Summit",
            "event_type": "other",
            "custom_event_type": "Executive Forum",
            "event_date": "2027-12-10",
            "location": "Bengaluru",
            "guest_count": 100,
            "budget_total": "200000.00",
            "style_vibe": "Warm editorial",
            "priorities": ["Catering", "Audio/AV"],
            "special_requirements": ["Wheelchair access"],
        },
    )
    assert ev_resp.status_code == 201
    eid = ev_resp.get_json()["data"]["event"]["id"]

    # Generate AI plan
    run_resp = client.post(f"/api/v1/events/{eid}/ai/runs", headers={"X-CSRFToken": token_a}, json={})
    assert run_resp.status_code == 201

    # Add vendor & approval
    v_resp = client.post(
        f"/api/v1/events/{eid}/vendors",
        headers={"X-CSRFToken": token_a},
        json={"name": "Apex Catering Co", "category": "Catering", "quoted_price": "50000.00", "currency": "INR"},
    )
    assert v_resp.status_code == 201
    vid = v_resp.get_json()["data"]["vendor"]["id"]
    assert client.post(
        f"/api/v1/events/{eid}/vendors/{vid}/decision",
        headers={"X-CSRFToken": token_a},
        json={"action": "verify_quote", "note": "Checked PDF quote"},
    ).status_code == 200

    assert client.post(
        f"/api/v1/events/{eid}/approvals",
        headers={"X-CSRFToken": token_a},
        json={"action_type": "plan_signoff", "summary": "Approved baseline executive forum plan"},
    ).status_code == 201

    # Detail page renders Download Complete Event Report button & full sections
    detail_html = client.get(f"/events/{eid}").get_data(as_text=True)
    assert 'id="download-complete-pdf-btn"' in detail_html
    assert "Download Complete Event Report (PDF)" in detail_html
    assert "Executive Forum" in detail_html
    assert "Warm editorial" in detail_html
    assert "Readiness Assessment" in detail_html

    # Download PDF via /api/v1/... and /api/events/...
    pdf_resp = client.get(f"/api/v1/events/{eid}/exports/report.pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.mimetype == "application/pdf"
    assert "Agent-Trio-Complete-Event-Report-Annual-PDF-Summit-" in pdf_resp.headers.get("Content-Disposition", "")
    assert pdf_resp.data.startswith(b"%PDF-")

    extracted = _extract_pdf_text(pdf_resp.data)
    for expected in (
        "Annual PDF Summit",
        "Table of Contents",
        "Mastermind",
        "Workhorse",
        "Devil's Advocate",
        "Apex Catering Co",
        "Approved baseline executive forum plan",
        "Readiness Assessment",
    ):
        assert expected in extracted

    # Ensure no secrets leak into PDF
    for secret in ("gsk_pdf_1", "gsk_pdf_2", "gsk_pdf_3", "password_hash", "mongodb+srv://"):
        assert secret not in extracted

    # Alias route works
    assert client.get(f"/api/events/{eid}/exports/report.pdf").status_code == 200

    # Nonexistent event -> 404
    assert client.get("/api/v1/events/00000000-0000-0000-0000-000000000000/exports/report.pdf").status_code == 404

    # Cross-user IDOR -> 404
    client_b = app.test_client()
    _register_and_login(
        client_b,
        lambda: client_b.get("/api/v1/auth/csrf").get_json()["data"]["csrf_token"],
        email="pdf_other@example.com",
    )
    assert client_b.get(f"/api/v1/events/{eid}/exports/report.pdf").status_code == 404

    # Unauthenticated -> 401
    anon = app.test_client()
    assert anon.get(f"/api/v1/events/{eid}/exports/report.pdf").status_code == 401


def test_complete_pdf_handles_empty_sections_and_large_tables(app, client, csrf_client):
    from app.services.pdf_report_service import generate_complete_event_pdf

    token = _register_and_login(client, csrf_client, email="pdf_empty@example.com")
    ev = _create_sample_event(client, token, title="Minimal Empty Event")

    # 1. Empty sections (no plan, no vendors, no approvals) -> valid PDF
    empty_pdf = client.get(f"/api/v1/events/{ev['id']}/exports/report.pdf")
    assert empty_pdf.status_code == 200
    assert empty_pdf.data.startswith(b"%PDF-")

    # 2. Large tables & long wrapped text -> valid multi-page PDF without clipping/crashing
    long_text = "Very long planning narrative " * 40
    large_dossier = {
        "event": {**ev, "description": long_text},
        "latest_plan": {
            "version_number": 1,
            "status": "draft",
            "mastermind_output": {"event_analysis": long_text, "planning_strategy": long_text},
            "workhorse_output": {"plan_summary": long_text},
            "devils_advocate_output": {"review_status": "needs_revision", "overall_assessment": long_text},
            "schedule_items": [
                {
                    "title": f"Session {i} -- {long_text[:60]}",
                    "category": "Program",
                    "start_offset_minutes": i * 30,
                    "duration_minutes": 25,
                    "priority": "high",
                    "dependencies": [],
                    "buffer_minutes": 5,
                    "assigned_role": "Host",
                }
                for i in range(35)
            ],
            "budget_items": [
                {"category": f"Category {i}", "estimated_amount": "1000.00", "price_source": "ai_estimate"}
                for i in range(25)
            ],
            "checklist_tasks": [
                {"title": f"Task {i}", "category": "Ops", "status": "todo", "priority": "medium", "due_days_before_event": i + 1, "assigned_role": "Coordinator"}
                for i in range(30)
            ],
            "review_issues": [],
        },
        "plan_versions": [],
        "agent_runs": [],
        "vendors": [],
        "vendor_summary": {},
        "decision_room": {},
        "workspace_metrics": {},
        "readiness": {"score": 75, "verdict": "needs_attention", "reasons": []},
        "risks": [],
        "forecast": {"projected_final_total": "27500.00", "label": "Estimate"},
        "approvals": [],
        "simulations": [],
        "generated_at": "2027-01-01T00:00:00+00:00",
    }
    large_bytes = generate_complete_event_pdf(large_dossier)
    assert large_bytes.startswith(b"%PDF-")
    assert len(large_bytes) > 5000
