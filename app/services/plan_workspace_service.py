"""Service layer for Schedule, Budget, and Checklist workspace editing (MongoDB)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from pymongo import ReturnDocument

from app.db.mongo import ensure_utc, get_mongo_db
from app.models.ai import EventPlan
from app.models.event import Event
from app.schemas.plan_workspace import (
    BudgetItemPatchInput,
    ChecklistTaskInput,
    ChecklistTaskStatusInput,
    ScheduleItemInput,
    ScheduleReorderInput,
)
from app.services.ai_orchestrator import get_event_plan
from app.services.event_service import get_user_event
from app.services.planning_checks import (
    classify_actionable_issues,
    evaluate_plan_items_consistency,
)


class PlanWorkspaceError(Exception):
    """Base error for plan workspace editing."""


class PlanConflictError(PlanWorkspaceError):
    """Raised when optimistic concurrency check detects a stale plan timestamp."""


class PlanItemNotFoundError(PlanWorkspaceError):
    """Raised when a schedule, budget, or checklist item index is out of range."""


class PlanValidationError(PlanWorkspaceError):
    """Raised when a workspace mutation violates structural rules (e.g. invalid reorder)."""


def _load_owned_plan(
    event_id: str | uuid.UUID,
    plan_id: str | uuid.UUID,
    user_id: uuid.UUID,
    *,
    expected_updated_at: str | None = None,
) -> tuple[Event, EventPlan, datetime]:
    event = get_user_event(str(event_id), user_id)
    plan = get_event_plan(event.id, plan_id, user_id)
    previous_updated_at = plan.updated_at
    if expected_updated_at:
        current_ts = plan.updated_at.isoformat() if plan.updated_at else ""
        if expected_updated_at != current_ts:
            raise PlanConflictError(
                "This plan was updated elsewhere. Refresh to load the latest changes before saving."
            )
    return event, plan, previous_updated_at


def _revalidate_and_persist(
    event: Event,
    plan: EventPlan,
    previous_updated_at: datetime,
) -> EventPlan:
    """Re-run deterministic validation and atomically persist with optimistic concurrency check."""
    schedule_items = list(plan.schedule_items or [])
    budget_items = list(plan.budget_items or [])
    checklist_tasks = list(plan.checklist_tasks or [])

    total_estimated = sum(
        (Decimal(str(item.get("estimated_amount", 0))) for item in budget_items),
        Decimal("0.00"),
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    plan.total_estimated_cost = total_estimated

    preserved_ai_issues = [
        dict(issue)
        for issue in (plan.review_issues or [])
        if str(issue.get("source") or "").lower() != "backend_audit"
    ]
    backend_issues = evaluate_plan_items_consistency(
        event,
        schedule_items=schedule_items,
        budget_items=budget_items,
        checklist_tasks=checklist_tasks,
        currency=plan.currency,
    )

    merged: list[dict[str, Any]] = []
    seen_codes: set[str] = set()
    for issue in preserved_ai_issues:
        code = str(issue.get("code") or "").upper()
        merged.append(issue)
        if code:
            seen_codes.add(code)
    for issue in backend_issues:
        code = str(issue.get("code") or "").upper()
        if code not in seen_codes:
            merged.append(issue)
            seen_codes.add(code)

    plan.review_issues = merged
    actionable, _ = classify_actionable_issues(merged)
    plan.ai_verified = False
    plan.status = "needs_review" if (actionable or len(merged) > 0) else "draft"
    plan.updated_at = ensure_utc(datetime.now(timezone.utc)) or datetime.now(timezone.utc)

    updated_doc = get_mongo_db()["event_plans"].find_one_and_update(
        {"id": str(plan.id), "event_id": str(event.id), "updated_at": previous_updated_at},
        {
            "$set": {
                "schedule_items": plan.schedule_items,
                "budget_items": plan.budget_items,
                "checklist_tasks": plan.checklist_tasks,
                "review_issues": plan.review_issues,
                "total_estimated_cost": f"{plan.total_estimated_cost:.2f}",
                "ai_verified": False,
                "status": plan.status,
                "updated_at": plan.updated_at,
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    if updated_doc is None:
        raise PlanConflictError(
            "This plan was updated elsewhere. Refresh to load the latest changes before saving."
        )
    return EventPlan.from_doc(updated_doc, event=event)


def add_schedule_item(
    event_id: str | uuid.UUID,
    plan_id: str | uuid.UUID,
    user_id: uuid.UUID,
    payload: ScheduleItemInput,
) -> EventPlan:
    event, plan, prev_ts = _load_owned_plan(
        event_id, plan_id, user_id, expected_updated_at=payload.expected_updated_at
    )
    items = list(plan.schedule_items or [])
    items.append(
        {
            "title": payload.title,
            "category": payload.category,
            "start_offset_minutes": payload.start_offset_minutes,
            "duration_minutes": payload.duration_minutes,
            "assigned_role": payload.assigned_role,
            "notes": payload.notes,
        }
    )
    plan.schedule_items = items
    return _revalidate_and_persist(event, plan, prev_ts)


def update_schedule_item(
    event_id: str | uuid.UUID,
    plan_id: str | uuid.UUID,
    item_index: int,
    user_id: uuid.UUID,
    payload: ScheduleItemInput,
) -> EventPlan:
    event, plan, prev_ts = _load_owned_plan(
        event_id, plan_id, user_id, expected_updated_at=payload.expected_updated_at
    )
    items = list(plan.schedule_items or [])
    if item_index < 0 or item_index >= len(items):
        raise PlanItemNotFoundError("Schedule item was not found.")

    items[item_index] = {
        "title": payload.title,
        "category": payload.category,
        "start_offset_minutes": payload.start_offset_minutes,
        "duration_minutes": payload.duration_minutes,
        "assigned_role": payload.assigned_role,
        "notes": payload.notes,
    }
    plan.schedule_items = items
    return _revalidate_and_persist(event, plan, prev_ts)


def delete_schedule_item(
    event_id: str | uuid.UUID,
    plan_id: str | uuid.UUID,
    item_index: int,
    user_id: uuid.UUID,
    *,
    expected_updated_at: str | None = None,
) -> EventPlan:
    event, plan, prev_ts = _load_owned_plan(
        event_id, plan_id, user_id, expected_updated_at=expected_updated_at
    )
    items = list(plan.schedule_items or [])
    if item_index < 0 or item_index >= len(items):
        raise PlanItemNotFoundError("Schedule item was not found.")

    items.pop(item_index)
    plan.schedule_items = items
    return _revalidate_and_persist(event, plan, prev_ts)


def reorder_schedule_items(
    event_id: str | uuid.UUID,
    plan_id: str | uuid.UUID,
    user_id: uuid.UUID,
    payload: ScheduleReorderInput,
) -> EventPlan:
    event, plan, prev_ts = _load_owned_plan(
        event_id, plan_id, user_id, expected_updated_at=payload.expected_updated_at
    )
    items = list(plan.schedule_items or [])
    expected = list(range(len(items)))
    if sorted(payload.ordered_indices) != expected:
        raise PlanValidationError(
            "ordered_indices must be an exact permutation of existing schedule item indices."
        )

    plan.schedule_items = [items[idx] for idx in payload.ordered_indices]
    return _revalidate_and_persist(event, plan, prev_ts)


def update_budget_item(
    event_id: str | uuid.UUID,
    plan_id: str | uuid.UUID,
    item_index: int,
    user_id: uuid.UUID,
    payload: BudgetItemPatchInput,
) -> EventPlan:
    event, plan, prev_ts = _load_owned_plan(
        event_id, plan_id, user_id, expected_updated_at=payload.expected_updated_at
    )
    if payload.currency is not None and payload.currency != event.currency:
        raise PlanValidationError(
            f"Budget item currency '{payload.currency}' must match event currency '{event.currency}'."
        )

    items = list(plan.budget_items or [])
    if item_index < 0 or item_index >= len(items):
        raise PlanItemNotFoundError("Budget item was not found.")

    current = dict(items[item_index])
    if payload.category is not None:
        current["category"] = payload.category
    if payload.rationale is not None:
        current["rationale"] = payload.rationale
    if payload.estimated_amount is not None:
        current["estimated_amount"] = f"{payload.estimated_amount:.2f}"
    if payload.clear_actual_amount:
        current["actual_amount"] = None
    elif payload.actual_amount is not None:
        current["actual_amount"] = f"{payload.actual_amount:.2f}"
    if payload.price_source is not None:
        current["price_source"] = payload.price_source

    items[item_index] = current
    plan.budget_items = items
    return _revalidate_and_persist(event, plan, prev_ts)


def add_checklist_task(
    event_id: str | uuid.UUID,
    plan_id: str | uuid.UUID,
    user_id: uuid.UUID,
    payload: ChecklistTaskInput,
) -> EventPlan:
    event, plan, prev_ts = _load_owned_plan(
        event_id, plan_id, user_id, expected_updated_at=payload.expected_updated_at
    )
    tasks = list(plan.checklist_tasks or [])
    tasks.append(
        {
            "title": payload.title,
            "category": payload.category,
            "priority": payload.priority,
            "due_days_before_event": payload.due_days_before_event,
            "assigned_role": payload.assigned_role,
            "status": payload.status,
            "notes": payload.notes,
            "dependencies": payload.dependencies,
        }
    )
    plan.checklist_tasks = tasks
    return _revalidate_and_persist(event, plan, prev_ts)


def update_checklist_task(
    event_id: str | uuid.UUID,
    plan_id: str | uuid.UUID,
    item_index: int,
    user_id: uuid.UUID,
    payload: ChecklistTaskInput,
) -> EventPlan:
    event, plan, prev_ts = _load_owned_plan(
        event_id, plan_id, user_id, expected_updated_at=payload.expected_updated_at
    )
    tasks = list(plan.checklist_tasks or [])
    if item_index < 0 or item_index >= len(tasks):
        raise PlanItemNotFoundError("Checklist task was not found.")

    tasks[item_index] = {
        "title": payload.title,
        "category": payload.category,
        "priority": payload.priority,
        "due_days_before_event": payload.due_days_before_event,
        "assigned_role": payload.assigned_role,
        "status": payload.status,
        "notes": payload.notes,
        "dependencies": payload.dependencies,
    }
    plan.checklist_tasks = tasks
    return _revalidate_and_persist(event, plan, prev_ts)


def update_checklist_task_status(
    event_id: str | uuid.UUID,
    plan_id: str | uuid.UUID,
    item_index: int,
    user_id: uuid.UUID,
    payload: ChecklistTaskStatusInput,
) -> EventPlan:
    event, plan, prev_ts = _load_owned_plan(
        event_id, plan_id, user_id, expected_updated_at=payload.expected_updated_at
    )
    tasks = list(plan.checklist_tasks or [])
    if item_index < 0 or item_index >= len(tasks):
        raise PlanItemNotFoundError("Checklist task was not found.")

    current = dict(tasks[item_index])
    current["status"] = payload.status
    tasks[item_index] = current
    plan.checklist_tasks = tasks
    return _revalidate_and_persist(event, plan, prev_ts)
