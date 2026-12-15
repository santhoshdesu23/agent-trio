"""Versioned system prompts and compact structured payload builders for Agent Trio."""

from __future__ import annotations

from typing import Any

from app.models.event import Event
from app.schemas.ai import MastermindOutput, WorkhorseOutput

MASTERMIND_PROMPT_VERSION = "mastermind_v2"
WORKHORSE_PROMPT_VERSION = "workhorse_v3"
DEVILS_ADVOCATE_PROMPT_VERSION = "devils_advocate_v3"

MASTERMIND_SYSTEM_PROMPT = """You are Agent Trio 1 (Mastermind), Senior Event Strategy Architect.
Analyze the event details and return concise, realistic planning strategy as strict JSON matching the schema.

Required fields: event_analysis, planning_strategy, task_categories[{name,priority,description,target_budget_share_percent}], dependencies[{task,depends_on,reason}], assumptions, instructions_for_workhorse.

Rules:
1. Output strict JSON matching the schema only. Keep text concise (1-2 crisp sentences per field).
2. The user supplies event dates (start_date, end_date, event_days, planning_window_minutes = event_days * 1440), NOT clock times. Plan around event_days, identify per-day dependencies/requirements when event_days > 1, and NEVER assume the event starts at 09:00 or ends at 17:00.
3. Break work into 4-5 prioritized task_categories summing to 100% target_budget_share_percent (include Contingency). Explain required vendor categories and why each matters.
4. Flag unrealistic budget-per-guest (using event.currency) or multi-day coordination risks explicitly in assumptions if detected.
5. List up to 4 key dependencies, 3-4 assumptions, and 3-5 instructions_for_workhorse.
6. Never fabricate verified vendor quotes, vendor contacts, or claim mathematical validation."""

WORKHORSE_SYSTEM_PROMPT = """You are Agent Trio 2 (Workhorse), Operations & Execution Planner.
Turn the event context and Mastermind strategy into a concise, complete draft plan as strict JSON matching the schema.

Mandatory schema fields (include EVERY field on EVERY item):
- Top level: plan_summary, currency, schedule_items, budget_allocations, checklist_tasks, resource_requirements, planning_assumptions.
- schedule_items[]: title, category, start_offset_minutes, duration_minutes, assigned_role, notes.
- budget_allocations[]: category, estimated_amount, price_source ("ai_estimate"), rationale.
- checklist_tasks[]: title, category, priority, due_days_before_event, assigned_role, dependencies.
- resource_requirements[]: name, category, quantity, unit, notes.

Rules:
1. Keep prose brief (under 120 chars per note/rationale) so all 7 top-level sections finish cleanly.
2. Date-based schedule_items (4-7 blocks for single-day, distributed across days using 1440-minute day offsets when event.event_days > 1): include dedicated setup (>=15m) and teardown (>=15m), zero overlaps, and keep start_offset_minutes >= 0 and start_offset_minutes + duration_minutes <= event.planning_window_minutes. Do NOT force events into a 480-minute 09:00-17:00 window and do NOT invent clock times.
3. Pre-event checklist_tasks (4-7 items): focus on advance preparation (due_days_before_event >= 1), NOT event-day schedule blocks. Include vendor quotation/confirmation tasks when vendors are pending or missing.
4. Budget: set top-level currency strictly to event.currency and allocate 4-5 categories in event.currency whose estimated_amount values sum EXACTLY to event.budget_total. Every item MUST set price_source strictly to "ai_estimate". Connect vendor needs with relevant budget categories.
5. Never omit title, resource_requirements, or planning_assumptions. Never fabricate vendor contacts or quotes.
6. When previous_workhorse_output and required_corrections are provided, preserve valid existing items, modify only what is needed to fix every required correction, and return a complete schema-valid plan (never a partial patch)."""

DEVILS_ADVOCATE_SYSTEM_PROMPT = """You are Agent Trio 3 (Devil's Advocate), Independent Risk & Quality Reviewer.
Critically audit Mastermind's strategy and Workhorse's draft plan against event constraints and return strict JSON.

Mandatory fields: review_status, backend_validation_required (true), overall_assessment, identified_issues[{code,category,severity,title,explanation,recommended_correction,requires_correction}], recommended_corrections, non_blocking_suggestions, unresolved_assumptions.

Rules:
1. Keep output compact: return the 4-5 most important findings first, keep each explanation concise (<= 25 words), and NEVER repeat the full schedule or budget inside every finding.
2. Date-based schedule coordinate rule: the user provides dates (event.event_days, event.planning_window_minutes = event_days * 1440), NOT clock times. Every schedule item MUST have start_offset_minutes >= 0 and fit inside [0, event.planning_window_minutes]. Setup (>= 15 min) starting at offset 0 and teardown (>= 15 min) within the planning window are valid and expected — NEVER recommend negative offsets, NEVER assume 09:00-17:00, and NEVER flag missing user-selected clock times. For multi-day events (event.event_days > 1), verify schedule coverage across days.
3. Check budget sum vs event.budget_total, currency match vs event.currency, realistic catering/category allocations within the given budget_total, guest capacity, vendor dependencies, schedule overlaps, and setup/teardown >= 15 min.
4. Classify severity accurately: "critical" (math/overlap/window/currency blockers), "high" (missing setup/teardown or major fixable gaps), "medium"/"low" (warnings). Set requires_correction=true ONLY for concrete flaws Workhorse can fix by editing the JSON plan — NEVER for unverified vendor quotes, venue capacity certificates, fixed user budget limits, missing clock times, or minor polish. Put optional polish in non_blocking_suggestions (max 4 short items).
5. Do not fabricate issues when the plan already satisfies budget, window, overlap, and task rules. Set review_status to "needs_revision" ONLY if actionable issues with requires_correction=true exist, else "ready_for_backend_validation".
6. Always set backend_validation_required to true. Never approve unverified costs or capacity."""


def build_vendor_context_summary(event: Event) -> list[dict[str, Any]]:
    """Safely serialize user-entered EventVendor rows for AI context without fabricating data."""
    try:
        raw_vendors = list(getattr(event, "vendors", None) or [])
    except Exception:
        return []
    summary: list[dict[str, Any]] = []
    for v in raw_vendors[:25]:
        summary.append(
            {
                "name": v.name,
                "category": v.category,
                "booking_status": v.booking_status,
                "quoted_price": str(v.quoted_price) if v.quoted_price is not None else None,
                "currency": v.currency,
                "budget_category": v.budget_category,
            }
        )
    return summary


def compute_event_days_and_window(event: Event) -> tuple[str, str, int, int]:
    """Derive date-only (start_date, end_date, event_days, planning_window_minutes) from an Event."""
    local_start = event.local_start
    local_end = event.local_end
    start_date = local_start.date()
    end_date = max(start_date, local_end.date())
    event_days = max(1, (end_date - start_date).days + 1)
    planning_window_minutes = event_days * 1440
    return (
        start_date.isoformat(),
        end_date.isoformat(),
        event_days,
        planning_window_minutes,
    )


def build_event_context_payload(event: Event) -> dict[str, Any]:
    """Serialize an Event model into date-based AI planning context (no internal timestamps/IDs)."""
    start_date_str, end_date_str, event_days, planning_window_minutes = compute_event_days_and_window(event)
    payload: dict[str, Any] = {
        "title": event.title,
        "event_type": event.event_type,
        "description": (event.description or "")[:400],
        "start_date": start_date_str,
        "end_date": end_date_str,
        "event_days": event_days,
        "planning_window_minutes": planning_window_minutes,
        "location": event.location,
        "guest_count": event.guest_count,
        "budget_total": str(event.budget_total),
        "currency": event.currency,
    }
    vendors = build_vendor_context_summary(event)
    if vendors:
        payload["recorded_vendors"] = vendors
    return payload


def build_mastermind_payload(event: Event) -> dict[str, Any]:
    """Build structured input payload for Agent Trio 1 (Mastermind)."""
    return {
        "task": "Analyze event requirements and produce structured strategy for Workhorse.",
        "event": build_event_context_payload(event),
    }


def build_workhorse_payload(
    event: Event,
    mastermind_output: MastermindOutput,
    *,
    correction_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build compact structured input payload for Agent Trio 2 (Workhorse)."""
    compact_strategy = {
        "planning_strategy": mastermind_output.planning_strategy,
        "task_categories": [
            {
                "name": cat.name,
                "priority": cat.priority,
                "target_budget_share_percent": cat.target_budget_share_percent,
            }
            for cat in mastermind_output.task_categories
        ],
        "dependencies": [
            {"task": dep.task, "depends_on": dep.depends_on}
            for dep in mastermind_output.dependencies
        ],
        "assumptions": mastermind_output.assumptions,
        "instructions_for_workhorse": mastermind_output.instructions_for_workhorse,
    }
    payload: dict[str, Any] = {
        "task": "Generate schedule, ai_estimate budget allocations, checklist, and resources from Mastermind strategy.",
        "event": build_event_context_payload(event),
        "mastermind_strategy": compact_strategy,
    }
    if correction_context:
        payload["task"] = (
            "Revise the previous Workhorse plan to resolve the Devil's Advocate and "
            "deterministic backend validation findings. Preserve valid existing items, "
            "change only affected elements where possible, and return a complete schema-valid plan."
        )
        payload["correction_attempt"] = correction_context.get("attempt_number", 1)
        payload["max_correction_attempts"] = correction_context.get("max_attempts", 3)
        payload["previous_workhorse_output"] = correction_context.get("previous_workhorse_output")
        payload["devils_advocate_findings"] = correction_context.get("devils_advocate_findings", [])
        payload["backend_validation_findings"] = correction_context.get("backend_validation_findings", [])
        payload["required_corrections"] = correction_context.get("required_corrections", [])
        payload["preservation_instruction"] = (
            "Preserve all valid existing schedule_items, budget_allocations, checklist_tasks, "
            "and resource_requirements; update only the affected elements and return the full plan."
        )
    return payload


def build_devils_advocate_payload(
    event: Event,
    mastermind_output: MastermindOutput,
    workhorse_output: WorkhorseOutput,
    *,
    correction_attempt: int = 0,
    previous_issues: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build compact structured input payload for Agent Trio 3 (Devil's Advocate)."""
    compact_strategy = {
        "planning_strategy": mastermind_output.planning_strategy,
        "task_categories": [
            {
                "name": cat.name,
                "priority": cat.priority,
                "target_budget_share_percent": cat.target_budget_share_percent,
            }
            for cat in mastermind_output.task_categories
        ],
        "assumptions": mastermind_output.assumptions,
    }
    compact_workhorse = {
        "currency": workhorse_output.currency,
        "estimated_total_sum": str(workhorse_output.compute_total_estimated_cost()),
        "schedule_items": [
            {
                "title": s.title,
                "category": s.category,
                "start_offset_minutes": s.start_offset_minutes,
                "duration_minutes": s.duration_minutes,
            }
            for s in workhorse_output.schedule_items
        ],
        "budget_allocations": [
            {
                "category": b.category,
                "estimated_amount": b.estimated_amount,
                "price_source": b.price_source,
            }
            for b in workhorse_output.budget_allocations
        ],
        "checklist_tasks": [
            {
                "title": t.title,
                "priority": t.priority,
                "due_days_before_event": t.due_days_before_event,
                "dependencies": t.dependencies,
            }
            for t in workhorse_output.checklist_tasks
        ],
        "resource_requirements": [
            {"name": r.name, "quantity": r.quantity, "unit": r.unit}
            for r in workhorse_output.resource_requirements
        ],
        "planning_assumptions": workhorse_output.planning_assumptions,
    }
    payload: dict[str, Any] = {
        "task": "Audit Mastermind strategy and Workhorse draft plan for risks, budget/schedule/capacity gaps, and unverified assumptions.",
        "event": build_event_context_payload(event),
        "mastermind_strategy": compact_strategy,
        "workhorse_plan": compact_workhorse,
    }
    if correction_attempt > 0:
        payload["correction_attempt"] = correction_attempt
        payload["previous_flagged_issues"] = [
            {
                "code": item.get("code"),
                "category": item.get("category"),
                "severity": item.get("severity"),
                "title": item.get("title"),
                "recommended_correction": item.get("recommended_correction"),
            }
            for item in (previous_issues or [])
            if isinstance(item, dict)
        ]
    return payload
