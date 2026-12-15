"""Bounded, provenance-aware event context builder for the AI Assistant."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.models.ai import AgentRun, EventPlan
from app.models.event import Event
from app.models.vendor import EventVendor
from app.services.planning_checks import compute_workspace_metrics
from app.services.vendor_service import compute_vendor_budget_summary

MAX_CONTEXT_ITEMS = 20


def build_assistant_event_context(
    event: Event,
    *,
    plan: EventPlan | None = None,
    vendors: list[EventVendor] | None = None,
    latest_run: AgentRun | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Assemble bounded, non-PII, provenance-tagged event context for the AI Assistant."""
    now = now_utc or datetime.now(timezone.utc)
    vendor_list = list(vendors or [])

    local_start = event.local_start
    local_end = event.local_end

    event_ctx: dict[str, Any] = {
        "title": event.title,
        "event_type": event.event_type,
        "local_start": local_start.isoformat() if local_start else None,
        "local_end": local_end.isoformat() if local_end else None,
        "timezone": event.timezone,
        "duration_minutes": event.duration_minutes,
        "location": event.location,
        "guest_count": event.guest_count,
        "budget_total": str(event.budget_total),
        "currency": event.currency,
        "status": event.status,
        "description": (event.description or "")[:500],
        "provenance": "user_provided",
    }

    if plan is not None:
        schedule_items = list(plan.schedule_items or [])
        budget_items = list(plan.budget_items or [])
        checklist_tasks = list(plan.checklist_tasks or [])
        review_issues = list(plan.review_issues or [])
        metrics = compute_workspace_metrics(
            event,
            schedule_items=schedule_items,
            budget_items=budget_items,
            checklist_tasks=checklist_tasks,
            now_utc=now,
        )

        event_start = event.start_at
        if event_start.tzinfo is None:
            event_start = event_start.replace(tzinfo=timezone.utc)

        schedule_ctx = {
            "total_items": len(schedule_items),
            "has_conflicts": metrics["schedule"]["has_conflicts"],
            "conflicts": metrics["schedule"]["conflicts"][:10],
            "items": [
                {
                    "index": idx,
                    "title": str(item.get("title") or "")[:120],
                    "category": str(item.get("category") or "")[:60],
                    "start_offset_minutes": item.get("start_offset_minutes"),
                    "duration_minutes": item.get("duration_minutes"),
                }
                for idx, item in enumerate(schedule_items[:MAX_CONTEXT_ITEMS])
            ],
        }

        budget_ctx = {
            "event_budget": metrics["budget"]["event_budget"],
            "currency": plan.currency,
            "total_estimated": metrics["budget"]["total_estimated"],
            "total_actual": metrics["budget"]["total_actual"],
            "remaining_estimated": metrics["budget"]["remaining_estimated"],
            "remaining_actual": metrics["budget"]["remaining_actual"],
            "is_actual_over_budget": metrics["budget"]["is_actual_over_budget"],
            "items": [
                {
                    "index": idx,
                    "category": str(item.get("category") or "")[:80],
                    "estimated_amount": str(item.get("estimated_amount", "0.00")),
                    "actual_amount": str(item["actual_amount"]) if item.get("actual_amount") is not None else None,
                    "price_source": str(item.get("price_source") or "ai_estimate"),
                }
                for idx, item in enumerate(budget_items[:MAX_CONTEXT_ITEMS])
            ],
        }

        checklist_ctx = {
            "summary": metrics["checklist"],
            "items": [
                {
                    "index": idx,
                    "title": str(task.get("title") or "")[:120],
                    "status": str(task.get("status") or "todo"),
                    "priority": str(task.get("priority") or "medium"),
                    "due_days_before_event": task.get("due_days_before_event", 0),
                    "is_overdue": bool(
                        str(task.get("status") or "todo") != "done"
                        and (event_start - timedelta(days=max(0, int(task.get("due_days_before_event", 0))))) < now
                    ),
                }
                for idx, task in enumerate(checklist_tasks[:MAX_CONTEXT_ITEMS])
            ],
        }

        run_summary = latest_run.to_dict().get("correction_summary") if latest_run else None
        da_out = plan.devils_advocate_output if isinstance(plan.devils_advocate_output, dict) else {}
        review_ctx = {
            "plan_version": plan.version_number,
            "plan_status": plan.status,
            "ai_verified": bool(plan.ai_verified),
            "devils_advocate_status": da_out.get("review_status"),
            "non_blocking_suggestions": list(da_out.get("non_blocking_suggestions") or [])[:5],
            "correction_attempts_used": run_summary.get("attempts_used", 0) if isinstance(run_summary, dict) else 0,
            "unresolved_issues": [
                {
                    "code": str(i.get("code") or ""),
                    "severity": str(i.get("severity") or ""),
                    "title": str(i.get("title") or "")[:120],
                    "source": str(i.get("source") or ""),
                }
                for i in review_issues[:15]
            ],
        }
    else:
        schedule_ctx = {"total_items": 0, "has_conflicts": False, "conflicts": [], "items": []}
        budget_ctx = {
            "event_budget": str(event.budget_total),
            "currency": event.currency,
            "total_estimated": "0.00",
            "total_actual": "0.00",
            "remaining_estimated": str(event.budget_total),
            "remaining_actual": str(event.budget_total),
            "is_actual_over_budget": False,
            "items": [],
        }
        checklist_ctx = {
            "summary": {"total": 0, "completed": 0, "pending": 0, "blocked": 0, "overdue": 0, "completion_percent": 0},
            "items": [],
        }
        review_ctx = {"plan_version": None, "plan_status": "not_generated", "ai_verified": False, "unresolved_issues": []}

    vendor_budget = compute_vendor_budget_summary(event, vendor_list, plan)
    vendor_ctx = {
        "total_recorded": len(vendor_list),
        "budget_summary": vendor_budget,
        "vendors": [
            {
                "name": v.name[:100],
                "category": v.category[:60],
                "quoted_price": str(v.quoted_price) if v.quoted_price is not None else None,
                "currency": v.currency,
                "booking_status": v.booking_status,
                "budget_category": v.budget_category,
            }
            for v in vendor_list[:MAX_CONTEXT_ITEMS]
        ],
    }

    return {
        "has_generated_plan": plan is not None,
        "has_recorded_vendors": len(vendor_list) > 0,
        "event": event_ctx,
        "schedule": schedule_ctx,
        "budget": budget_ctx,
        "checklist": checklist_ctx,
        "vendors": vendor_ctx,
        "agent_review": review_ctx,
    }
