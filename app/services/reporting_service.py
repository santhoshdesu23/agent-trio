"""Reporting, Markdown/CSV/ICS exports, and access-controlled sharing (MongoDB)."""

from __future__ import annotations

import csv
import hashlib
import io
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from app.db.mongo import ensure_utc, get_mongo_db
from app.models.ai import EventPlan
from app.models.event import Event
from app.services.ai_orchestrator import get_latest_event_plan
from app.services.event_service import get_user_event
from app.services.planning_checks import compute_readiness_score, compute_workspace_metrics
from app.services.vendor_service import compute_vendor_budget_summary, list_event_vendors


def _ics_escape(text: str) -> str:
    return (
        str(text or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def _fmt_ics_utc(dt: datetime) -> str:
    utc_dt = ensure_utc(dt) or datetime.now(timezone.utc)
    return utc_dt.strftime("%Y%m%dT%H%M%SZ")


def export_schedule_markdown(event: Event, plan: EventPlan | None) -> str:
    """Export event schedule to clean Markdown."""
    lines = [
        f"# {event.title} — Schedule",
        "",
        f"- **Type:** {event.event_type}",
        f"- **Date:** {event.local_start.strftime('%Y-%m-%d')} to {event.local_end.strftime('%Y-%m-%d')} ({event.timezone})",
        f"- **Location:** {event.location}",
        f"- **Guests:** {event.guest_count}",
        "",
        "| Start Offset | Duration | Activity | Category | Owner | Priority |",
        "|---|---|---|---|---|---|",
    ]
    items = list(plan.schedule_items or []) if plan else []
    for item in items:
        offset = int(item.get("start_offset_minutes", 0))
        day_num = (offset // 1440) + 1
        rem_m = offset % 1440
        hh, mm = divmod(rem_m, 60)
        lines.append(
            f"| Day {day_num} +{hh:02d}:{mm:02d} | {int(item.get('duration_minutes', 0))}m | "
            f"{item.get('title', '')} | {item.get('category', '')} | {item.get('assigned_role', '')} | "
            f"{str(item.get('priority', 'medium')).upper()} |"
        )
    return "\n".join(lines) + "\n"


def export_schedule_ics(event: Event, plan: EventPlan | None) -> str:
    """Export event schedule blocks as a valid RFC 5545 .ics calendar."""
    base_start = ensure_utc(event.start_at) or datetime.now(timezone.utc)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Agent Trio//Event Schedule//EN",
        "CALSCALE:GREGORIAN",
    ]
    items = list(plan.schedule_items or []) if plan else []
    for idx, item in enumerate(items):
        offset = max(0, int(item.get("start_offset_minutes", 0)))
        dur = max(5, int(item.get("duration_minutes", 30)))
        dt_start = base_start + timedelta(minutes=offset)
        dt_end = dt_start + timedelta(minutes=dur)
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{event.id}-sched-{idx}@agent-trio",
                f"DTSTAMP:{_fmt_ics_utc(datetime.now(timezone.utc))}",
                f"DTSTART:{_fmt_ics_utc(dt_start)}",
                f"DTEND:{_fmt_ics_utc(dt_end)}",
                f"SUMMARY:{_ics_escape(str(item.get('title') or 'Activity'))}",
                f"LOCATION:{_ics_escape(event.location)}",
                f"DESCRIPTION:{_ics_escape(str(item.get('notes') or item.get('category') or ''))}",
                "END:VEVENT",
            ]
        )
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def _csv_safe(value: Any) -> str:
    """Neutralize spreadsheet formula injection characters (=, +, -, @) in CSV cells."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@"):
        return "'" + text
    return text


def export_budget_csv(event: Event, plan: EventPlan | None) -> str:
    """Export budget line items and provenance to CSV."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["Category", "Currency", "Estimated Amount", "Actual Amount", "Committed Amount", "Paid Amount", "Price Source", "Locked", "Rationale"]
    )
    items = list(plan.budget_items or []) if plan else []
    for item in items:
        writer.writerow(
            [
                _csv_safe(item.get("category", "")),
                _csv_safe(event.currency),
                _csv_safe(item.get("estimated_amount", "0.00")),
                _csv_safe(item.get("actual_amount") if item.get("actual_amount") is not None else ""),
                _csv_safe(item.get("committed_amount") if item.get("committed_amount") is not None else ""),
                _csv_safe(item.get("paid_amount") if item.get("paid_amount") is not None else ""),
                _csv_safe(item.get("price_source", "ai_estimate")),
                "yes" if item.get("locked") else "no",
                _csv_safe(item.get("rationale", "")),
            ]
        )
    return buf.getvalue()


def export_checklist_csv(event: Event, plan: EventPlan | None) -> str:
    """Export checklist tasks with deadlines and status to CSV."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Title", "Category", "Priority", "Status", "Due Days Before Event", "Assigned Role", "Notes"])
    tasks = list(plan.checklist_tasks or []) if plan else []
    for task in tasks:
        writer.writerow(
            [
                _csv_safe(task.get("title", "")),
                _csv_safe(task.get("category", "")),
                _csv_safe(task.get("priority", "medium")),
                _csv_safe(task.get("status", "todo")),
                task.get("due_days_before_event", 0),
                _csv_safe(task.get("assigned_role", "")),
                _csv_safe(task.get("notes", "")),
            ]
        )
    return buf.getvalue()


def export_checklist_ics(event: Event, plan: EventPlan | None) -> str:
    """Export checklist task deadlines as calendar reminder events."""
    base_start = ensure_utc(event.start_at) or datetime.now(timezone.utc)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Agent Trio//Event Checklist//EN",
        "CALSCALE:GREGORIAN",
    ]
    tasks = list(plan.checklist_tasks or []) if plan else []
    for idx, task in enumerate(tasks):
        due_days = max(0, int(task.get("due_days_before_event", 0)))
        due_dt = base_start - timedelta(days=due_days)
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{event.id}-task-{idx}@agent-trio",
                f"DTSTAMP:{_fmt_ics_utc(datetime.now(timezone.utc))}",
                f"DTSTART:{_fmt_ics_utc(due_dt)}",
                f"DTEND:{_fmt_ics_utc(due_dt + timedelta(hours=1))}",
                f"SUMMARY:{_ics_escape('[Task] ' + str(task.get('title') or 'Task'))}",
                f"DESCRIPTION:{_ics_escape('Status: ' + str(task.get('status', 'todo')) + ' | Owner: ' + str(task.get('assigned_role', 'Organizer')))}",
                "END:VEVENT",
            ]
        )
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def build_event_report(event_id: str | uuid.UUID, user_id: uuid.UUID) -> dict[str, Any]:
    """Build a complete printable & JSON event summary report."""
    event = get_user_event(str(event_id), user_id)
    plan = get_latest_event_plan(event.id, user_id)
    vendors = list_event_vendors(event.id, user_id)
    metrics = (
        compute_workspace_metrics(
            event,
            schedule_items=list(plan.schedule_items or []),
            budget_items=list(plan.budget_items or []),
            checklist_tasks=list(plan.checklist_tasks or []),
        )
        if plan is not None
        else None
    )
    readiness = (
        compute_readiness_score(metrics, list(plan.review_issues or []))
        if (plan is not None and metrics is not None)
        else {"score": 0, "verdict": "not_ready", "reasons": ["No plan generated yet."]}
    )
    vendor_summary = compute_vendor_budget_summary(event, vendors, plan)
    return {
        "event": event.to_dict(),
        "plan": plan.to_dict() if plan else None,
        "workspace_metrics": metrics,
        "readiness": readiness,
        "vendor_summary": vendor_summary,
        "vendors": [v.to_dict() for v in vendors],
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def _hash_share_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_share_link(
    event_id: str | uuid.UUID,
    user_id: uuid.UUID,
    *,
    expires_days: int = 7,
) -> dict[str, Any]:
    """Create a server-side access-controlled read-only share token (stored hashed)."""
    event = get_user_event(str(event_id), user_id)
    db = get_mongo_db()
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(days=max(1, min(90, int(expires_days))))
    raw_token = secrets.token_urlsafe(24)
    token_hash = _hash_share_token(raw_token)

    db["event_shares"].update_many(
        {"event_id": str(event.id), "owner_user_id": str(user_id), "revoked": False},
        {"$set": {"revoked": True, "updated_at": now}},
    )
    doc = {
        "id": str(uuid.uuid4()),
        "event_id": str(event.id),
        "owner_user_id": str(user_id),
        "token_hash": token_hash,
        "revoked": False,
        "expires_at": expires_at,
        "created_at": now,
        "updated_at": now,
    }
    db["event_shares"].insert_one(doc)
    return {
        "token": raw_token,
        "event_id": str(event.id),
        "expires_at": expires_at.isoformat(),
    }


def revoke_share_link(event_id: str | uuid.UUID, user_id: uuid.UUID) -> int:
    """Revoke active share links for an owned event."""
    event = get_user_event(str(event_id), user_id)
    res = get_mongo_db()["event_shares"].update_many(
        {"event_id": str(event.id), "owner_user_id": str(user_id), "revoked": False},
        {"$set": {"revoked": True, "updated_at": datetime.now(timezone.utc)}},
    )
    return int(res.modified_count)


def get_shared_event_view(raw_token: str) -> dict[str, Any] | None:
    """Resolve a non-revoked, unexpired share token into a sanitized read-only event view."""
    cleaned = (raw_token or "").strip()
    if not cleaned:
        return None
    db = get_mongo_db()
    share_doc = db["event_shares"].find_one(
        {"token_hash": _hash_share_token(cleaned), "revoked": False}
    )
    if share_doc is None:
        return None
    expires_at = ensure_utc(share_doc.get("expires_at"))
    if expires_at is not None and expires_at < datetime.now(timezone.utc):
        return None

    event_doc = db["events"].find_one({"id": share_doc["event_id"]})
    if event_doc is None:
        return None
    event = Event.from_doc(event_doc)
    plan_doc = db["event_plans"].find_one(
        {"event_id": str(event.id), "is_current": True}
    )
    if plan_doc is None:
        plan_doc = db["event_plans"].find_one(
            {"event_id": str(event.id)}, sort=[("version_number", -1)]
        )
    plan = EventPlan.from_doc(plan_doc, event=event) if plan_doc else None

    return {
        "event": {
            "title": event.title,
            "event_type": event.event_type,
            "event_date": event.local_start.strftime("%Y-%m-%d"),
            "end_date": event.local_end.strftime("%Y-%m-%d"),
            "location": event.location,
            "guest_count": event.guest_count,
            "currency": event.currency,
            "budget_total": f"{event.budget_total:.2f}",
            "description": event.description,
        },
        "plan": {
            "version_number": plan.version_number,
            "status": plan.status,
            "strategy_summary": plan.strategy_summary,
            "schedule_items": list(plan.schedule_items or []),
            "budget_items": list(plan.budget_items or []),
            "checklist_tasks": list(plan.checklist_tasks or []),
        }
        if plan
        else None,
        "expires_at": expires_at.isoformat() if expires_at else None,
    }
