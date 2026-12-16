"""AI execution tracking and versioned EventPlan document models for MongoDB."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from app.db.mongo import ensure_utc

AGENT_RUN_STATUSES = ("pending", "running", "completed", "failed", "cancelled")
AGENT_RUN_STAGES = ("queued", "mastermind", "workhorse", "devils_advocate", "saving", "completed", "failed", "cancelled")
AGENT_LOG_ROLES = ("mastermind", "workhorse", "devils_advocate")
AGENT_LOG_STATUSES = ("success", "validation_error", "timeout", "rate_limited", "auth_error", "api_error")
EVENT_PLAN_STATUSES = ("draft", "needs_review", "verified", "approved", "superseded")


@dataclass
class AgentLog:
    """Per-agent execution log stored in `agent_logs` collection."""

    agent_run_id: uuid.UUID
    agent_role: str
    execution_order: int
    api_key_slot: str
    prompt_version: str
    status: str
    input_payload: dict[str, Any]
    output_payload: dict[str, Any] | None = None
    raw_response_excerpt: str | None = None
    error_detail: str | None = None
    latency_ms: int | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        if self.agent_role not in AGENT_LOG_ROLES:
            raise ValueError(f"Invalid agent_role '{self.agent_role}'.")
        if self.status not in AGENT_LOG_STATUSES:
            raise ValueError(f"Invalid log status '{self.status}'.")
        if not (1 <= int(self.execution_order) <= 3):
            raise ValueError("execution_order must be between 1 and 3.")

    @property
    def correction_attempt(self) -> int:
        if isinstance(self.input_payload, dict):
            meta = self.input_payload.get("_execution_meta")
            if isinstance(meta, dict) and meta.get("correction_attempt") is not None:
                return int(meta["correction_attempt"])
            if self.input_payload.get("correction_attempt") is not None:
                return int(self.input_payload["correction_attempt"])
        return 0

    @property
    def execution_sequence(self) -> int:
        if isinstance(self.input_payload, dict):
            meta = self.input_payload.get("_execution_meta")
            if isinstance(meta, dict) and meta.get("execution_sequence") is not None:
                return int(meta["execution_sequence"])
        return int(self.execution_order or 1)

    def to_doc(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "agent_run_id": str(self.agent_run_id),
            "agent_role": self.agent_role,
            "execution_order": int(self.execution_order),
            "execution_sequence": self.execution_sequence,
            "correction_attempt": self.correction_attempt,
            "api_key_slot": self.api_key_slot,
            "prompt_version": self.prompt_version,
            "status": self.status,
            "input_payload": self.input_payload,
            "output_payload": self.output_payload,
            "raw_response_excerpt": self.raw_response_excerpt,
            "error_detail": self.error_detail,
            "latency_ms": self.latency_ms,
            "prompt_tokens": int(self.prompt_tokens) if self.prompt_tokens is not None else None,
            "completion_tokens": int(self.completion_tokens) if self.completion_tokens is not None else None,
            "total_tokens": int(self.total_tokens) if self.total_tokens is not None else None,
            "created_at": ensure_utc(self.created_at),
        }

    @classmethod
    def from_doc(cls, doc: dict[str, Any]) -> "AgentLog":
        return cls(
            id=uuid.UUID(str(doc["id"])),
            agent_run_id=uuid.UUID(str(doc["agent_run_id"])),
            agent_role=str(doc["agent_role"]),
            execution_order=int(doc["execution_order"]),
            api_key_slot=str(doc["api_key_slot"]),
            prompt_version=str(doc["prompt_version"]),
            status=str(doc["status"]),
            input_payload=dict(doc.get("input_payload") or {}),
            output_payload=doc.get("output_payload"),
            raw_response_excerpt=doc.get("raw_response_excerpt"),
            error_detail=doc.get("error_detail"),
            latency_ms=doc.get("latency_ms"),
            prompt_tokens=(int(doc["prompt_tokens"]) if doc.get("prompt_tokens") is not None else None),
            completion_tokens=(int(doc["completion_tokens"]) if doc.get("completion_tokens") is not None else None),
            total_tokens=(int(doc["total_tokens"]) if doc.get("total_tokens") is not None else None),
            created_at=ensure_utc(doc.get("created_at")) or datetime.now(timezone.utc),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "id": str(self.id),
            "agent_run_id": str(self.agent_run_id),
            "agent_role": self.agent_role,
            "execution_order": self.execution_order,
            "execution_sequence": self.execution_sequence,
            "correction_attempt": self.correction_attempt,
            "api_key_slot": self.api_key_slot,
            "prompt_version": self.prompt_version,
            "status": self.status,
            "input_payload": self.input_payload,
            "output_payload": self.output_payload,
            "raw_response_excerpt": self.raw_response_excerpt,
            "error_detail": self.error_detail,
            "latency_ms": self.latency_ms,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


@dataclass
class AgentRun:
    """Represents one three-agent AI planning execution stored in `agent_runs`."""

    event_id: uuid.UUID
    triggered_by_user_id: uuid.UUID
    ai_model: str
    status: str = "pending"
    current_stage: str = "queued"
    ai_provider: str = "gemini"
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    logs: list[AgentLog] = field(default_factory=list, repr=False)
    plan: "EventPlan | None" = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self.status not in AGENT_RUN_STATUSES:
            raise ValueError(f"Invalid run status '{self.status}'.")
        if self.current_stage not in AGENT_RUN_STAGES:
            raise ValueError(f"Invalid current_stage '{self.current_stage}'.")

    def _ordered_logs(self) -> list[AgentLog]:
        epoch = datetime.min.replace(tzinfo=timezone.utc)
        return sorted(
            list(self.logs or []),
            key=lambda item: (
                item.execution_sequence,
                item.created_at if item.created_at is not None else epoch,
                item.execution_order,
            ),
        )

    def _build_correction_summary(self, ordered_logs: list[AgentLog]) -> dict[str, object]:
        max_attempts = 3
        attempts_used = 0
        latest_feedback: str | None = None
        last_actionable: list[dict[str, object]] = []
        stage_statuses: dict[str, str] = {
            "mastermind": "ready",
            "workhorse": "ready",
            "devils_advocate": "ready",
        }

        for log in ordered_logs:
            attempt = log.correction_attempt
            if attempt > attempts_used:
                attempts_used = attempt

            meta = (
                log.input_payload.get("_execution_meta")
                if isinstance(log.input_payload, dict)
                else None
            )
            if isinstance(meta, dict):
                if meta.get("max_correction_attempts") is not None:
                    max_attempts = int(meta["max_correction_attempts"])
                if meta.get("feedback_summary"):
                    latest_feedback = str(meta["feedback_summary"])
                if isinstance(meta.get("actionable_issues"), list):
                    last_actionable = list(meta["actionable_issues"])
                if meta.get("final_actionable_issues") is not None:
                    last_actionable = list(meta["final_actionable_issues"])

            if log.agent_role == "mastermind":
                stage_statuses["mastermind"] = "completed" if log.status == "success" else "failed"
            elif log.agent_role == "workhorse":
                if log.status != "success":
                    stage_statuses["workhorse"] = "failed"
                elif attempt > 0:
                    stage_statuses["workhorse"] = "corrected"
                else:
                    stage_statuses["workhorse"] = "completed"
            elif log.agent_role == "devils_advocate":
                if log.status != "success":
                    stage_statuses["devils_advocate"] = "failed"
                else:
                    out = log.output_payload if isinstance(log.output_payload, dict) else {}
                    rev_status = str(out.get("review_status") or "")
                    has_actionable_in_meta = bool(
                        isinstance(meta, dict) and meta.get("has_actionable_issues")
                    )
                    if has_actionable_in_meta or rev_status == "needs_revision":
                        stage_statuses["devils_advocate"] = "issues_detected"
                    else:
                        stage_statuses["devils_advocate"] = "passed"

        plan_issues = list(self.plan.review_issues or []) if self.plan else []
        if self.plan is not None:
            from app.services.planning_checks import classify_actionable_issues

            final_actionable, _ = classify_actionable_issues(plan_issues)
            unresolved_issues = plan_issues
        else:
            final_actionable = last_actionable
            unresolved_issues = last_actionable

        final_codes = {str(i.get("code") or "").upper() for i in unresolved_issues}
        seen_resolved: set[str] = set()
        resolved_issues: list[dict[str, object]] = []
        for log in ordered_logs:
            meta = (
                log.input_payload.get("_execution_meta")
                if isinstance(log.input_payload, dict)
                else None
            )
            if not isinstance(meta, dict):
                continue
            for item in meta.get("actionable_issues") or []:
                code = str(item.get("code") or "").upper()
                if code and code not in final_codes and code not in seen_resolved:
                    seen_resolved.add(code)
                    resolved_issues.append(item)

        if self.status == "failed":
            workflow_outcome = "failed"
        elif self.status != "completed":
            workflow_outcome = "in_progress"
        elif attempts_used == 0 and not final_actionable:
            workflow_outcome = "clean_first_pass"
        elif not final_actionable:
            workflow_outcome = "corrected"
        else:
            workflow_outcome = "needs_review_after_limit"

        if self.status == "completed" and not final_actionable and stage_statuses["devils_advocate"] == "issues_detected":
            stage_statuses["devils_advocate"] = "passed"

        return {
            "attempts_used": attempts_used,
            "max_attempts": max_attempts,
            "latest_feedback": latest_feedback,
            "resolved_issues": resolved_issues,
            "unresolved_issues": unresolved_issues,
            "unresolved_actionable_count": len(final_actionable),
            "workflow_outcome": workflow_outcome,
            "stage_statuses": stage_statuses,
        }

    def to_doc(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "event_id": str(self.event_id),
            "triggered_by_user_id": str(self.triggered_by_user_id),
            "status": self.status,
            "current_stage": self.current_stage,
            "ai_provider": self.ai_provider,
            "ai_model": self.ai_model,
            "prompt_tokens": int(self.prompt_tokens) if self.prompt_tokens is not None else None,
            "completion_tokens": int(self.completion_tokens) if self.completion_tokens is not None else None,
            "total_tokens": int(self.total_tokens) if self.total_tokens is not None else None,
            "error_message": self.error_message,
            "started_at": ensure_utc(self.started_at),
            "completed_at": ensure_utc(self.completed_at),
            "created_at": ensure_utc(self.created_at),
        }

    @classmethod
    def from_doc(
        cls,
        doc: dict[str, Any],
        *,
        logs: list[AgentLog] | None = None,
        plan: "EventPlan | None" = None,
    ) -> "AgentRun":
        return cls(
            id=uuid.UUID(str(doc["id"])),
            event_id=uuid.UUID(str(doc["event_id"])),
            triggered_by_user_id=uuid.UUID(str(doc["triggered_by_user_id"])),
            status=str(doc.get("status") or "pending"),
            current_stage=str(doc.get("current_stage") or "queued"),
            ai_provider=str(doc.get("ai_provider") or "gemini"),
            ai_model=str(doc.get("ai_model") or "unconfigured"),
            prompt_tokens=(int(doc["prompt_tokens"]) if doc.get("prompt_tokens") is not None else None),
            completion_tokens=(int(doc["completion_tokens"]) if doc.get("completion_tokens") is not None else None),
            total_tokens=(int(doc["total_tokens"]) if doc.get("total_tokens") is not None else None),
            error_message=doc.get("error_message"),
            started_at=ensure_utc(doc.get("started_at")),
            completed_at=ensure_utc(doc.get("completed_at")),
            created_at=ensure_utc(doc.get("created_at")) or datetime.now(timezone.utc),
            logs=list(logs or []),
            plan=plan,
        )

    def to_dict(self, *, include_logs: bool = False) -> dict[str, object]:
        ordered_logs = self._ordered_logs()
        summary = self._build_correction_summary(ordered_logs)
        payload: dict[str, object] = {
            "id": str(self.id),
            "event_id": str(self.event_id),
            "triggered_by_user_id": str(self.triggered_by_user_id),
            "status": self.status,
            "current_stage": self.current_stage,
            "ai_provider": self.ai_provider,
            "ai_model": self.ai_model,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "error_message": self.error_message,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "plan_id": str(self.plan.id) if self.plan else None,
            "correction_attempts_used": summary["attempts_used"],
            "max_correction_attempts": summary["max_attempts"],
            "correction_summary": summary,
        }
        if include_logs:
            payload["logs"] = [log.to_dict() for log in ordered_logs]
        return payload


@dataclass
class EventPlan:
    """Versioned structured AI plan stored in `event_plans` collection."""

    event_id: uuid.UUID
    created_by_user_id: uuid.UUID
    version_number: int
    strategy_summary: str
    mastermind_output: dict[str, Any]
    workhorse_output: dict[str, Any]
    devils_advocate_output: dict[str, Any]
    agent_run_id: uuid.UUID | None = None
    status: str = "draft"
    is_current: bool = True
    ai_verified: bool = False
    total_estimated_cost: Decimal = Decimal("0.00")
    currency: str = "USD"
    schedule_items: list[dict[str, Any]] = field(default_factory=list)
    budget_items: list[dict[str, Any]] = field(default_factory=list)
    checklist_tasks: list[dict[str, Any]] = field(default_factory=list)
    review_issues: list[dict[str, Any]] = field(default_factory=list)
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    event: Any = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self.status not in EVENT_PLAN_STATUSES:
            raise ValueError(f"Invalid plan status '{self.status}'.")
        if int(self.version_number) < 1:
            raise ValueError("version_number must be >= 1.")
        if not isinstance(self.total_estimated_cost, Decimal):
            self.total_estimated_cost = Decimal(str(self.total_estimated_cost)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        self.created_at = ensure_utc(self.created_at) or self.created_at
        self.updated_at = ensure_utc(self.updated_at) or self.updated_at

    @property
    def has_critical_issues(self) -> bool:
        return any(
            str(issue.get("severity") or "").lower() == "critical"
            for issue in (self.review_issues or [])
        )

    @property
    def approvable(self) -> bool:
        from app.services.planning_checks import is_plan_approvable

        ok, _ = is_plan_approvable(
            ai_verified=bool(self.ai_verified),
            review_issues=list(self.review_issues or []),
        )
        return ok

    def to_doc(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "event_id": str(self.event_id),
            "agent_run_id": str(self.agent_run_id) if self.agent_run_id else None,
            "created_by_user_id": str(self.created_by_user_id),
            "version_number": int(self.version_number),
            "status": self.status,
            "is_current": bool(self.is_current),
            "ai_verified": bool(self.ai_verified),
            "strategy_summary": self.strategy_summary,
            "total_estimated_cost": f"{self.total_estimated_cost:.2f}",
            "currency": self.currency,
            "mastermind_output": self.mastermind_output,
            "workhorse_output": self.workhorse_output,
            "devils_advocate_output": self.devils_advocate_output,
            "schedule_items": list(self.schedule_items or []),
            "budget_items": list(self.budget_items or []),
            "checklist_tasks": list(self.checklist_tasks or []),
            "review_issues": list(self.review_issues or []),
            "created_at": ensure_utc(self.created_at),
            "updated_at": ensure_utc(self.updated_at),
        }

    @classmethod
    def from_doc(cls, doc: dict[str, Any], *, event: Any = None) -> "EventPlan":
        raw_run_id = doc.get("agent_run_id")
        return cls(
            id=uuid.UUID(str(doc["id"])),
            event_id=uuid.UUID(str(doc["event_id"])),
            agent_run_id=uuid.UUID(str(raw_run_id)) if raw_run_id else None,
            created_by_user_id=uuid.UUID(str(doc["created_by_user_id"])),
            version_number=int(doc["version_number"]),
            status=str(doc.get("status") or "draft"),
            is_current=bool(doc.get("is_current", True)),
            ai_verified=bool(doc.get("ai_verified", False)),
            strategy_summary=str(doc.get("strategy_summary") or ""),
            total_estimated_cost=Decimal(str(doc.get("total_estimated_cost", "0.00"))).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            ),
            currency=str(doc.get("currency") or "USD").upper(),
            mastermind_output=dict(doc.get("mastermind_output") or {}),
            workhorse_output=dict(doc.get("workhorse_output") or {}),
            devils_advocate_output=dict(doc.get("devils_advocate_output") or {}),
            schedule_items=list(doc.get("schedule_items") or []),
            budget_items=list(doc.get("budget_items") or []),
            checklist_tasks=list(doc.get("checklist_tasks") or []),
            review_issues=list(doc.get("review_issues") or []),
            created_at=ensure_utc(doc.get("created_at")) or datetime.now(timezone.utc),
            updated_at=ensure_utc(doc.get("updated_at")) or datetime.now(timezone.utc),
            event=event,
        )

    def to_dict(self, include_outputs: bool = True) -> dict[str, object]:
        payload: dict[str, object] = {
            "id": str(self.id),
            "event_id": str(self.event_id),
            "agent_run_id": str(self.agent_run_id) if self.agent_run_id else None,
            "created_by_user_id": str(self.created_by_user_id),
            "version_number": self.version_number,
            "status": self.status,
            "is_current": self.is_current,
            "ai_verified": self.ai_verified,
            "has_critical_issues": self.has_critical_issues,
            "approvable": self.approvable,
            "strategy_summary": self.strategy_summary,
            "total_estimated_cost": f"{Decimal(self.total_estimated_cost):.2f}",
            "currency": self.currency,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
        if include_outputs:
            from app.services.planning_checks import compute_workspace_metrics

            workspace_metrics = (
                compute_workspace_metrics(
                    self.event,
                    schedule_items=list(self.schedule_items or []),
                    budget_items=list(self.budget_items or []),
                    checklist_tasks=list(self.checklist_tasks or []),
                )
                if self.event is not None
                else None
            )
            payload.update(
                {
                    "mastermind_output": self.mastermind_output,
                    "workhorse_output": self.workhorse_output,
                    "devils_advocate_output": self.devils_advocate_output,
                    "schedule_items": self.schedule_items,
                    "budget_items": self.budget_items,
                    "checklist_tasks": self.checklist_tasks,
                    "review_issues": self.review_issues,
                    "workspace_metrics": workspace_metrics,
                }
            )
        return payload
