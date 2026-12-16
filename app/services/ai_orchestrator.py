"""Orchestration service executing Mastermind -> Workhorse <-> Devil's Advocate (MongoDB + Gemini/Groq)."""

from __future__ import annotations

import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping

from flask import current_app
from pymongo import DESCENDING
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.ai.agents import (
    MASTERMIND_AGENT,
    DevilsAdvocateAgent,
    MastermindAgent,
    WorkhorseAgent,
)
from app.ai.client import (
    AIAuthenticationError,
    AIConfigurationError,
    AIError,
    AIInvocationResult,
    AIProviderError,
    AIQuotaExceededError,
    AIRateLimitError,
    AITimeoutError,
    AITokenLimitError,
    AIValidationError,
    GroqClient,
)
from app.ai.gemini_client import GeminiClient
from app.ai.key_pool import build_key_pools_from_config
from app.ai.router import ProviderRouterClient
from app.db.mongo import get_mongo_db
from app.logging_config import redact_sensitive_text
from app.models.ai import AgentLog, AgentRun, EventPlan
from app.models.event import Event
from app.services.event_service import get_user_event
from app.services.planning_checks import (
    classify_actionable_issues,
    evaluate_plan_consistency,
    merge_review_issues,
)

MAX_CORRECTION_ATTEMPTS_LIMIT = 3


class OrchestratorError(Exception):
    """Base orchestration exception."""


class DuplicateAgentRunError(OrchestratorError):
    """Raised when an event already has a pending or running AI workflow execution."""


class AgentRunNotFoundError(OrchestratorError):
    """Raised when an agent run does not exist or does not belong to the user."""


class EventPlanNotFoundError(OrchestratorError):
    """Raised when an event plan does not exist or does not belong to the user."""


@dataclass(frozen=True)
class OrchestrationOutcome:
    """Result returned after executing or failing an Agent Trio run."""

    run: AgentRun
    plan: EventPlan | None
    error: AIError | None = None

    @property
    def succeeded(self) -> bool:
        return self.error is None and self.run.status == "completed" and self.plan is not None


def _parse_uuid(raw_id: str | uuid.UUID, exc_cls: type[OrchestratorError], message: str) -> uuid.UUID:
    if isinstance(raw_id, uuid.UUID):
        return raw_id
    try:
        return uuid.UUID(str(raw_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise exc_cls(message) from exc


def resolve_agent_api_keys(config: Mapping[str, Any] | None = None) -> dict[str, str]:
    """Read Groq and Gemini API key slots from app config without exposing values."""
    cfg = config if config is not None else current_app.config
    return {
        "mastermind": str(cfg.get("GROQ_API_KEY_1") or cfg.get("GROQ_API_KEY") or "").strip(),
        "workhorse": str(cfg.get("GROQ_API_KEY_2") or cfg.get("GROQ_API_KEY_1") or cfg.get("GROQ_API_KEY") or "").strip(),
        "devils_advocate": str(cfg.get("GROQ_API_KEY_3") or cfg.get("GROQ_API_KEY_2") or cfg.get("GROQ_API_KEY") or "").strip(),
    }


def build_groq_client_from_config(
    config: Mapping[str, Any] | None = None,
    *,
    client_factory: Callable[..., Any] | None = None,
    sleep_fn: Callable[[float], None] | None = None,
) -> GroqClient:
    """Construct the shared GroqClient from Flask configuration."""
    cfg = config if config is not None else current_app.config
    return GroqClient(
        model=str(cfg.get("GROQ_MODEL") or "").strip(),
        timeout=float(cfg.get("GROQ_TIMEOUT", 60.0)),
        max_retries=int(cfg.get("GROQ_MAX_RETRIES", 3)),
        retry_max_wait_seconds=float(cfg.get("GROQ_MAX_RETRY_WAIT", 25.0)),
        max_completion_tokens=int(cfg.get("GROQ_MAX_COMPLETION_TOKENS", 4096)),
        client_factory=client_factory,
        sleep_fn=sleep_fn,
    )


def build_ai_router_from_config(
    config: Mapping[str, Any] | None = None,
    *,
    groq_client: GroqClient | None = None,
) -> ProviderRouterClient:
    """Construct the Gemini-primary / Groq-fallback router with shared key pools."""
    cfg = config if config is not None else current_app.config
    g_client = GeminiClient(
        model=str(cfg.get("GEMINI_MODEL") or "gemini-2.5-flash").strip(),
        timeout=float(cfg.get("GROQ_TIMEOUT", 60.0)),
        max_completion_tokens=int(cfg.get("GROQ_MAX_COMPLETION_TOKENS", 4096)),
    )
    q_client = groq_client or build_groq_client_from_config(cfg)
    pools = build_key_pools_from_config(cfg)
    return ProviderRouterClient(
        gemini_client=g_client,
        groq_client=q_client,
        key_pools=pools,
        primary_provider=str(cfg.get("AI_PRIMARY_PROVIDER") or "gemini").strip().lower(),
        fallback_provider=str(cfg.get("AI_FALLBACK_PROVIDER") or "groq").strip().lower(),
        ai_provider_mode=str(cfg.get("AI_PROVIDER") or "auto").strip().lower(),
        quota_cooldown_seconds=float(cfg.get("AI_QUOTA_COOLDOWN_SECONDS", 300.0)),
    )


def map_ai_error_to_http(error: AIError) -> tuple[str, int]:
    """Map an AIError subclass to a safe REST API error code and HTTP status."""
    if isinstance(error, AIConfigurationError):
        return "AI_NOT_CONFIGURED", 503
    if isinstance(error, AIAuthenticationError):
        return "AI_AUTH_FAILED", 503
    if isinstance(error, AITimeoutError):
        return "AI_TIMEOUT", 504
    if isinstance(error, AIQuotaExceededError):
        return "AI_QUOTA_EXHAUSTED", 429
    if isinstance(error, AIRateLimitError):
        return "AI_RATE_LIMITED", 429
    if isinstance(error, AITokenLimitError):
        return "AI_TOKEN_LIMIT_REACHED", 502
    if isinstance(error, AIValidationError):
        return "AI_INVALID_OUTPUT", 502
    if isinstance(error, AIProviderError):
        return "AI_PROVIDER_ERROR", 502
    return "AI_EXECUTION_FAILED", 502


def _pace_between_stages(
    client: Any,
    previous_result: AIInvocationResult[Any],
    *,
    min_required_tokens: int = 3200,
) -> None:
    """Proactively pause when Groq rate-limit headers show the TPM window is nearly full."""
    groq_inner = getattr(client, "groq_client", client)
    sleep_fn = getattr(groq_inner, "sleep_fn", None)
    retry_max_wait = getattr(groq_inner, "retry_max_wait_seconds", 25.0)
    remaining = previous_result.rate_limit_remaining_tokens
    reset_s = previous_result.rate_limit_reset_seconds
    if remaining is None or reset_s is None or sleep_fn is None:
        return
    if remaining < min_required_tokens and 0 < reset_s <= retry_max_wait:
        wait_s = min(reset_s + 0.35, retry_max_wait)
        current_app.logger.info(
            "Proactive TPM pacing pause remaining_tokens=%s reset_s=%.2f sleeping=%.2fs",
            remaining,
            reset_s,
            wait_s,
        )
        sleep_fn(wait_s)


def _compute_run_lease_seconds(timeout: float = 60.0, max_retries: int = 3, retry_max_wait: float = 25.0) -> float:
    stage_budget = ((max_retries + 1) * timeout) + (max_retries * retry_max_wait) + 120.0
    return max(600.0, stage_budget)


def _latest_run_activity(run: AgentRun) -> datetime | None:
    candidates: list[datetime] = []
    base_ts = run.started_at or run.created_at
    if base_ts is not None:
        candidates.append(base_ts if base_ts.tzinfo else base_ts.replace(tzinfo=timezone.utc))
    for log in run.logs:
        if log.created_at is not None:
            ts = log.created_at
            candidates.append(ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc))
    return max(candidates) if candidates else None


def _hydrate_run(run_doc: dict[str, Any], *, event: Event | None = None) -> AgentRun:
    db = get_mongo_db()
    log_docs = list(db["agent_logs"].find({"agent_run_id": run_doc["id"]}))
    logs = [AgentLog.from_doc(d) for d in log_docs]
    plan_doc = db["event_plans"].find_one({"agent_run_id": run_doc["id"]})
    plan = EventPlan.from_doc(plan_doc, event=event) if plan_doc else None
    return AgentRun.from_doc(run_doc, logs=logs, plan=plan)


def is_ai_configured(config: Mapping[str, Any] | None = None) -> bool:
    """Return True when at least one Gemini or Groq provider key is configured."""
    cfg = config if config is not None else current_app.config
    pools = build_key_pools_from_config(cfg)
    if pools["gemini"].has_any_keys():
        return True
    groq_model = str(cfg.get("GROQ_MODEL") or "").strip()
    return bool(groq_model and pools["groq"].has_any_keys())


def _resolve_active_ai_provider_and_model(config: Mapping[str, Any]) -> tuple[str, str]:
    ai_provider = str(config.get("AI_PROVIDER") or "auto").strip().lower()
    has_gemini = any(
        str(config.get(k) or "").strip()
        for k in ("GEMINI_API_KEY", "GEMINI_API_KEY_1", "GEMINI_API_KEY_2", "GEMINI_API_KEY_3")
    )
    active_model = (
        str(config.get("GEMINI_MODEL") or "gemini-2.5-flash")
        if ai_provider in ("auto", "gemini") and has_gemini
        else str(config.get("GROQ_MODEL") or "openai/gpt-oss-120b")
    )
    return ai_provider, active_model


def _close_stale_active_runs(
    event: Event,
    lease_seconds: float,
) -> list[AgentRun]:
    """Close any stale active runs whose worker lease expired; return still-valid active runs."""
    db = get_mongo_db()
    now = datetime.now(timezone.utc)
    stale_cutoff = now - timedelta(seconds=lease_seconds)
    remaining_active: list[AgentRun] = []

    active_docs = list(
        db["agent_runs"].find(
            {"event_id": str(event.id), "status": {"$in": ["pending", "running"]}}
        )
    )
    for active_doc in active_docs:
        active = _hydrate_run(active_doc, event=event)
        last_activity = _latest_run_activity(active)
        if last_activity is not None and last_activity < stale_cutoff:
            db["agent_runs"].update_one(
                {"id": str(active.id), "status": {"$in": ["pending", "running"]}},
                {
                    "$set": {
                        "status": "failed",
                        "current_stage": "failed",
                        "error_message": "Previous execution exceeded lease window without progress and was closed.",
                        "completed_at": now,
                    }
                },
            )
        else:
            remaining_active.append(active)
    return remaining_active


def _create_initial_run(
    event: Event,
    user_id: uuid.UUID,
    *,
    ai_provider: str,
    ai_model: str,
    lease_seconds: float,
    initial_status: str = "running",
    initial_stage: str = "mastermind",
) -> AgentRun:
    db = get_mongo_db()
    now = datetime.now(timezone.utc)

    remaining_active = _close_stale_active_runs(event, lease_seconds)
    if remaining_active:
        raise DuplicateAgentRunError(
            "An AI planning run is already in progress for this event."
        )

    run = AgentRun(
        event_id=event.id,
        triggered_by_user_id=user_id,
        status=initial_status,
        current_stage=initial_stage,
        ai_provider=ai_provider,
        ai_model=ai_model or "unconfigured",
        started_at=now,
    )
    try:
        db["agent_runs"].insert_one(run.to_doc())
    except DuplicateKeyError as exc:
        raise DuplicateAgentRunError(
            "An AI planning run is already in progress for this event."
        ) from exc
    return run


def reserve_event_planning_run(
    event_id: str | uuid.UUID,
    user_id: uuid.UUID,
) -> tuple[AgentRun, bool]:
    """Idempotently reserve a pending AgentRun for an event, or return the active run."""
    event = get_user_event(str(event_id), user_id)
    cfg = current_app.config
    ai_provider, active_model = _resolve_active_ai_provider_and_model(cfg)
    lease_seconds = _compute_run_lease_seconds(
        timeout=float(cfg.get("GROQ_TIMEOUT", 60.0)),
        max_retries=int(cfg.get("GROQ_MAX_RETRIES", 3)),
        retry_max_wait=float(cfg.get("GROQ_MAX_RETRY_WAIT", 25.0)),
    )

    remaining_active = _close_stale_active_runs(event, lease_seconds)
    if remaining_active:
        return remaining_active[0], False

    try:
        run = _create_initial_run(
            event,
            user_id,
            ai_provider=ai_provider,
            ai_model=active_model,
            lease_seconds=lease_seconds,
            initial_status="pending",
            initial_stage="queued",
        )
        return run, True
    except DuplicateAgentRunError:
        db = get_mongo_db()
        existing_doc = db["agent_runs"].find_one(
            {"event_id": str(event.id), "status": {"$in": ["pending", "running"]}}
        )
        if existing_doc is not None:
            return _hydrate_run(existing_doc, event=event), False
        raise


def _with_execution_meta(
    input_payload: dict[str, Any],
    *,
    correction_attempt: int,
    execution_sequence: int,
    max_correction_attempts: int,
    extra_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    enriched = dict(input_payload)
    meta: dict[str, Any] = dict(enriched.get("_execution_meta") or {})
    meta.update(
        {
            "correction_attempt": correction_attempt,
            "execution_sequence": execution_sequence,
            "max_correction_attempts": max_correction_attempts,
        }
    )
    if extra_meta:
        meta.update(extra_meta)
    enriched["_execution_meta"] = meta
    return enriched


def _build_feedback_summary(
    attempt_number: int,
    max_attempts: int,
    actionable_issues: list[dict[str, Any]],
) -> str:
    titles = [str(issue.get("title") or issue.get("code") or "Issue") for issue in actionable_issues[:3]]
    suffix = f" (+{len(actionable_issues) - 3} more)" if len(actionable_issues) > 3 else ""
    joined = "; ".join(titles) if titles else "Review findings"
    return f"Correction {attempt_number}/{max_attempts}: Addressing {len(actionable_issues)} issue(s) — {joined}{suffix}."


def _build_required_corrections(
    actionable_issues: list[dict[str, Any]],
    devils_output,
) -> list[str]:
    directives: list[str] = []
    seen: set[str] = set()
    for issue in actionable_issues:
        rec = str(issue.get("recommended_correction") or "").strip()
        if rec and rec not in seen:
            seen.add(rec)
            directives.append(rec)
    has_da_actionable = any(
        str(issue.get("source") or "") == "devils_advocate" for issue in actionable_issues
    )
    if has_da_actionable:
        for rec in getattr(devils_output, "recommended_corrections", []) or []:
            cleaned = str(rec).strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                directives.append(cleaned)
    return directives


def _record_stage_failure(
    *,
    run: AgentRun,
    agent_role: str,
    execution_order: int,
    api_key_slot: str,
    prompt_version: str,
    input_payload: dict[str, Any],
    error: AIError,
    latency_ms: int,
    configured_max_tokens: int | None = None,
) -> None:
    db = get_mongo_db()
    raw_pt = getattr(error, "prompt_tokens", None)
    raw_ct = getattr(error, "completion_tokens", None)
    raw_tt = getattr(error, "total_tokens", None)
    err_prompt_tokens = max(0, int(raw_pt)) if raw_pt is not None else None
    err_completion_tokens = max(0, int(raw_ct)) if raw_ct is not None else None
    if raw_tt is not None:
        err_total_tokens: int | None = max(0, int(raw_tt))
    elif err_prompt_tokens is not None or err_completion_tokens is not None:
        err_total_tokens = (err_prompt_tokens or 0) + (err_completion_tokens or 0)
    else:
        err_total_tokens = None

    actual_slot = (getattr(error, "api_key_slot", None) or "").strip() or api_key_slot
    enriched_input = dict(input_payload)
    exec_meta = dict(enriched_input.get("_execution_meta") or {})
    exec_meta.update(
        {
            "provider": getattr(error, "provider", None) or run.ai_provider,
            "model": getattr(error, "model", None) or run.ai_model,
            "api_key_slot": actual_slot,
            "configured_max_tokens": getattr(error, "configured_max_tokens", None) or configured_max_tokens,
            "finish_reason": getattr(error, "finish_reason", None),
            "fallback_used": bool(getattr(error, "fallback_used", False)),
            "retry_count": int(getattr(error, "retry_count", 0) or 0),
            "token_usage_available": err_total_tokens is not None,
        }
    )
    enriched_input["_execution_meta"] = exec_meta

    log_entry = AgentLog(
        agent_run_id=run.id,
        agent_role=agent_role,
        execution_order=execution_order,
        api_key_slot=actual_slot,
        prompt_version=prompt_version,
        status=error.error_category,
        input_payload=enriched_input,
        output_payload=None,
        raw_response_excerpt=error.raw_excerpt,
        error_detail=redact_sensitive_text(str(error)),
        latency_ms=max(0, latency_ms),
        prompt_tokens=err_prompt_tokens,
        completion_tokens=err_completion_tokens,
        total_tokens=err_total_tokens,
    )
    db["agent_logs"].insert_one(log_entry.to_doc())
    run.logs.append(log_entry)

    now = datetime.now(timezone.utc)
    if err_prompt_tokens is not None:
        run.prompt_tokens += err_prompt_tokens
    if err_completion_tokens is not None:
        run.completion_tokens += err_completion_tokens
    if err_total_tokens is not None:
        run.total_tokens += err_total_tokens
    run.status = "failed"
    run.current_stage = "failed"
    run.error_message = error.user_message
    run.completed_at = now

    db["agent_runs"].update_one(
        {"id": str(run.id)},
        {
            "$set": {
                "prompt_tokens": run.prompt_tokens,
                "completion_tokens": run.completion_tokens,
                "total_tokens": run.total_tokens,
                "status": "failed",
                "current_stage": "failed",
                "error_message": run.error_message,
                "completed_at": now,
            }
        },
    )


def _create_versioned_plan(
    *,
    event: Event,
    run: AgentRun,
    user_id: uuid.UUID,
    mastermind_output,
    workhorse_output,
    devils_advocate_output,
) -> EventPlan:
    db = get_mongo_db()
    eid = str(event.id)

    db["event_plans"].update_many(
        {"event_id": eid, "is_current": True},
        {"$set": {"is_current": False}},
    )

    latest_doc = db["event_plans"].find_one(
        {"event_id": eid},
        sort=[("version_number", DESCENDING)],
    )
    next_version = int(latest_doc["version_number"]) + 1 if latest_doc else 1

    backend_issues = evaluate_plan_consistency(event, workhorse_output)
    merged_issues = merge_review_issues(devils_advocate_output, backend_issues)
    actionable_issues, _ = classify_actionable_issues(merged_issues, devils_advocate_output)
    plan_status = (
        "needs_review"
        if actionable_issues
        or devils_advocate_output.review_status == "needs_revision"
        or len(merged_issues) > 0
        else "draft"
    )

    plan = EventPlan(
        event_id=event.id,
        agent_run_id=run.id,
        created_by_user_id=user_id,
        version_number=next_version,
        status=plan_status,
        is_current=True,
        ai_verified=False,
        strategy_summary=mastermind_output.planning_strategy,
        total_estimated_cost=workhorse_output.compute_total_estimated_cost(),
        currency=workhorse_output.currency,
        mastermind_output=mastermind_output.model_dump(mode="json"),
        workhorse_output=workhorse_output.model_dump(mode="json"),
        devils_advocate_output=devils_advocate_output.model_dump(mode="json"),
        schedule_items=[item.model_dump(mode="json") for item in workhorse_output.schedule_items],
        budget_items=[item.model_dump(mode="json") for item in workhorse_output.budget_allocations],
        checklist_tasks=[item.model_dump(mode="json") for item in workhorse_output.checklist_tasks],
        review_issues=merged_issues,
        event=event,
    )
    db["event_plans"].insert_one(plan.to_doc())
    run.plan = plan
    return plan


def _execute_agent_stage(
    *,
    run: AgentRun,
    agent,
    input_payload: dict[str, Any],
    runner: Callable[[], tuple[dict[str, Any], AIInvocationResult[Any]]],
    next_stage: str,
    unexpected_error_message: str,
) -> tuple[AIInvocationResult[Any] | None, AgentLog | None, AIError | None]:
    """Execute one agent stage, persist its AgentLog, and advance or fail AgentRun."""
    run_doc = get_mongo_db()["agent_runs"].find_one({"id": str(run.id)}, {"status": 1})
    if run_doc and run_doc.get("status") == "cancelled":
        run.status = "cancelled"
        run.current_stage = "cancelled"
        err = AIProviderError("Cancelled by event organizer.", user_message="Cancelled by event organizer.", retryable=False)
        return None, None, err

    configured_cap = getattr(agent, "max_completion_tokens", None)
    started = time.monotonic()
    try:
        _, result = runner()
    except AIError as exc:
        _record_stage_failure(
            run=run,
            agent_role=agent.definition.role,
            execution_order=agent.definition.execution_order,
            api_key_slot=agent.definition.api_key_slot,
            prompt_version=agent.definition.prompt_version,
            input_payload=input_payload,
            error=exc,
            latency_ms=int((time.monotonic() - started) * 1000),
            configured_max_tokens=configured_cap,
        )
        return None, None, exc
    except Exception as exc:
        wrapped = AIProviderError(
            f"Unexpected {agent.definition.display_name} error: {exc}",
            user_message=unexpected_error_message,
        )
        _record_stage_failure(
            run=run,
            agent_role=agent.definition.role,
            execution_order=agent.definition.execution_order,
            api_key_slot=agent.definition.api_key_slot,
            prompt_version=agent.definition.prompt_version,
            input_payload=input_payload,
            error=wrapped,
            latency_ms=int((time.monotonic() - started) * 1000),
            configured_max_tokens=configured_cap,
        )
        return None, None, wrapped

    actual_slot = (getattr(result, "api_key_slot", None) or "").strip() or agent.definition.api_key_slot
    res_pt = getattr(result, "prompt_tokens", None)
    res_ct = getattr(result, "completion_tokens", None)
    res_tt = getattr(result, "total_tokens", None)
    enriched_input = dict(input_payload)
    exec_meta = dict(enriched_input.get("_execution_meta") or {})
    exec_meta.update(
        {
            "provider": getattr(result, "provider", None) or run.ai_provider,
            "model": getattr(result, "model", None) or run.ai_model,
            "api_key_slot": actual_slot,
            "configured_max_tokens": getattr(result, "configured_max_tokens", None) or configured_cap,
            "finish_reason": getattr(result, "finish_reason", None),
            "fallback_used": bool(getattr(result, "fallback_used", False)),
            "retry_count": max(0, int(getattr(result, "attempts", 1) or 1) - 1),
            "token_usage_available": res_tt is not None,
        }
    )
    enriched_input["_execution_meta"] = exec_meta

    log_entry = AgentLog(
        agent_run_id=run.id,
        agent_role=agent.definition.role,
        execution_order=agent.definition.execution_order,
        api_key_slot=actual_slot,
        prompt_version=agent.definition.prompt_version,
        status="success",
        input_payload=enriched_input,
        output_payload=result.parsed.model_dump(mode="json"),
        raw_response_excerpt=result.raw_excerpt,
        latency_ms=result.latency_ms,
        prompt_tokens=res_pt,
        completion_tokens=res_ct,
        total_tokens=res_tt,
    )
    db = get_mongo_db()
    db["agent_logs"].insert_one(log_entry.to_doc())
    run.logs.append(log_entry)

    if res_pt is not None:
        run.prompt_tokens += int(res_pt)
    if res_ct is not None:
        run.completion_tokens += int(res_ct)
    if res_tt is not None:
        run.total_tokens += int(res_tt)
    run.current_stage = next_stage

    db["agent_runs"].update_one(
        {"id": str(run.id)},
        {
            "$set": {
                "prompt_tokens": run.prompt_tokens,
                "completion_tokens": run.completion_tokens,
                "total_tokens": run.total_tokens,
                "current_stage": next_stage,
            }
        },
    )
    return result, log_entry, None


def _execute_planning_pipeline(
    event: Event,
    user_id: uuid.UUID,
    run: AgentRun,
    *,
    groq_client: GroqClient | None = None,
    api_keys: Mapping[str, str] | None = None,
) -> OrchestrationOutcome:
    """Execute Mastermind -> Workhorse <-> Devil's Advocate bounded correction loop for a run."""
    cfg = current_app.config
    ai_provider = str(cfg.get("AI_PROVIDER") or "auto").strip().lower()
    client: Any = (
        groq_client
        if groq_client is not None
        else build_ai_router_from_config(cfg)
    )
    keys = dict(api_keys) if api_keys is not None else resolve_agent_api_keys(cfg)

    if ai_provider not in ("auto", "gemini", "groq"):
        err = AIConfigurationError(
            f"Unsupported AI_PROVIDER '{ai_provider}'. Expected 'auto', 'gemini', or 'groq'.",
            user_message="Server AI provider configuration is invalid.",
        )
        _record_stage_failure(
            run=run,
            agent_role=MASTERMIND_AGENT.role,
            execution_order=MASTERMIND_AGENT.execution_order,
            api_key_slot=MASTERMIND_AGENT.api_key_slot,
            prompt_version=MASTERMIND_AGENT.prompt_version,
            input_payload={"event_id": str(event.id)},
            error=err,
            latency_ms=0,
        )
        return OrchestrationOutcome(run=run, plan=None, error=err)

    mastermind_agent = MastermindAgent(
        client,
        keys.get("mastermind", ""),
        max_completion_tokens=int(cfg.get("AI_MAX_TOKENS_MASTERMIND") or cfg.get("GROQ_MAX_TOKENS_MASTERMIND", 2400)),
    )
    workhorse_agent = WorkhorseAgent(
        client,
        keys.get("workhorse", ""),
        max_completion_tokens=int(cfg.get("AI_MAX_TOKENS_WORKHORSE") or cfg.get("GROQ_MAX_TOKENS_WORKHORSE", 4500)),
    )
    devils_agent = DevilsAdvocateAgent(
        client,
        keys.get("devils_advocate", ""),
        max_completion_tokens=int(cfg.get("AI_MAX_TOKENS_DEVILS_ADVOCATE") or cfg.get("GROQ_MAX_TOKENS_DEVILS_ADVOCATE", 4096)),
    )
    max_correction_attempts = max(
        0,
        min(
            MAX_CORRECTION_ATTEMPTS_LIMIT,
            int(cfg.get("AI_MAX_CORRECTION_ATTEMPTS", MAX_CORRECTION_ATTEMPTS_LIMIT)),
        ),
    )
    execution_sequence = 0

    # Stage 1: Mastermind (runs once per workflow)
    execution_sequence += 1
    mastermind_res, _, stage_err = _execute_agent_stage(
        run=run,
        agent=mastermind_agent,
        input_payload=_with_execution_meta(
            mastermind_agent.build_input(event),
            correction_attempt=0,
            execution_sequence=execution_sequence,
            max_correction_attempts=max_correction_attempts,
        ),
        runner=lambda: mastermind_agent.run(event),
        next_stage="workhorse",
        unexpected_error_message="Mastermind encountered an unexpected error while planning.",
    )
    if stage_err is not None or mastermind_res is None:
        return OrchestrationOutcome(run=run, plan=None, error=stage_err)

    _pace_between_stages(client, mastermind_res, min_required_tokens=3000)

    # Stage 2: Initial Workhorse (attempt 0)
    execution_sequence += 1
    workhorse_res, _, stage_err = _execute_agent_stage(
        run=run,
        agent=workhorse_agent,
        input_payload=_with_execution_meta(
            workhorse_agent.build_input(event, mastermind_res.parsed),
            correction_attempt=0,
            execution_sequence=execution_sequence,
            max_correction_attempts=max_correction_attempts,
        ),
        runner=lambda: workhorse_agent.run(event, mastermind_res.parsed),
        next_stage="devils_advocate",
        unexpected_error_message="Workhorse encountered an unexpected error while generating the plan.",
    )
    if stage_err is not None or workhorse_res is None:
        return OrchestrationOutcome(run=run, plan=None, error=stage_err)

    _pace_between_stages(client, workhorse_res, min_required_tokens=3000)

    # Stage 3: Initial Devil's Advocate review (attempt 0)
    execution_sequence += 1
    devils_res, devils_log, stage_err = _execute_agent_stage(
        run=run,
        agent=devils_agent,
        input_payload=_with_execution_meta(
            devils_agent.build_input(event, mastermind_res.parsed, workhorse_res.parsed),
            correction_attempt=0,
            execution_sequence=execution_sequence,
            max_correction_attempts=max_correction_attempts,
        ),
        runner=lambda: devils_agent.run(event, mastermind_res.parsed, workhorse_res.parsed),
        next_stage="workhorse",
        unexpected_error_message="Devil's Advocate encountered an unexpected error during review.",
    )
    if stage_err is not None or devils_res is None:
        return OrchestrationOutcome(run=run, plan=None, error=stage_err)

    backend_issues = evaluate_plan_consistency(event, workhorse_res.parsed)
    merged_issues = merge_review_issues(devils_res.parsed, backend_issues)
    actionable_issues, _ = classify_actionable_issues(merged_issues, devils_res.parsed)
    db = get_mongo_db()
    if devils_log is not None:
        devils_log.input_payload = _with_execution_meta(
            devils_log.input_payload,
            correction_attempt=0,
            execution_sequence=execution_sequence,
            max_correction_attempts=max_correction_attempts,
            extra_meta={
                "actionable_issues": actionable_issues,
                "has_actionable_issues": bool(actionable_issues),
            },
        )
        db["agent_logs"].update_one(
            {"id": str(devils_log.id)},
            {"$set": {"input_payload": devils_log.input_payload}},
        )
        if not actionable_issues:
            run.current_stage = "saving"
            db["agent_runs"].update_one({"id": str(run.id)}, {"$set": {"current_stage": "saving"}})

    # Bounded correction loop (strictly <= 3 correction attempts)
    for correction_attempt in range(1, max_correction_attempts + 1):
        if not actionable_issues:
            break

        prev_actionable_sig = tuple(
            sorted(
                (
                    str(i.get("code") or "").strip().upper(),
                    str(i.get("category") or "").strip().lower(),
                )
                for i in actionable_issues
            )
        )
        feedback_summary = _build_feedback_summary(
            correction_attempt,
            max_correction_attempts,
            actionable_issues,
        )
        required_corrections = _build_required_corrections(actionable_issues, devils_res.parsed)
        correction_context = {
            "attempt_number": correction_attempt,
            "max_attempts": max_correction_attempts,
            "previous_workhorse_output": workhorse_res.parsed.model_dump(mode="json"),
            "devils_advocate_findings": [
                i for i in actionable_issues if str(i.get("source") or "").lower() != "backend_audit"
            ],
            "backend_validation_findings": [
                i for i in actionable_issues if str(i.get("source") or "").lower() == "backend_audit"
            ],
            "required_corrections": required_corrections,
            "feedback_summary": feedback_summary,
        }

        _pace_between_stages(client, devils_res, min_required_tokens=3000)

        execution_sequence += 1
        workhorse_input = workhorse_agent.build_input(
            event,
            mastermind_res.parsed,
            correction_context=correction_context,
        )
        workhorse_res, _, stage_err = _execute_agent_stage(
            run=run,
            agent=workhorse_agent,
            input_payload=_with_execution_meta(
                workhorse_input,
                correction_attempt=correction_attempt,
                execution_sequence=execution_sequence,
                max_correction_attempts=max_correction_attempts,
                extra_meta={
                    "feedback_summary": feedback_summary,
                    "actionable_issues": actionable_issues,
                },
            ),
            runner=lambda ctx=correction_context: workhorse_agent.run(
                event,
                mastermind_res.parsed,
                correction_context=ctx,
            ),
            next_stage="devils_advocate",
            unexpected_error_message="Workhorse encountered an unexpected error while revising the plan.",
        )
        if stage_err is not None or workhorse_res is None:
            return OrchestrationOutcome(run=run, plan=None, error=stage_err)

        _pace_between_stages(client, workhorse_res, min_required_tokens=3000)

        execution_sequence += 1
        devils_input = devils_agent.build_input(
            event,
            mastermind_res.parsed,
            workhorse_res.parsed,
            correction_attempt=correction_attempt,
            previous_issues=actionable_issues,
        )
        devils_res, devils_log, stage_err = _execute_agent_stage(
            run=run,
            agent=devils_agent,
            input_payload=_with_execution_meta(
                devils_input,
                correction_attempt=correction_attempt,
                execution_sequence=execution_sequence,
                max_correction_attempts=max_correction_attempts,
            ),
            runner=lambda att=correction_attempt, prev=list(actionable_issues): devils_agent.run(
                event,
                mastermind_res.parsed,
                workhorse_res.parsed,
                correction_attempt=att,
                previous_issues=prev,
            ),
            next_stage="workhorse",
            unexpected_error_message="Devil's Advocate encountered an unexpected error during re-review.",
        )
        if stage_err is not None or devils_res is None:
            return OrchestrationOutcome(run=run, plan=None, error=stage_err)

        backend_issues = evaluate_plan_consistency(event, workhorse_res.parsed)
        merged_issues = merge_review_issues(devils_res.parsed, backend_issues)
        actionable_issues, _ = classify_actionable_issues(merged_issues, devils_res.parsed)
        if devils_log is not None:
            devils_log.input_payload = _with_execution_meta(
                devils_log.input_payload,
                correction_attempt=correction_attempt,
                execution_sequence=execution_sequence,
                max_correction_attempts=max_correction_attempts,
                extra_meta={
                    "actionable_issues": actionable_issues,
                    "has_actionable_issues": bool(actionable_issues),
                },
            )
            db["agent_logs"].update_one(
                {"id": str(devils_log.id)},
                {"$set": {"input_payload": devils_log.input_payload}},
            )
            if not actionable_issues or correction_attempt == max_correction_attempts:
                run.current_stage = "saving"
                db["agent_runs"].update_one({"id": str(run.id)}, {"$set": {"current_stage": "saving"}})

    run.current_stage = "saving"
    try:
        plan = _create_versioned_plan(
            event=event,
            run=run,
            user_id=user_id,
            mastermind_output=mastermind_res.parsed,
            workhorse_output=workhorse_res.parsed,
            devils_advocate_output=devils_res.parsed,
        )
        now = datetime.now(timezone.utc)
        run.status = "completed"
        run.current_stage = "completed"
        run.completed_at = now
        db["agent_runs"].update_one(
            {"id": str(run.id)},
            {"$set": {"status": "completed", "current_stage": "completed", "completed_at": now}},
        )
    except PyMongoError as exc:
        err = AIProviderError(
            f"Database error while saving generated plan for event {event.id}: {exc}",
            user_message="Could not save the completed AI plan. Please retry.",
        )
        now = datetime.now(timezone.utc)
        run.status = "failed"
        run.current_stage = "failed"
        run.error_message = err.user_message
        run.completed_at = now
        db["agent_runs"].update_one(
            {"id": str(run.id)},
            {
                "$set": {
                    "status": "failed",
                    "current_stage": "failed",
                    "error_message": err.user_message,
                    "completed_at": now,
                }
            },
        )
        return OrchestrationOutcome(run=run, plan=None, error=err)

    return OrchestrationOutcome(run=run, plan=plan, error=None)


def run_event_planning(
    event_id: str | uuid.UUID,
    user_id: uuid.UUID,
    *,
    groq_client: GroqClient | None = None,
    api_keys: Mapping[str, str] | None = None,
) -> OrchestrationOutcome:
    """Synchronously create and execute a Mastermind -> Workhorse <-> Devil's Advocate run."""
    event = get_user_event(str(event_id), user_id)
    cfg = current_app.config
    ai_provider, active_model = _resolve_active_ai_provider_and_model(cfg)
    lease_seconds = _compute_run_lease_seconds(
        timeout=float(cfg.get("GROQ_TIMEOUT", 60.0)),
        max_retries=int(cfg.get("GROQ_MAX_RETRIES", 3)),
        retry_max_wait=float(cfg.get("GROQ_MAX_RETRY_WAIT", 25.0)),
    )
    run = _create_initial_run(
        event,
        user_id,
        ai_provider=ai_provider,
        ai_model=active_model,
        lease_seconds=lease_seconds,
        initial_status="running",
        initial_stage="mastermind",
    )
    return _execute_planning_pipeline(
        event,
        user_id,
        run,
        groq_client=groq_client,
        api_keys=api_keys,
    )


def execute_reserved_run(
    run_id: str | uuid.UUID,
    event_id: str | uuid.UUID,
    user_id: uuid.UUID,
    *,
    groq_client: GroqClient | None = None,
    api_keys: Mapping[str, str] | None = None,
) -> OrchestrationOutcome | None:
    """Atomically claim a pending AgentRun and execute the three-agent pipeline."""
    event = get_user_event(str(event_id), user_id)
    db = get_mongo_db()
    claimed_doc = db["agent_runs"].find_one_and_update(
        {"id": str(run_id), "event_id": str(event.id), "status": "pending"},
        {"$set": {"status": "running", "current_stage": "mastermind"}},
    )
    if claimed_doc is None:
        return None
    claimed_doc["status"] = "running"
    claimed_doc["current_stage"] = "mastermind"
    run = _hydrate_run(claimed_doc, event=event)
    try:
        return _execute_planning_pipeline(
            event,
            user_id,
            run,
            groq_client=groq_client,
            api_keys=api_keys,
        )
    except Exception as exc:  # pragma: no cover - defensive worker crash guard
        now = datetime.now(timezone.utc)
        safe_msg = "Plan generation was interrupted unexpectedly. Please retry."
        db["agent_runs"].update_one(
            {"id": str(run.id), "status": {"$in": ["pending", "running"]}},
            {
                "$set": {
                    "status": "failed",
                    "current_stage": "failed",
                    "error_message": safe_msg,
                    "completed_at": now,
                }
            },
        )
        current_app.logger.error(
            "Background AI worker failed run=%s event=%s err=%s",
            run.id,
            event.id,
            redact_sensitive_text(str(exc)),
        )
        run.status = "failed"
        run.current_stage = "failed"
        run.error_message = safe_msg
        run.completed_at = now
        return OrchestrationOutcome(
            run=run,
            plan=None,
            error=AIProviderError(safe_msg, user_message=safe_msg, retryable=True),
        )


def _get_ai_executor(flask_app: Any) -> ThreadPoolExecutor:
    executor = flask_app.extensions.get("ai_executor")
    if executor is None:
        max_workers = max(1, min(8, int(flask_app.config.get("AI_BACKGROUND_WORKERS", 4))))
        executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="agent-trio-ai")
        flask_app.extensions["ai_executor"] = executor
    return executor


def start_event_planning_async(
    event_id: str | uuid.UUID,
    user_id: uuid.UUID,
    *,
    groq_client: GroqClient | None = None,
    api_keys: Mapping[str, str] | None = None,
) -> tuple[AgentRun, bool]:
    """Reserve an AgentRun and dispatch three-agent execution in the background executor."""
    run, created = reserve_event_planning_run(event_id, user_id)
    if not created:
        return run, False

    flask_app = current_app._get_current_object()  # type: ignore[attr-defined]
    exec_mode = str(flask_app.config.get("AI_EXECUTION_MODE") or "").strip().lower()
    if exec_mode == "sync" or (exec_mode != "async" and os.getenv("VERCEL") == "1"):
        execute_reserved_run(
            run.id,
            event_id,
            user_id,
            groq_client=groq_client,
            api_keys=api_keys,
        )
        refreshed = get_event_agent_run(str(event_id), run.id, user_id)
        return refreshed, True

    executor = _get_ai_executor(flask_app)

    def _worker() -> None:
        with flask_app.app_context():
            execute_reserved_run(
                run.id,
                event_id,
                user_id,
                groq_client=groq_client,
                api_keys=api_keys,
            )

    future = executor.submit(_worker)
    flask_app.extensions["last_ai_future"] = future
    return run, True


def recover_stale_runs_for_event(event_id: str | uuid.UUID, user_id: uuid.UUID) -> int:
    """Close any stale active runs whose worker lease expired so the user can retry cleanly."""
    event = get_user_event(str(event_id), user_id)
    cfg = current_app.config
    lease_seconds = _compute_run_lease_seconds(
        timeout=float(cfg.get("GROQ_TIMEOUT", 60.0)),
        max_retries=int(cfg.get("GROQ_MAX_RETRIES", 3)),
        retry_max_wait=float(cfg.get("GROQ_MAX_RETRY_WAIT", 25.0)),
    )
    db = get_mongo_db()
    before = db["agent_runs"].count_documents(
        {"event_id": str(event.id), "status": {"$in": ["pending", "running"]}}
    )
    _close_stale_active_runs(event, lease_seconds)
    after = db["agent_runs"].count_documents(
        {"event_id": str(event.id), "status": {"$in": ["pending", "running"]}}
    )
    return max(0, before - after)


def list_event_agent_runs(event_id: str | uuid.UUID, user_id: uuid.UUID) -> list[AgentRun]:
    """Return newest-first AI workflow runs for an event owned by user_id."""
    event = get_user_event(str(event_id), user_id)
    cursor = get_mongo_db()["agent_runs"].find({"event_id": str(event.id)}).sort("created_at", DESCENDING)
    return [_hydrate_run(doc, event=event) for doc in cursor]


def get_event_agent_run(
    event_id: str | uuid.UUID,
    run_id: str | uuid.UUID,
    user_id: uuid.UUID,
) -> AgentRun:
    """Fetch a single agent run owned by user_id for event_id."""
    event = get_user_event(str(event_id), user_id)
    parsed_run_id = _parse_uuid(run_id, AgentRunNotFoundError, "Agent run was not found.")
    doc = get_mongo_db()["agent_runs"].find_one({"id": str(parsed_run_id), "event_id": str(event.id)})
    if doc is None:
        raise AgentRunNotFoundError("Agent run was not found.")
    return _hydrate_run(doc, event=event)


def cancel_event_agent_run(
    event_id: str | uuid.UUID,
    run_id: str | uuid.UUID,
    user_id: uuid.UUID,
) -> AgentRun:
    """Cancel an active (pending/running) AgentRun for an owned event."""
    event = get_user_event(str(event_id), user_id)
    parsed_run_id = _parse_uuid(run_id, AgentRunNotFoundError, "Agent run was not found.")
    now = datetime.now(timezone.utc)
    updated = get_mongo_db()["agent_runs"].find_one_and_update(
        {
            "id": str(parsed_run_id),
            "event_id": str(event.id),
            "status": {"$in": ["pending", "running"]},
        },
        {
            "$set": {
                "status": "cancelled",
                "current_stage": "cancelled",
                "error_message": "Cancelled by event organizer.",
                "completed_at": now,
                "updated_at": now,
            }
        },
        return_document=True,
    )
    if updated is None:
        existing = get_mongo_db()["agent_runs"].find_one({"id": str(parsed_run_id), "event_id": str(event.id)})
        if existing is None:
            raise AgentRunNotFoundError("Agent run was not found.")
        return _hydrate_run(existing, event=event)
    return _hydrate_run(updated, event=event)


def list_event_plans(event_id: str | uuid.UUID, user_id: uuid.UUID) -> list[EventPlan]:
    """Return newest-first saved plan versions for an event owned by user_id."""
    event = get_user_event(str(event_id), user_id)
    cursor = get_mongo_db()["event_plans"].find({"event_id": str(event.id)}).sort(
        "version_number", DESCENDING
    )
    return [EventPlan.from_doc(doc, event=event) for doc in cursor]


def get_latest_event_plan(event_id: str | uuid.UUID, user_id: uuid.UUID) -> EventPlan | None:
    """Return the latest (current) plan version for an event owned by user_id, if any."""
    event = get_user_event(str(event_id), user_id)
    coll = get_mongo_db()["event_plans"]
    doc = coll.find_one({"event_id": str(event.id), "is_current": True})
    if doc is None:
        doc = coll.find_one({"event_id": str(event.id)}, sort=[("version_number", DESCENDING)])
    return EventPlan.from_doc(doc, event=event) if doc else None


def get_event_plan(
    event_id: str | uuid.UUID,
    plan_id: str | uuid.UUID,
    user_id: uuid.UUID,
) -> EventPlan:
    """Fetch a specific versioned EventPlan belonging to an owned event."""
    event = get_user_event(str(event_id), user_id)
    parsed_plan_id = _parse_uuid(plan_id, EventPlanNotFoundError, "Event plan was not found.")
    doc = get_mongo_db()["event_plans"].find_one(
        {"id": str(parsed_plan_id), "event_id": str(event.id)}
    )
    if doc is None:
        raise EventPlanNotFoundError("Event plan was not found.")
    return EventPlan.from_doc(doc, event=event)
