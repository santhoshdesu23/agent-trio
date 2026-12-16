"""Phase 10 Intelligence: Risk Intelligence, What-If Simulator, Command Center, Approvals & Cost Forecast."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from app.db.mongo import ensure_utc, get_mongo_db
from app.models.ai import EventPlan
from app.models.event import Event
from app.models.vendor import EventVendor
from app.services.ai_orchestrator import get_latest_event_plan
from app.services.event_service import get_user_event, list_user_events
from app.services.planning_checks import compute_readiness_score, compute_workspace_metrics
from app.services.vendor_service import list_event_vendors


def _dec(val: Any, default: str = "0.00") -> Decimal:
    try:
        return Decimal(str(val if val not in (None, "") else default)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    except Exception:
        return Decimal(default)


def analyze_event_risks(
    event: Event,
    plan: EventPlan | None,
    vendors: list[EventVendor],
    *,
    now_utc: datetime | None = None,
) -> list[dict[str, Any]]:
    """Deterministically identify and prioritize real event risks without fabricating probabilities."""
    risks: list[dict[str, Any]] = []
    if plan is None:
        risks.append(
            {
                "severity": "high",
                "category": "planning",
                "title": "No event plan generated yet",
                "detail": "Run the three-agent planner to build schedule, budget, and checklist baselines.",
                "target_section": "overview",
            }
        )
        return risks

    metrics = compute_workspace_metrics(
        event,
        schedule_items=list(plan.schedule_items or []),
        budget_items=list(plan.budget_items or []),
        checklist_tasks=list(plan.checklist_tasks or []),
        now_utc=now_utc,
    )
    b = metrics["budget"]
    s = metrics["schedule"]
    c = metrics["checklist"]

    if b.get("is_actual_over_budget") or b.get("is_estimated_over_budget"):
        risks.append(
            {
                "severity": "critical",
                "category": "budget",
                "title": "Budget overrun detected",
                "detail": f"Estimated {event.currency} {b['total_estimated']} / Actual {event.currency} {b['total_actual']} vs cap {event.currency} {b['event_budget']}.",
                "target_section": "budget",
            }
        )
    if s.get("has_conflicts"):
        risks.append(
            {
                "severity": "high",
                "category": "schedule",
                "title": "Schedule overlap or circular dependency",
                "detail": "; ".join(s.get("conflicts") or ["Circular dependency detected."]),
                "target_section": "schedule",
            }
        )
    if c.get("overdue", 0) > 0:
        risks.append(
            {
                "severity": "high",
                "category": "checklist",
                "title": f"{c['overdue']} overdue checklist task(s)",
                "detail": "Tasks past their target lead-time deadline need immediate follow-up.",
                "target_section": "checklist",
            }
        )
    if c.get("blocked", 0) > 0:
        risks.append(
            {
                "severity": "medium",
                "category": "checklist",
                "title": f"{c['blocked']} blocked checklist task(s)",
                "detail": "Blocked tasks may delay downstream preparations.",
                "target_section": "checklist",
            }
        )

    unconfirmed = [v for v in vendors if v.booking_status in ("not_contacted", "contacted", "quotation_received")]
    if unconfirmed:
        risks.append(
            {
                "severity": "medium",
                "category": "vendors",
                "title": f"{len(unconfirmed)} unconfirmed vendor(s)",
                "detail": "Quotes or bookings are still pending confirmation.",
                "target_section": "vendors",
            }
        )
    if _dec(b.get("unverified_estimate_total")) > Decimal("0.00"):
        risks.append(
            {
                "severity": "low",
                "category": "budget",
                "title": "Unverified AI budget estimates remain",
                "detail": f"{event.currency} {b['unverified_estimate_total']} is still based on unverified AI estimates.",
                "target_section": "budget",
            }
        )

    order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    return sorted(risks, key=lambda r: order.get(r["severity"], 9))


def forecast_final_cost(
    event: Event,
    plan: EventPlan | None,
    vendors: list[EventVendor],
) -> dict[str, Any]:
    """Estimate expected final spending from confirmed quotes, paid/actual costs, and remaining estimates."""
    event_budget = _dec(event.budget_total)
    confirmed_vendor_total = Decimal("0.00")
    unconfirmed_vendor_quotes = Decimal("0.00")
    for v in vendors:
        if v.quoted_price is None or v.booking_status == "cancelled":
            continue
        if str(v.currency or event.currency).upper() != str(event.currency).upper():
            continue
        if v.booking_status == "confirmed":
            confirmed_vendor_total += _dec(v.quoted_price)
        else:
            unconfirmed_vendor_quotes += _dec(v.quoted_price)

    paid_total = Decimal("0.00")
    actual_total = Decimal("0.00")
    estimated_total = Decimal("0.00")
    if plan is not None:
        for item in plan.budget_items or []:
            estimated_total += _dec(item.get("estimated_amount"))
            if item.get("actual_amount") not in (None, ""):
                actual_total += _dec(item.get("actual_amount"))
            if item.get("paid_amount") not in (None, ""):
                paid_total += _dec(item.get("paid_amount"))

    baseline = max(estimated_total, actual_total, confirmed_vendor_total)
    contingency = (event_budget * Decimal("0.10")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    projected_final = (baseline + contingency).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    variance = (event_budget - projected_final).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    return {
        "currency": event.currency,
        "event_budget": f"{event_budget:.2f}",
        "confirmed_vendor_total": f"{confirmed_vendor_total:.2f}",
        "unconfirmed_vendor_quotes": f"{unconfirmed_vendor_quotes:.2f}",
        "paid_total": f"{paid_total:.2f}",
        "estimated_total": f"{estimated_total:.2f}",
        "contingency_reserve": f"{contingency:.2f}",
        "projected_final_total": f"{projected_final:.2f}",
        "variance_from_budget": f"{variance:.2f}",
        "over_budget_projected": projected_final > event_budget,
        "label": "Estimate — Not Confirmed Final Cost",
    }


def simulate_what_if(
    event: Event,
    plan: EventPlan | None,
    *,
    guest_count_delta: int = 0,
    budget_delta: Decimal = Decimal("0.00"),
    duration_days_delta: int = 0,
    contingency_percent: int = 10,
) -> dict[str, Any]:
    """Stateless What-If scenario simulation; never mutates the saved Event or EventPlan."""
    orig_guests = max(1, int(event.guest_count))
    sim_guests = max(1, orig_guests + int(guest_count_delta))
    orig_budget = _dec(event.budget_total)
    sim_budget = max(Decimal("1.00"), (orig_budget + _dec(budget_delta)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

    guest_ratio = Decimal(sim_guests) / Decimal(orig_guests)
    base_estimated = _dec(plan.total_estimated_cost) if plan else orig_budget
    # Scale variable costs (70% guest-sensitive, 30% fixed) cleanly with Decimal
    variable_part = base_estimated * Decimal("0.70") * guest_ratio
    fixed_part = base_estimated * Decimal("0.30")
    sim_estimated = (variable_part + fixed_part).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    contingency = (sim_estimated * Decimal(max(0, min(50, int(contingency_percent)))) / Decimal("100")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    sim_total_with_contingency = (sim_estimated + contingency).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    sim_remaining = (sim_budget - sim_total_with_contingency).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    sim_cpg = (sim_budget / Decimal(sim_guests)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    orig_days = max(1, int(event.duration_minutes) // 1440 or 1)
    sim_days = max(1, orig_days + int(duration_days_delta))

    return {
        "isolated": True,
        "currency": event.currency,
        "original": {
            "guest_count": orig_guests,
            "budget_total": f"{orig_budget:.2f}",
            "estimated_cost": f"{base_estimated:.2f}",
            "event_days": orig_days,
        },
        "simulated": {
            "guest_count": sim_guests,
            "budget_total": f"{sim_budget:.2f}",
            "projected_estimated_cost": f"{sim_estimated:.2f}",
            "contingency_reserve": f"{contingency:.2f}",
            "projected_total_with_contingency": f"{sim_total_with_contingency:.2f}",
            "projected_remaining": f"{sim_remaining:.2f}",
            "cost_per_guest": f"{sim_cpg:.2f}",
            "event_days": sim_days,
            "schedule_window_minutes": sim_days * 1440,
            "over_budget": sim_total_with_contingency > sim_budget,
        },
    }


def record_human_approval(
    event_id: str | uuid.UUID,
    user_id: uuid.UUID,
    user_name: str,
    *,
    action_type: str,
    summary: str,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Record an auditable human approval decision in `event_approvals`."""
    event = get_user_event(str(event_id), user_id)
    now = datetime.now(timezone.utc)
    doc = {
        "id": str(uuid.uuid4()),
        "event_id": str(event.id),
        "approved_by_user_id": str(user_id),
        "approved_by_name": str(user_name or "Organizer"),
        "action_type": str(action_type).strip()[:80],
        "summary": str(summary).strip()[:500],
        "metadata": dict(metadata or {}),
        "approved_at": now,
    }
    get_mongo_db()["event_approvals"].insert_one(dict(doc))
    return {
        **doc,
        "approved_at": now.isoformat(),
    }


def list_event_approvals(event_id: str | uuid.UUID, user_id: uuid.UUID) -> list[dict[str, Any]]:
    """List human approval records for an owned event (newest first)."""
    event = get_user_event(str(event_id), user_id)
    cursor = get_mongo_db()["event_approvals"].find({"event_id": str(event.id)}).sort("approved_at", -1)
    results: list[dict[str, Any]] = []
    for doc in cursor:
        dt = ensure_utc(doc.get("approved_at"))
        results.append(
            {
                "id": str(doc["id"]),
                "event_id": str(doc["event_id"]),
                "approved_by_user_id": str(doc["approved_by_user_id"]),
                "approved_by_name": str(doc.get("approved_by_name") or "Organizer"),
                "action_type": str(doc.get("action_type") or ""),
                "summary": str(doc.get("summary") or ""),
                "metadata": dict(doc.get("metadata") or {}),
                "approved_at": dt.isoformat() if dt else None,
            }
        )
    return results


def build_command_center(user_id: uuid.UUID) -> dict[str, Any]:
    """Build operational Command Center metrics across all events owned by user_id."""
    events = list_user_events(user_id)
    overdue_total = 0
    unconfirmed_vendors_total = 0
    critical_risks_total = 0
    readiness_scores: list[int] = []
    urgent_actions: list[dict[str, Any]] = []

    for ev in events[:15]:
        plan = get_latest_event_plan(ev.id, user_id)
        vendors = list_event_vendors(ev.id, user_id)
        risks = analyze_event_risks(ev, plan, vendors)
        unconfirmed_vendors_total += sum(
            1 for v in vendors if v.booking_status in ("not_contacted", "contacted", "quotation_received")
        )
        crit = [r for r in risks if r["severity"] == "critical"]
        critical_risks_total += len(crit)
        if plan is not None:
            metrics = compute_workspace_metrics(
                ev,
                schedule_items=list(plan.schedule_items or []),
                budget_items=list(plan.budget_items or []),
                checklist_tasks=list(plan.checklist_tasks or []),
            )
            overdue_total += int(metrics["checklist"].get("overdue", 0))
            readiness = compute_readiness_score(metrics, list(plan.review_issues or []))
            readiness_scores.append(int(readiness["score"]))
            if crit or metrics["checklist"].get("overdue", 0) > 0:
                urgent_actions.append(
                    {
                        "event_id": str(ev.id),
                        "event_title": ev.title,
                        "readiness_score": readiness["score"],
                        "top_issue": crit[0]["title"] if crit else f"{metrics['checklist']['overdue']} overdue task(s)",
                    }
                )
        else:
            readiness_scores.append(0)
            urgent_actions.append(
                {
                    "event_id": str(ev.id),
                    "event_title": ev.title,
                    "readiness_score": 0,
                    "top_issue": "Plan not generated yet",
                }
            )

    avg_readiness = int(round(sum(readiness_scores) / len(readiness_scores))) if readiness_scores else 0
    return {
        "event_count": len(events),
        "average_readiness": avg_readiness,
        "overdue_tasks": overdue_total,
        "unconfirmed_vendors": unconfirmed_vendors_total,
        "critical_risks": critical_risks_total,
        "urgent_actions": urgent_actions[:5],
    }
