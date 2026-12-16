"""Server-side Complete Event Report PDF generator using ReportLab (Vercel-compatible, in-memory)."""

from __future__ import annotations

import io
import re
import uuid
from datetime import datetime, timezone
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    KeepTogether,
    LongTable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.services.ai_orchestrator import (
    get_latest_event_plan,
    list_event_agent_runs,
    list_event_plans,
)
from app.services.decision_room_service import build_decision_room_payload
from app.services.event_service import get_user_event
from app.services.intelligence_service import (
    analyze_event_risks,
    forecast_final_cost,
    list_event_approvals,
)
from app.services.planning_checks import compute_readiness_score, compute_workspace_metrics
from app.services.vendor_service import compute_vendor_budget_summary, list_event_vendors

_BORDEAUX = colors.HexColor("#6E1B2B")
_BORDEAUX_LIGHT = colors.HexColor("#F8F4F1")
_BORDER = colors.HexColor("#DECFC9")
_TEXT_DARK = colors.HexColor("#221D1C")
_TEXT_MUTED = colors.HexColor("#5C5350")
_ROW_ALT = colors.HexColor("#FAF7F5")

_UNICODE_REPLACEMENTS = {
    "\u20b9": "INR ",
    "\u20ac": "EUR ",
    "\u00a3": "GBP ",
    "\u2014": "--",
    "\u2013": "-",
    "\u2022": "-",
    "\u00b7": "|",
    "\u2192": "->",
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2026": "...",
}


def _safe_text(value: Any, default: str = "Not recorded") -> str:
    if value is None:
        return default
    text = str(value).strip()
    if not text:
        return default
    for src, dst in _UNICODE_REPLACEMENTS.items():
        text = text.replace(src, dst)
    # Replace any remaining non-latin-1 characters safely for ReportLab Helvetica
    text = text.encode("latin-1", errors="replace").decode("latin-1")
    return escape(text)


def sanitize_pdf_filename(title: str, when: datetime | None = None) -> str:
    """Produce a safe download filename for the PDF report."""
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", str(title or "event").strip()).strip("-")
    slug = slug[:60] or "event"
    dt = when or datetime.now(timezone.utc)
    return f"Agent-Trio-Complete-Event-Report-{slug}-{dt.strftime('%Y-%m-%d')}.pdf"


def build_complete_event_dossier(event_id: str | uuid.UUID, user_id: uuid.UUID) -> dict[str, Any]:
    """Assemble authoritative complete event dossier from MongoDB for UI & PDF export."""
    event = get_user_event(str(event_id), user_id)
    latest_plan = get_latest_event_plan(event.id, user_id)
    plan_versions = list_event_plans(event.id, user_id)
    runs = list_event_agent_runs(event.id, user_id)
    vendors = list_event_vendors(event.id, user_id)
    approvals = list_event_approvals(event.id, user_id)

    matching_run = None
    if latest_plan and latest_plan.agent_run_id:
        matching_run = next((r for r in runs if str(r.id) == str(latest_plan.agent_run_id)), None)
    if matching_run is None and runs:
        matching_run = runs[0]

    decision_room = build_decision_room_payload(event, run=matching_run, plan=latest_plan)
    metrics = (
        compute_workspace_metrics(
            event,
            schedule_items=list(latest_plan.schedule_items or []),
            budget_items=list(latest_plan.budget_items or []),
            checklist_tasks=list(latest_plan.checklist_tasks or []),
        )
        if latest_plan is not None
        else None
    )
    readiness = (
        compute_readiness_score(metrics, list(latest_plan.review_issues or []))
        if (latest_plan is not None and metrics is not None)
        else {"score": 0, "verdict": "not_ready", "reasons": ["No event plan generated yet."]}
    )
    risks = analyze_event_risks(event, latest_plan, vendors)
    forecast = forecast_final_cost(event, latest_plan, vendors)
    vendor_summary = compute_vendor_budget_summary(event, vendors, latest_plan)

    return {
        "event": event.to_dict(),
        "latest_plan": latest_plan.to_dict() if latest_plan else None,
        "plan_versions": [p.to_dict(include_outputs=False) for p in plan_versions],
        "agent_runs": [r.to_dict(include_logs=True) for r in runs],
        "vendors": [v.to_dict() for v in vendors],
        "vendor_summary": vendor_summary,
        "decision_room": decision_room,
        "workspace_metrics": metrics,
        "readiness": readiness,
        "risks": risks,
        "forecast": forecast,
        "approvals": approvals,
        "simulations": [],  # Stateless What-If Simulator does not persist scenarios unless applied
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def generate_complete_event_pdf(dossier: dict[str, Any]) -> bytes:
    """Render a multi-page branded Agent Trio PDF report entirely in memory."""
    buf = io.BytesIO()
    ev = dossier.get("event") or {}
    plan = dossier.get("latest_plan")
    dr = dossier.get("decision_room") or {}
    metrics = dossier.get("workspace_metrics") or {}
    readiness = dossier.get("readiness") or {}
    risks = dossier.get("risks") or []
    forecast = dossier.get("forecast") or {}
    vendors = dossier.get("vendors") or []
    vendor_summary = dossier.get("vendor_summary") or {}
    approvals = dossier.get("approvals") or []
    versions = dossier.get("plan_versions") or []
    runs = dossier.get("agent_runs") or []
    generated_at = str(dossier.get("generated_at") or datetime.now(timezone.utc).isoformat())

    event_title_plain = str(ev.get("title") or "Untitled Event")
    currency = str(ev.get("currency") or "INR")

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ATTitle",
        parent=styles["Title"],
        fontName="Helvetica-Bold",
        fontSize=24,
        leading=30,
        textColor=_BORDEAUX,
        spaceAfter=10,
    )
    subtitle_style = ParagraphStyle(
        "ATSubtitle",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=12,
        leading=17,
        textColor=_TEXT_MUTED,
        spaceAfter=18,
    )
    h1_style = ParagraphStyle(
        "ATH1",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=14,
        leading=18,
        textColor=_BORDEAUX,
        spaceBefore=12,
        spaceAfter=6,
        keepWithNext=True,
    )
    h2_style = ParagraphStyle(
        "ATH2",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=11,
        leading=14,
        textColor=_TEXT_DARK,
        spaceBefore=8,
        spaceAfter=4,
        keepWithNext=True,
    )
    body_style = ParagraphStyle(
        "ATBody",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9.5,
        leading=13.5,
        textColor=_TEXT_DARK,
        spaceAfter=4,
    )
    cell_style = ParagraphStyle(
        "ATCell",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8.5,
        leading=11.5,
        textColor=_TEXT_DARK,
    )
    cell_hdr_style = ParagraphStyle(
        "ATCellHdr",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=8.5,
        leading=11.5,
        textColor=colors.white,
    )

    def _p(val: Any, default: str = "Not recorded") -> Paragraph:
        return Paragraph(_safe_text(val, default=default), body_style)

    def _cp(val: Any, default: str = "--") -> Paragraph:
        return Paragraph(_safe_text(val, default=default), cell_style)

    def _hp(val: str) -> Paragraph:
        return Paragraph(_safe_text(val, default=""), cell_hdr_style)

    def _kv_table(rows: list[tuple[str, Any]]) -> Table:
        data = [[_cp(k), _cp(v)] for k, v in rows]
        t = LongTable(data, colWidths=[52 * mm, 120 * mm], repeatRows=0)
        t.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (0, -1), _BORDEAUX_LIGHT),
                    ("ROWBACKGROUNDS", (1, 0), (1, -1), [colors.white, _ROW_ALT]),
                    ("GRID", (0, 0), (-1, -1), 0.4, _BORDER),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        return t

    def _data_table(headers: list[str], rows: list[list[Any]], widths: list[float]) -> LongTable:
        data = [[_hp(h) for h in headers]] + [[_cp(c) for c in r] for r in rows]
        t = LongTable(data, colWidths=widths, repeatRows=1)
        t.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), _BORDEAUX),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, _ROW_ALT]),
                    ("GRID", (0, 0), (-1, -1), 0.4, _BORDER),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 5),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        return t

    def _on_cover(canvas_obj, _doc):
        canvas_obj.saveState()
        canvas_obj.setFillColor(_BORDEAUX)
        canvas_obj.rect(0, A4[1] - 18 * mm, A4[0], 18 * mm, stroke=0, fill=1)
        canvas_obj.setFillColor(colors.white)
        canvas_obj.setFont("Helvetica-Bold", 10)
        canvas_obj.drawString(18 * mm, A4[1] - 11.5 * mm, "AGENT TRIO 2.0  |  COMPLETE EVENT REPORT")
        canvas_obj.restoreState()

    def _on_later(canvas_obj, doc_obj):
        canvas_obj.saveState()
        canvas_obj.setStrokeColor(_BORDER)
        canvas_obj.line(18 * mm, A4[1] - 14 * mm, A4[0] - 18 * mm, A4[1] - 14 * mm)
        canvas_obj.setFont("Helvetica-Bold", 8)
        canvas_obj.setFillColor(_BORDEAUX)
        canvas_obj.drawString(18 * mm, A4[1] - 11.5 * mm, _safe_text(event_title_plain)[:70])
        canvas_obj.setFont("Helvetica", 8)
        canvas_obj.setFillColor(_TEXT_MUTED)
        canvas_obj.drawRightString(A4[0] - 18 * mm, A4[1] - 11.5 * mm, f"Generated {generated_at[:10]}")

        canvas_obj.line(18 * mm, 13 * mm, A4[0] - 18 * mm, 13 * mm)
        canvas_obj.drawString(18 * mm, 8.5 * mm, "Agent Trio 2.0 -- Authoritative Server-Side Event Report")
        canvas_obj.drawRightString(A4[0] - 18 * mm, 8.5 * mm, f"Page {doc_obj.page}")
        canvas_obj.restoreState()

    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=20 * mm,
        bottomMargin=18 * mm,
        title=f"Agent Trio Complete Event Report - {event_title_plain}",
    )

    story: list[Any] = []

    # 1. Cover Page
    story.append(Spacer(1, 24 * mm))
    story.append(Paragraph(_safe_text(event_title_plain), title_style))
    story.append(
        Paragraph(
            _safe_text(
                f"{str(ev.get('event_type') or 'event').replace('_', ' ').title()} | "
                f"{ev.get('event_date', '')} to {ev.get('end_date', '')} ({ev.get('timezone', 'UTC')}) | "
                f"{ev.get('location', '')}"
            ),
            subtitle_style,
        )
    )
    story.append(
        _kv_table(
            [
                ("Event ID", ev.get("id")),
                ("Guests", ev.get("guest_count")),
                ("Budget Cap", f"{currency} {ev.get('budget_total', '0.00')}"),
                ("Event Status", str(ev.get("status") or "draft").replace("_", " ").title()),
                (
                    "Active Plan Version",
                    f"v{plan.get('version_number')} ({str(plan.get('status') or '').replace('_', ' ').title()})"
                    if plan
                    else "No plan generated yet",
                ),
                (
                    "Readiness Assessment",
                    f"{readiness.get('score', 0)}/100 ({str(readiness.get('verdict') or 'not_ready').replace('_', ' ').title()})",
                ),
                ("Report Generated (UTC)", generated_at),
            ]
        )
    )
    story.append(PageBreak())

    # 2. Table of Contents
    story.append(Paragraph("Table of Contents", h1_style))
    toc_items = [
        "1. Cover Page",
        "2. Table of Contents",
        "3. Event Overview",
        "4. Event Requirements & Preferences",
        "5. Mastermind -- Event Strategy",
        "6. Workhorse -- Execution Plan Summary",
        "7. Detailed Schedule",
        "8. Complete Budget Breakdown",
        "9. Tasks & Checklist",
        "10. Devil's Advocate -- Review & Corrections",
        "11. Vendor Intelligence & Quote Analysis",
        "12. Risk Assessment",
        "13. What-If Simulation Results",
        "14. Readiness Assessment",
        "15. Approvals & Decisions",
        "16. Plan Versions & Activity History",
        "17. AI Execution History",
        "18. Final Summary & Unresolved Items",
    ]
    for item in toc_items:
        story.append(_p(item))
    story.append(PageBreak())

    # 3. Event Overview
    story.append(
        KeepTogether(
            [
                Paragraph("3. Event Overview", h1_style),
                _kv_table(
                    [
                        ("Event Name", ev.get("title")),
                        ("Event ID", ev.get("id")),
                        ("Event Type", str(ev.get("event_type") or "").replace("_", " ").title()),
                        ("Custom Event Type", ev.get("custom_event_type") or "None"),
                        ("Dates & Window", f"{ev.get('event_date')} to {ev.get('end_date')} ({ev.get('start_time')} - {ev.get('end_time')})"),
                        ("Timezone", ev.get("timezone") or "UTC"),
                        ("Location / Venue", ev.get("location")),
                        ("Guest Count", ev.get("guest_count")),
                        ("Total Budget", f"{currency} {ev.get('budget_total', '0.00')}"),
                        ("Description", ev.get("description") or "No description provided."),
                        ("Created At (UTC)", ev.get("created_at")),
                        ("Updated At (UTC)", ev.get("updated_at")),
                    ]
                ),
            ]
        )
    )

    # 4. Event Requirements & Preferences
    story.append(Paragraph("4. Event Requirements & Preferences", h1_style))
    story.append(
        _kv_table(
            [
                ("Style / Vibe", ev.get("style_vibe") or "Not specified"),
                ("Priorities", ", ".join(ev.get("priorities") or []) or "Not specified"),
                ("Special Requirements", ", ".join(ev.get("special_requirements") or []) or "Not specified"),
            ]
        )
    )

    # 5. Mastermind -- Event Strategy
    story.append(Paragraph("5. Mastermind -- Event Strategy", h1_style))
    m_out = (plan or {}).get("mastermind_output") or dr.get("mastermind") or {}
    if not m_out:
        story.append(_p("No Mastermind strategy output recorded yet."))
    else:
        story.append(Paragraph("Event Analysis", h2_style))
        story.append(_p(m_out.get("event_analysis")))
        story.append(Paragraph("Planning Strategy", h2_style))
        story.append(_p(m_out.get("planning_strategy")))
        cats = m_out.get("task_categories") or []
        if cats:
            story.append(Paragraph("Task Categories & Priorities", h2_style))
            story.append(
                _data_table(
                    ["Category", "Priority", "Budget Share", "Description"],
                    [[c.get("name"), str(c.get("priority", "")).upper(), f"{c.get('target_budget_share_percent', 0)}%", c.get("description")] for c in cats],
                    [36 * mm, 22 * mm, 24 * mm, 90 * mm],
                )
            )
        deps = m_out.get("dependencies") or []
        if deps:
            story.append(Paragraph("Strategic Dependencies", h2_style))
            story.append(
                _data_table(
                    ["Task", "Depends On", "Reason"],
                    [[d.get("task"), d.get("depends_on"), d.get("reason")] for d in deps],
                    [45 * mm, 45 * mm, 82 * mm],
                )
            )
        if m_out.get("assumptions"):
            story.append(Paragraph("Mastermind Assumptions", h2_style))
            for a in m_out["assumptions"]:
                story.append(_p(f"- {a}"))
        if m_out.get("instructions_for_workhorse"):
            story.append(Paragraph("Handoff Instructions for Workhorse", h2_style))
            for inst in m_out["instructions_for_workhorse"]:
                story.append(_p(f"- {inst}"))

    # 6. Workhorse -- Execution Plan Summary
    story.append(Paragraph("6. Workhorse -- Execution Plan Summary", h1_style))
    w_out = (plan or {}).get("workhorse_output") or dr.get("final_workhorse") or {}
    if not w_out:
        story.append(_p("No Workhorse execution plan recorded yet."))
    else:
        story.append(_p(w_out.get("plan_summary")))
        if w_out.get("planning_assumptions"):
            story.append(Paragraph("Planning Assumptions", h2_style))
            for note in w_out["planning_assumptions"]:
                story.append(_p(f"- {note}"))
        resources = w_out.get("resource_requirements") or []
        if resources:
            story.append(Paragraph("Resource Requirements", h2_style))
            story.append(
                _data_table(
                    ["Resource", "Category", "Quantity", "Notes"],
                    [[r.get("name"), r.get("category"), f"{r.get('quantity', '')} {r.get('unit', '')}", r.get("notes") or "--"] for r in resources],
                    [45 * mm, 35 * mm, 30 * mm, 62 * mm],
                )
            )

    # 7. Detailed Schedule
    story.append(Paragraph("7. Detailed Schedule", h1_style))
    sched_items = (plan or {}).get("schedule_items") or []
    if not sched_items:
        story.append(_p("No schedule items recorded."))
    else:
        sched_rows = []
        for s in sched_items:
            off = int(s.get("start_offset_minutes", 0))
            day_num = (off // 1440) + 1
            hh, mm_rem = divmod(off % 1440, 60)
            sched_rows.append(
                [
                    f"Day {day_num} +{hh:02d}:{mm_rem:02d}",
                    f"{s.get('duration_minutes', 0)}m",
                    s.get("title"),
                    s.get("category"),
                    str(s.get("priority") or "medium").upper(),
                    ", ".join(s.get("dependencies") or []) or "--",
                    f"{s.get('buffer_minutes', 0)}m",
                    s.get("assigned_role"),
                ]
            )
        story.append(
            _data_table(
                ["Start", "Dur", "Activity", "Category", "Priority", "Dependencies", "Buf", "Owner"],
                sched_rows,
                [24 * mm, 12 * mm, 38 * mm, 24 * mm, 16 * mm, 26 * mm, 12 * mm, 20 * mm],
            )
        )
        sched_m = (metrics.get("schedule") or {}) if metrics else {}
        if sched_m.get("conflicts"):
            story.append(Paragraph("Schedule Conflicts Detected", h2_style))
            for c_msg in sched_m["conflicts"]:
                story.append(_p(f"- {c_msg}"))

    # 8. Complete Budget Breakdown
    story.append(Paragraph("8. Complete Budget Breakdown", h1_style))
    budget_items = (plan or {}).get("budget_items") or []
    b_m = (metrics.get("budget") or {}) if metrics else {}
    if b_m:
        story.append(
            _kv_table(
                [
                    ("Event Budget Cap", f"{currency} {b_m.get('event_budget', '0.00')}"),
                    ("Total Estimated (AI/User)", f"{currency} {b_m.get('total_estimated', '0.00')}"),
                    ("Total Actual Spent", f"{currency} {b_m.get('total_actual', '0.00')}"),
                    ("Total Committed / Paid", f"{currency} {b_m.get('total_committed', '0.00')} / {currency} {b_m.get('total_paid', '0.00')}"),
                    ("Remaining vs Estimated", f"{currency} {b_m.get('remaining_estimated', '0.00')}"),
                    ("Cost Per Guest", f"{currency} {b_m.get('cost_per_guest', '0.00')}"),
                    ("Recommended Contingency (10%)", f"{currency} {b_m.get('contingency_recommended', '0.00')}"),
                    ("Unverified AI Estimates", f"{currency} {b_m.get('unverified_estimate_total', '0.00')}"),
                    ("Projected Final Cost Forecast", f"{currency} {forecast.get('projected_final_total', '0.00')} ({forecast.get('label', 'Estimate')})"),
                ]
            )
        )
        story.append(Spacer(1, 3 * mm))
    if not budget_items:
        story.append(_p("No budget categories recorded."))
    else:
        b_rows = [
            [
                b.get("category"),
                f"{currency} {b.get('estimated_amount', '0.00')}",
                f"{currency} {b['actual_amount']}" if b.get("actual_amount") is not None else "--",
                f"{currency} {b['committed_amount']}" if b.get("committed_amount") is not None else "--",
                f"{currency} {b['paid_amount']}" if b.get("paid_amount") is not None else "--",
                "Locked" if b.get("locked") else "Open",
                str(b.get("price_source") or "ai_estimate").replace("_", " ").title(),
            ]
            for b in budget_items
        ]
        story.append(
            _data_table(
                ["Category", "Estimated", "Actual", "Committed", "Paid", "Lock", "Source"],
                b_rows,
                [36 * mm, 24 * mm, 22 * mm, 24 * mm, 22 * mm, 16 * mm, 28 * mm],
            )
        )

    # 9. Tasks & Checklist
    story.append(Paragraph("9. Tasks & Checklist", h1_style))
    tasks = (plan or {}).get("checklist_tasks") or []
    c_m = (metrics.get("checklist") or {}) if metrics else {}
    if c_m:
        story.append(
            _p(
                f"Total: {c_m.get('total', 0)} | Completed: {c_m.get('completed', 0)} ({c_m.get('completion_percent', 0)}%) | "
                f"Verified: {c_m.get('verified', 0)} | Approved: {c_m.get('approved', 0)} | "
                f"Pending: {c_m.get('pending', 0)} | Blocked: {c_m.get('blocked', 0)} | Overdue: {c_m.get('overdue', 0)}"
            )
        )
    if not tasks:
        story.append(_p("No checklist tasks recorded."))
    else:
        t_rows = [
            [
                t.get("title"),
                t.get("category"),
                str(t.get("status") or "todo").replace("_", " ").upper(),
                str(t.get("priority") or "medium").upper(),
                f"{t.get('due_days_before_event', 0)}d before",
                t.get("assigned_role") or "Organizer",
            ]
            for t in tasks
        ]
        story.append(
            _data_table(
                ["Task", "Category", "Status", "Priority", "Deadline", "Owner"],
                t_rows,
                [52 * mm, 28 * mm, 22 * mm, 18 * mm, 24 * mm, 28 * mm],
            )
        )

    # 10. Devil's Advocate -- Review & Corrections
    story.append(Paragraph("10. Devil's Advocate -- Review & Corrections", h1_style))
    d_out = (plan or {}).get("devils_advocate_output") or dr.get("devils_advocate") or {}
    if not d_out:
        story.append(_p("No Devil's Advocate review recorded yet."))
    else:
        story.append(_p(f"Review Status: {str(d_out.get('review_status') or 'needs_revision').replace('_', ' ').title()}"))
        story.append(_p(d_out.get("overall_assessment")))
        issues = (plan or {}).get("review_issues") or d_out.get("identified_issues") or []
        if issues:
            story.append(Paragraph("Identified Issues", h2_style))
            story.append(
                _data_table(
                    ["Title", "Severity", "Category", "Explanation", "Recommended Action"],
                    [[i.get("title"), str(i.get("severity", "")).upper(), i.get("category"), i.get("explanation"), i.get("recommended_correction")] for i in issues],
                    [30 * mm, 18 * mm, 20 * mm, 52 * mm, 52 * mm],
                )
            )
        if d_out.get("non_blocking_suggestions"):
            story.append(Paragraph("Non-Blocking Suggestions", h2_style))
            for s_item in d_out["non_blocking_suggestions"]:
                story.append(_p(f"- {s_item}"))
        if d_out.get("unresolved_assumptions"):
            story.append(Paragraph("Unresolved Assumptions", h2_style))
            for u_item in d_out["unresolved_assumptions"]:
                story.append(_p(f"- {u_item}"))
        corr_tl = dr.get("correction_timeline") or []
        if corr_tl:
            story.append(Paragraph("Correction History", h2_style))
            for step in corr_tl:
                story.append(
                    _p(
                        f"- Attempt {step.get('attempt_number')}: Workhorse={step.get('workhorse_status')}, "
                        f"Reviewer={step.get('devils_advocate_status')}, Resolved={len(step.get('resolved_findings') or [])}, "
                        f"Remaining={len(step.get('remaining_findings') or [])}"
                    )
                )

    # 11. Vendor Intelligence & Quote Analysis
    story.append(Paragraph("11. Vendor Intelligence & Quote Analysis", h1_style))
    if vendor_summary:
        story.append(
            _p(
                f"Confirmed Commitments: {vendor_summary.get('currency', currency)} {vendor_summary.get('confirmed_commitments_total', '0.00')} | "
                f"Pending Quotations: {vendor_summary.get('currency', currency)} {vendor_summary.get('pending_quotations_total', '0.00')}"
            )
        )
    if not vendors:
        story.append(_p("No vendors recorded for this event."))
    else:
        v_rows = [
            [
                v.get("name"),
                v.get("category"),
                f"{v.get('currency', currency)} {v['quoted_price']}" if v.get("quoted_price") is not None else "No quote",
                str(v.get("booking_status") or "").replace("_", " ").title(),
                "Verified" if v.get("quote_verified") else "Unverified",
                " | ".join([x for x in (v.get("contact_person"), v.get("email"), v.get("phone")) if x]) or "--",
                f"{len(v.get('decision_history') or [])} decision(s)",
            ]
            for v in vendors
        ]
        story.append(
            _data_table(
                ["Vendor", "Category", "Quote", "Status", "Verification", "Contact", "Decisions"],
                v_rows,
                [30 * mm, 22 * mm, 24 * mm, 24 * mm, 20 * mm, 32 * mm, 20 * mm],
            )
        )

    # 12. Risk Assessment
    story.append(Paragraph("12. Risk Assessment", h1_style))
    if not risks:
        story.append(_p("No active operational risks detected."))
    else:
        story.append(
            _data_table(
                ["Severity", "Category", "Title", "Detail & Impact"],
                [[str(r.get("severity", "")).upper(), r.get("category"), r.get("title"), r.get("detail")] for r in risks],
                [20 * mm, 24 * mm, 44 * mm, 84 * mm],
            )
        )

    # 13. What-If Simulation Results
    story.append(Paragraph("13. What-If Simulation Results", h1_style))
    sims = dossier.get("simulations") or []
    if not sims:
        story.append(_p("No saved What-If simulation scenarios recorded (simulations run on-demand without altering the saved plan)."))
    else:
        for sim in sims:
            story.append(_p(str(sim)))

    # 14. Readiness Assessment
    story.append(Paragraph("14. Readiness Assessment", h1_style))
    story.append(
        _kv_table(
            [
                ("Readiness Score", f"{readiness.get('score', 0)} / 100"),
                ("Verdict", str(readiness.get("verdict") or "not_ready").replace("_", " ").title()),
                ("Assessment Timestamp (UTC)", generated_at),
                ("Findings / Reasons", "; ".join(readiness.get("reasons") or []) or "All deterministic checks passed."),
            ]
        )
    )

    # 15. Approvals & Decisions
    story.append(Paragraph("15. Approvals & Decisions", h1_style))
    if not approvals:
        story.append(_p("No human approval decisions recorded yet."))
    else:
        story.append(
            _data_table(
                ["Approver", "Action Type", "Summary", "Approved At (UTC)"],
                [[a.get("approved_by_name"), a.get("action_type"), a.get("summary"), a.get("approved_at")] for a in approvals],
                [36 * mm, 30 * mm, 70 * mm, 36 * mm],
            )
        )

    # 16. Plan Versions & Activity History
    story.append(Paragraph("16. Plan Versions & Activity History", h1_style))
    if not versions:
        story.append(_p("No plan versions saved yet."))
    else:
        story.append(
            _data_table(
                ["Version", "Status", "Current", "Estimated Total", "Created At (UTC)"],
                [
                    [
                        f"v{pv.get('version_number')}",
                        str(pv.get("status") or "").replace("_", " ").title(),
                        "Yes" if pv.get("is_current") else "No",
                        f"{pv.get('currency', currency)} {pv.get('total_estimated_cost', '0.00')}",
                        pv.get("created_at"),
                    ]
                    for pv in versions
                ],
                [20 * mm, 34 * mm, 20 * mm, 38 * mm, 60 * mm],
            )
        )

    # 17. AI Execution History
    story.append(Paragraph("17. AI Execution History", h1_style))
    if not runs:
        story.append(_p("No AI execution runs recorded yet."))
    else:
        run_rows = []
        for r in runs:
            run_rows.append(
                [
                    str(r.get("status") or "").upper(),
                    str(r.get("current_stage") or ""),
                    str(r.get("total_tokens") or 0),
                    r.get("created_at"),
                    r.get("completed_at") or "--",
                ]
            )
        story.append(
            _data_table(
                ["Status", "Stage", "Tokens", "Started (UTC)", "Completed (UTC)"],
                run_rows,
                [24 * mm, 28 * mm, 20 * mm, 50 * mm, 50 * mm],
            )
        )
        exec_logs = dr.get("execution_logs") or []
        if exec_logs:
            story.append(Paragraph("Latest Run Stage Logs (Sanitized)", h2_style))
            story.append(
                _data_table(
                    ["Seq", "Agent", "Provider / Model", "Status", "Tokens", "Latency"],
                    [
                        [
                            l.get("execution_sequence"),
                            str(l.get("agent_role") or "").replace("_", " ").title(),
                            f"{l.get('provider') or '--'} / {l.get('model') or '--'}",
                            l.get("status"),
                            l.get("total_tokens") if l.get("total_tokens") is not None else "--",
                            f"{l.get('latency_ms', 0)} ms",
                        ]
                        for l in exec_logs
                    ],
                    [12 * mm, 30 * mm, 56 * mm, 24 * mm, 22 * mm, 28 * mm],
                )
            )

    # 18. Final Summary & Unresolved Items
    story.append(Paragraph("18. Final Summary & Unresolved Items", h1_style))
    fv = dr.get("final_validation") or {}
    story.append(
        _kv_table(
            [
                ("Plan Status", str(fv.get("plan_status") or (plan.get("status") if plan else "not_saved")).replace("_", " ").title()),
                ("AI Verified", "Yes" if fv.get("ai_verified") else "No"),
                ("Human Verification Required", "Yes" if fv.get("human_verification_required", True) else "No"),
                ("Unresolved Blockers", fv.get("unresolved_blockers_count", 0)),
                ("Notice", "AI-generated estimates and recommendations require human verification of vendor quotes and venue capacity before final commitment."),
            ]
        )
    )

    doc.build(story, onFirstPage=_on_cover, onLaterPages=_on_later)
    return buf.getvalue()
