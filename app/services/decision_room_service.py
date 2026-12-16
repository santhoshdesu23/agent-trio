"""Read-only service for Increment 5 Agent Review, AI Decision Room & Version Comparison."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from app.logging_config import redact_sensitive_text
from app.models.ai import AgentLog, AgentRun, EventPlan
from app.models.event import Event
from app.services.planning_checks import (
    classify_actionable_issues,
    compute_readiness_score,
    compute_workspace_metrics,
    diff_review_issues,
)

STATUS_DEFINITIONS: dict[str, str] = {
    "Generating": "Workhorse is drafting or revising the schedule, budget, and checklist.",
    "Reviewing": "Devil's Advocate and deterministic checks are auditing the draft.",
    "Corrected": "Workhorse revised the plan using structured reviewer and audit feedback.",
    "Passed": "No actionable AI or deterministic blockers remain (external facts still require confirmation).",
    "Issues Detected": "Actionable findings were detected; correction or manual review is required.",
    "Needs Review": "Saved draft still has unresolved findings or unverified prices/capacity.",
    "Failed": "Execution stopped due to a provider, timeout, or schema validation error.",
}


def _dec(val: Any) -> Decimal:
    try:
        return Decimal(str(val or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except Exception:
        return Decimal("0.00")


def compare_workhorse_outputs(
    initial: dict[str, Any] | None,
    final: dict[str, Any] | None,
) -> dict[str, Any]:
    """Compare initial vs final Workhorse outputs strictly from actual stored fields."""
    if not initial or not final:
        return {
            "has_comparison": False,
            "schedule_changes": [],
            "budget_changes": [],
            "checklist_changes": [],
            "unchanged_counts": {"schedule": 0, "budget": 0, "checklist": 0},
        }

    # Schedule comparison by title
    init_sched = {str(i.get("title") or "").strip(): i for i in (initial.get("schedule_items") or [])}
    fin_sched = {str(i.get("title") or "").strip(): i for i in (final.get("schedule_items") or [])}
    sched_changes: list[dict[str, Any]] = []
    unchanged_sched = 0

    for title, item in fin_sched.items():
        if title not in init_sched:
            sched_changes.append({"type": "added", "title": title, "detail": f"+{item.get('start_offset_minutes')}m ({item.get('duration_minutes')}m)"})
        else:
            old = init_sched[title]
            if (
                old.get("start_offset_minutes") != item.get("start_offset_minutes")
                or old.get("duration_minutes") != item.get("duration_minutes")
            ):
                sched_changes.append(
                    {
                        "type": "modified",
                        "title": title,
                        "detail": (
                            f"+{old.get('start_offset_minutes')}m/{old.get('duration_minutes')}m → "
                            f"+{item.get('start_offset_minutes')}m/{item.get('duration_minutes')}m"
                        ),
                    }
                )
            else:
                unchanged_sched += 1
    for title in init_sched:
        if title not in fin_sched:
            sched_changes.append({"type": "removed", "title": title, "detail": "Removed in revision"})

    # Budget comparison by category (Decimal)
    init_bud_raw = initial.get("budget_allocations") or initial.get("budget_items") or []
    fin_bud_raw = final.get("budget_allocations") or final.get("budget_items") or []
    init_bud = {str(b.get("category") or "").strip(): b for b in init_bud_raw}
    fin_bud = {str(b.get("category") or "").strip(): b for b in fin_bud_raw}
    budget_changes: list[dict[str, Any]] = []
    unchanged_bud = 0

    for cat, item in fin_bud.items():
        new_amt = _dec(item.get("estimated_amount"))
        if cat not in init_bud:
            budget_changes.append({"type": "added", "category": cat, "detail": f"Added {new_amt:.2f}"})
        else:
            old_amt = _dec(init_bud[cat].get("estimated_amount"))
            if old_amt != new_amt:
                delta = (new_amt - old_amt).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                sign = "+" if delta > 0 else ""
                budget_changes.append(
                    {
                        "type": "modified",
                        "category": cat,
                        "detail": f"{old_amt:.2f} → {new_amt:.2f} ({sign}{delta:.2f})",
                    }
                )
            else:
                unchanged_bud += 1
    for cat in init_bud:
        if cat not in fin_bud:
            budget_changes.append({"type": "removed", "category": cat, "detail": "Removed in revision"})

    # Checklist comparison by title
    init_chk = {str(t.get("title") or "").strip(): t for t in (initial.get("checklist_tasks") or [])}
    fin_chk = {str(t.get("title") or "").strip(): t for t in (final.get("checklist_tasks") or [])}
    checklist_changes: list[dict[str, Any]] = []
    unchanged_chk = 0

    for title, item in fin_chk.items():
        if title not in init_chk:
            checklist_changes.append({"type": "added", "title": title, "detail": f"Due {item.get('due_days_before_event')}d before"})
        else:
            old = init_chk[title]
            if (
                old.get("due_days_before_event") != item.get("due_days_before_event")
                or old.get("priority") != item.get("priority")
            ):
                checklist_changes.append(
                    {
                        "type": "modified",
                        "title": title,
                        "detail": f"{old.get('priority')}/{old.get('due_days_before_event')}d → {item.get('priority')}/{item.get('due_days_before_event')}d",
                    }
                )
            else:
                unchanged_chk += 1
    for title in init_chk:
        if title not in fin_chk:
            checklist_changes.append({"type": "removed", "title": title, "detail": "Removed in revision"})

    return {
        "has_comparison": True,
        "schedule_changes": sched_changes,
        "budget_changes": budget_changes,
        "checklist_changes": checklist_changes,
        "unchanged_counts": {
            "schedule": unchanged_sched,
            "budget": unchanged_bud,
            "checklist": unchanged_chk,
        },
    }


def _sanitize_log_entry(log: AgentLog) -> dict[str, Any]:
    """Return a safe, non-secret summary of an AgentLog for the Decision Room."""
    out = log.output_payload if isinstance(log.output_payload, dict) else {}
    inp = log.input_payload if isinstance(log.input_payload, dict) else {}

    if log.agent_role == "mastermind":
        summary = str(out.get("planning_strategy") or "Strategy generated")[:180]
    elif log.agent_role == "workhorse":
        summary = str(out.get("plan_summary") or "Plan draft generated")[:180]
    else:
        summary = str(out.get("overall_assessment") or "Review completed")[:180]

    if log.status != "success":
        summary = redact_sensitive_text(log.error_detail or "Execution did not complete.")[:180]

    return {
        "id": str(log.id),
        "agent_role": log.agent_role,
        "execution_order": log.execution_order,
        "execution_sequence": log.execution_sequence,
        "correction_attempt": log.correction_attempt,
        "status": log.status,
        "latency_ms": log.latency_ms,
        "prompt_version": log.prompt_version,
        "error_detail": redact_sensitive_text(log.error_detail) if log.error_detail else None,
        "summary": summary,
        "required_corrections_count": len(inp.get("required_corrections") or []),
    }


def build_decision_room_payload(
    event: Event,
    *,
    run: AgentRun | None = None,
    plan: EventPlan | None = None,
) -> dict[str, Any]:
    """Assemble read-only Decision Room, Issue Explorer, and Execution Logs payload."""
    ordered_logs = run._ordered_logs() if run is not None else []
    run_dict = run.to_dict(include_logs=False) if run is not None else None
    correction_summary = run_dict.get("correction_summary") if run_dict else {}

    mastermind_log = next((l for l in ordered_logs if l.agent_role == "mastermind"), None)
    workhorse_logs = [l for l in ordered_logs if l.agent_role == "workhorse"]
    da_logs = [l for l in ordered_logs if l.agent_role == "devils_advocate"]

    initial_wh_out = (
        workhorse_logs[0].output_payload
        if workhorse_logs and isinstance(workhorse_logs[0].output_payload, dict)
        else (plan.workhorse_output if plan is not None else None)
    )
    final_wh_out = (
        workhorse_logs[-1].output_payload
        if workhorse_logs and isinstance(workhorse_logs[-1].output_payload, dict)
        else (plan.workhorse_output if plan is not None else None)
    )

    # Build per-attempt correction timeline
    correction_timeline: list[dict[str, Any]] = []
    for idx, wh_log in enumerate(workhorse_logs):
        attempt = wh_log.correction_attempt
        if attempt == 0:
            continue
        inp = wh_log.input_payload if isinstance(wh_log.input_payload, dict) else {}
        meta = inp.get("_execution_meta") if isinstance(inp.get("_execution_meta"), dict) else {}
        matching_da = next((d for d in da_logs if d.correction_attempt == attempt), None)
        da_meta = (
            matching_da.input_payload.get("_execution_meta")
            if matching_da and isinstance(matching_da.input_payload, dict)
            else {}
        )
        issues_received = list(meta.get("actionable_issues") or [])
        remaining_after = list((da_meta or {}).get("actionable_issues") or [])
        resolved_here, _ = diff_review_issues(issues_received, remaining_after)

        correction_timeline.append(
            {
                "attempt_number": attempt,
                "feedback_summary": meta.get("feedback_summary"),
                "issues_received": issues_received,
                "changes_requested": list(inp.get("required_corrections") or []),
                "workhorse_status": wh_log.status,
                "devils_advocate_status": matching_da.status if matching_da else "skipped",
                "resolved_findings": resolved_here,
                "remaining_findings": remaining_after,
            }
        )

    # Build unified Issue Explorer list (unresolved + resolved + non-blocking suggestions)
    explorer_issues: list[dict[str, Any]] = []
    unresolved_raw = list(plan.review_issues or []) if plan is not None else []
    actionable_unresolved, _ = classify_actionable_issues(unresolved_raw)
    actionable_codes = {str(i.get("code") or "").upper() for i in actionable_unresolved}

    for item in unresolved_raw:
        code = str(item.get("code") or "").upper()
        explorer_issues.append(
            {
                **item,
                "explorer_status": "unresolved",
                "actionable": code in actionable_codes,
            }
        )

    for item in (correction_summary or {}).get("resolved_issues") or []:
        explorer_issues.append(
            {
                **item,
                "explorer_status": "resolved",
                "actionable": True,
            }
        )

    da_out = plan.devils_advocate_output if (plan and isinstance(plan.devils_advocate_output, dict)) else {}
    for suggestion in da_out.get("non_blocking_suggestions") or []:
        explorer_issues.append(
            {
                "code": "SUGGESTION",
                "category": "other",
                "severity": "low",
                "title": "Optional Improvement",
                "explanation": str(suggestion),
                "recommended_correction": str(suggestion),
                "source": "devils_advocate",
                "explorer_status": "suggestion",
                "actionable": False,
            }
        )

    mastermind_out = (
        plan.mastermind_output
        if (plan and isinstance(plan.mastermind_output, dict))
        else (mastermind_log.output_payload if mastermind_log else {})
    )

    readiness = (
        compute_readiness_score(
            compute_workspace_metrics(
                event,
                schedule_items=list(plan.schedule_items or []),
                budget_items=list(plan.budget_items or []),
                checklist_tasks=list(plan.checklist_tasks or []),
            ),
            unresolved_raw,
        )
        if plan is not None
        else {"score": 0, "verdict": "not_ready", "reasons": ["No plan generated yet."]}
    )

    return {
        "event_id": str(event.id),
        "plan_id": str(plan.id) if plan else None,
        "plan_version": plan.version_number if plan else None,
        "run_id": str(run.id) if run else None,
        "status_definitions": STATUS_DEFINITIONS,
        "readiness": readiness,
        "mastermind": mastermind_out or {},
        "initial_workhorse": initial_wh_out or {},
        "final_workhorse": final_wh_out or {},
        "devils_advocate": da_out,
        "correction_timeline": correction_timeline,
        "comparison": compare_workhorse_outputs(initial_wh_out, final_wh_out),
        "issue_explorer": explorer_issues,
        "execution_logs": [_sanitize_log_entry(l) for l in ordered_logs],
        "final_validation": {
            "plan_status": plan.status if plan else "not_saved",
            "ai_verified": bool(plan.ai_verified) if plan else False,
            "human_verification_required": True if (plan is None or not plan.ai_verified or len(unresolved_raw) > 0) else False,
            "unresolved_blockers_count": len(actionable_unresolved),
            "unresolved_total_count": len(unresolved_raw),
            "resolved_count": len((correction_summary or {}).get("resolved_issues") or []),
            "attempts_used": (correction_summary or {}).get("attempts_used", 0),
            "max_attempts": (correction_summary or {}).get("max_attempts", 3),
        },
    }


def compare_plan_versions(
    base_plan: EventPlan,
    target_plan: EventPlan,
) -> dict[str, Any]:
    """Read-only comparison between two historical EventPlan versions."""
    base_cost = _dec(base_plan.total_estimated_cost)
    target_cost = _dec(target_plan.total_estimated_cost)
    cost_delta = (target_cost - base_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    resolved, remaining = diff_review_issues(
        list(base_plan.review_issues or []),
        list(target_plan.review_issues or []),
    )

    return {
        "base_plan": {
            "id": str(base_plan.id),
            "version_number": base_plan.version_number,
            "status": base_plan.status,
            "is_current": base_plan.is_current,
            "total_estimated_cost": f"{base_cost:.2f}",
            "created_at": base_plan.created_at.isoformat() if base_plan.created_at else None,
        },
        "target_plan": {
            "id": str(target_plan.id),
            "version_number": target_plan.version_number,
            "status": target_plan.status,
            "is_current": target_plan.is_current,
            "total_estimated_cost": f"{target_cost:.2f}",
            "created_at": target_plan.created_at.isoformat() if target_plan.created_at else None,
        },
        "cost_delta": f"{cost_delta:.2f}",
        "diff": compare_workhorse_outputs(
            {
                "schedule_items": base_plan.schedule_items,
                "budget_items": base_plan.budget_items,
                "checklist_tasks": base_plan.checklist_tasks,
            },
            {
                "schedule_items": target_plan.schedule_items,
                "budget_items": target_plan.budget_items,
                "checklist_tasks": target_plan.checklist_tasks,
            },
        ),
        "resolved_issues_between_versions": resolved,
        "target_unresolved_issues": remaining,
    }
