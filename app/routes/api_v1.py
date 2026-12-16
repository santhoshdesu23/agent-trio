"""Versioned REST JSON API (/api/v1 and /api/events) for Phase 1 & 2."""

from __future__ import annotations

from decimal import Decimal
from flask import Blueprint, Response, current_app, jsonify, request, session, url_for
from flask_wtf.csrf import generate_csrf
from pydantic import ValidationError

from app.ai.client import AIError
from app.errors import json_error
from app.schemas.assistant import AssistantMessageInput
from app.schemas.auth import (
    LoginInput,
    PasswordChangeInput,
    ProfileUpdateInput,
    RegisterInput,
    format_pydantic_errors,
)
from app.schemas.event import EventCreateInput, EventPatchInput, EventUpdateInput
from app.schemas.event_prefill import EventPrefillRequest
from app.schemas.plan_workspace import (
    BudgetItemPatchInput,
    ChecklistTaskInput,
    ChecklistTaskStatusInput,
    ScheduleItemInput,
    ScheduleReorderInput,
)
from app.schemas.vendor import (
    VendorCreateInput,
    VendorDecisionInput,
    VendorQuoteExtractionInput,
    VendorQuotationInput,
    VendorStatusInput,
    VendorUpdateInput,
)
from app.security.decorators import load_current_user, login_required
from app.security.rate_limit import assistant_rate_limiter, login_rate_limiter
from app.services.ai_orchestrator import (
    AgentRunNotFoundError,
    DuplicateAgentRunError,
    EventPlanNotFoundError,
    cancel_event_agent_run,
    get_event_agent_run,
    get_event_plan,
    get_latest_event_plan,
    is_ai_configured,
    list_event_agent_runs,
    list_event_plans,
    map_ai_error_to_http,
    recover_stale_runs_for_event,
    run_event_planning,
    start_event_planning_async,
)
from app.services.assistant_service import (
    AssistantMessageNotFoundError,
    AssistantProposalError,
    clear_assistant_messages,
    confirm_assistant_proposal,
    list_assistant_messages,
    send_assistant_message,
)
from app.services.decision_room_service import (
    build_decision_room_payload,
    compare_plan_versions,
)
from app.services.auth_service import (
    DuplicateEmailError,
    InvalidCredentialsError,
    authenticate_user,
    change_user_password,
    register_user,
    update_user_profile,
)
from app.services.event_prefill_service import prefill_event_from_description
from app.services.plan_workspace_service import (
    PlanConflictError,
    PlanItemNotFoundError,
    PlanValidationError,
    add_checklist_task,
    add_schedule_item,
    delete_schedule_item,
    reorder_schedule_items,
    update_budget_item,
    update_checklist_task,
    update_checklist_task_status,
    update_schedule_item,
)
from app.services.vendor_service import (
    DuplicateVendorError,
    VendorNotFoundError,
    compute_vendor_budget_summary,
    create_event_vendor,
    delete_event_vendor,
    get_event_vendor,
    group_vendors_for_comparison,
    list_event_vendors,
    update_event_vendor,
    update_vendor_quotation,
    update_vendor_status,
)
from app.services.event_service import (
    DuplicateEventError,
    EventNotFoundError,
    EventPermissionError,
    create_event,
    delete_event,
    get_user_event,
    list_user_events,
    merge_patch_with_event,
    update_event,
)
from app.services.health_service import check_database_health

api_v1_bp = Blueprint("api_v1", __name__, url_prefix="/api/v1")
api_events_bp = Blueprint("api_events", __name__, url_prefix="/api")


def _api_rate_limit_key(email: str) -> str:
    ip_addr = request.remote_addr or "unknown"
    return f"login:{ip_addr}:{email.strip().lower()}"


@api_v1_bp.get("/health")
def health():
    """Liveness and PostgreSQL connectivity endpoint."""
    db_ok = check_database_health()
    if not db_ok:
        return (
            jsonify(
                {
                    "data": {"status": "degraded", "database": "unavailable"},
                }
            ),
            503,
        )
    return jsonify({"data": {"status": "ok", "database": "connected"}}), 200


@api_v1_bp.get("/auth/csrf")
def api_csrf_token():
    """Issue a fresh CSRF token bound to the current session."""
    return jsonify({"data": {"csrf_token": generate_csrf()}}), 200


@api_v1_bp.post("/auth/register")
def api_register():
    """Register a new user account via JSON API."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return json_error("INVALID_JSON", "Request body must be a valid JSON object.", 400)

    try:
        payload = RegisterInput(**body)
        user = register_user(payload)
    except ValidationError as exc:
        return json_error(
            "VALIDATION_ERROR",
            "Please correct the highlighted input errors.",
            422,
            details=format_pydantic_errors(exc),
        )
    except DuplicateEmailError as exc:
        return json_error("REGISTRATION_CONFLICT", str(exc), 409)

    session.clear()
    session["user_id"] = str(user.id)
    session.permanent = True
    current_app.logger.info("User registered via API id=%s", user.id)
    return jsonify({"data": {"user": user.to_safe_dict()}}), 201


@api_v1_bp.post("/auth/login")
def api_login():
    """Authenticate a user and establish a secure server-side session."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return json_error("INVALID_JSON", "Request body must be a valid JSON object.", 400)

    raw_email = str(body.get("email", ""))
    rate_key = _api_rate_limit_key(raw_email)
    max_attempts = current_app.config["LOGIN_RATE_LIMIT_MAX_ATTEMPTS"]
    window_seconds = current_app.config["LOGIN_RATE_LIMIT_WINDOW_SECONDS"]

    limited, retry_after = login_rate_limiter.is_limited(
        rate_key,
        max_attempts=max_attempts,
        window_seconds=window_seconds,
    )
    if limited:
        return json_error(
            "RATE_LIMITED",
            "Too many failed login attempts. Please wait and try again.",
            429,
            headers={"Retry-After": str(retry_after)},
        )

    try:
        payload = LoginInput(**body)
        user = authenticate_user(payload)
    except ValidationError as exc:
        return json_error(
            "VALIDATION_ERROR",
            "Please provide a valid email and password.",
            422,
            details=format_pydantic_errors(exc),
        )
    except InvalidCredentialsError as exc:
        login_rate_limiter.record_failure(rate_key, window_seconds=window_seconds)
        return json_error("INVALID_CREDENTIALS", str(exc), 401)

    login_rate_limiter.clear(rate_key)
    session.clear()
    session["user_id"] = str(user.id)
    session.permanent = True
    current_app.logger.info("User signed in via API id=%s", user.id)
    return jsonify({"data": {"user": user.to_safe_dict()}}), 200


@api_v1_bp.post("/auth/logout")
@login_required
def api_logout():
    """Terminate the current authenticated session."""
    user = load_current_user()
    if user is not None:
        current_app.logger.info("User signed out via API id=%s", user.id)
    session.clear()
    return jsonify({"data": {"signed_out": True}}), 200


@api_v1_bp.get("/auth/me")
@login_required
def api_me():
    """Return the authenticated user's safe profile details."""
    user = load_current_user()
    return jsonify({"data": {"user": user.to_safe_dict()}}), 200


@api_v1_bp.patch("/auth/me")
@login_required
def api_update_me():
    """Update authenticated user's profile fields."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return json_error("INVALID_JSON", "Request body must be a valid JSON object.", 400)

    user = load_current_user()
    try:
        payload = ProfileUpdateInput(**body)
        updated = update_user_profile(user, payload)
    except ValidationError as exc:
        return json_error(
            "VALIDATION_ERROR",
            "Invalid profile update values.",
            422,
            details=format_pydantic_errors(exc),
        )
    return jsonify({"data": {"user": updated.to_safe_dict()}}), 200


@api_v1_bp.post("/auth/change-password")
@login_required
def api_change_password():
    """Change authenticated user's password after verifying current password."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return json_error("INVALID_JSON", "Request body must be a valid JSON object.", 400)

    user = load_current_user()
    try:
        payload = PasswordChangeInput(**body)
        change_user_password(user, payload)
    except ValidationError as exc:
        return json_error(
            "VALIDATION_ERROR",
            "Invalid password change payload.",
            422,
            details=format_pydantic_errors(exc),
        )
    except InvalidCredentialsError as exc:
        return json_error("INVALID_CREDENTIALS", str(exc), 401)

    return jsonify({"data": {"password_updated": True}}), 200


# ==============================================================================
# Phase 2: Event Management REST Endpoints (/api/v1/events & /api/events)
# ==============================================================================


def _load_owned_event_or_error(event_id: str):
    user = load_current_user()
    try:
        return get_user_event(event_id, user.id), None
    except DuplicateVendorError as exc:
        return json_error("DUPLICATE_VENDOR", str(exc), 409)
    except (EventNotFoundError, EventPermissionError):
        return None, json_error("NOT_FOUND", "Event not found.", 404)


@api_v1_bp.post("/events/prefill")
@api_events_bp.post("/events/prefill")
@login_required
def api_prefill_event():
    """Extract structured event form fields from natural-language description (never auto-saves)."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return json_error("INVALID_JSON", "Request body must be a valid JSON object.", 400)

    user = load_current_user()
    try:
        req_payload = EventPrefillRequest(
            description=body.get("description", ""),
            user_timezone=body.get("user_timezone") or user.timezone or "UTC",
        )
    except ValidationError as exc:
        return json_error(
            "VALIDATION_ERROR",
            "Please provide a clear event description (5 to 2000 characters).",
            422,
            details=format_pydantic_errors(exc),
        )

    try:
        prefill = prefill_event_from_description(
            req_payload.description,
            user_timezone=req_payload.user_timezone,
        )
    except AIError as exc:
        code, status_code = map_ai_error_to_http(exc)
        return json_error(code, exc.user_message, status_code)

    return jsonify({"data": {"prefill": prefill}}), 200


@api_v1_bp.get("/events")
@api_events_bp.get("/events")
@login_required
def api_list_events():
    """List all events owned by the authenticated user."""
    user = load_current_user()
    events = list_user_events(user.id)
    return (
        jsonify(
            {
                "data": {
                    "events": [event.to_dict() for event in events],
                    "count": len(events),
                }
            }
        ),
        200,
    )


@api_v1_bp.post("/events")
@api_events_bp.post("/events")
@login_required
def api_create_event():
    """Create a validated event owned strictly by the authenticated user."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return json_error("INVALID_JSON", "Request body must be a valid JSON object.", 400)

    user = load_current_user()
    try:
        payload = EventCreateInput(**body)
        event = create_event(user.id, payload)
    except ValidationError as exc:
        return json_error(
            "VALIDATION_ERROR",
            "Please correct the highlighted event details.",
            422,
            details=format_pydantic_errors(exc),
        )
    except DuplicateEventError as exc:
        return json_error("DUPLICATE_EVENT", str(exc), 409)

    current_app.logger.info("Event created id=%s owner=%s", event.id, user.id)
    response_data: dict[str, Any] = {"event": event.to_dict()}
    if is_ai_configured(current_app.config) and current_app.config.get(
        "AI_AUTO_START_ON_CREATE", True
    ):
        try:
            ai_run, _ = start_event_planning_async(event.id, user.id)
            response_data["ai_run"] = ai_run.to_dict(include_logs=False)
        except Exception:
            current_app.logger.warning(
                "Auto-start AI planning dispatch failed for event=%s",
                event.id,
            )
    return jsonify({"data": response_data}), 201


@api_v1_bp.get("/events/<string:event_id>")
@api_events_bp.get("/events/<string:event_id>")
@login_required
def api_get_event(event_id: str):
    """Retrieve a single event owned by the authenticated user."""
    event, err_response = _load_owned_event_or_error(event_id)
    if err_response is not None:
        return err_response
    return jsonify({"data": {"event": event.to_dict()}}), 200


@api_v1_bp.put("/events/<string:event_id>")
@api_events_bp.put("/events/<string:event_id>")
@api_v1_bp.patch("/events/<string:event_id>")
@api_events_bp.patch("/events/<string:event_id>")
@login_required
def api_update_event(event_id: str):
    """Update an owned event via full replacement (PUT) or partial update (PATCH)."""
    event, err_response = _load_owned_event_or_error(event_id)
    if err_response is not None:
        return err_response

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return json_error("INVALID_JSON", "Request body must be a valid JSON object.", 400)

    user = load_current_user()
    try:
        if request.method == "PUT":
            payload = EventUpdateInput(**body)
        else:
            patch = EventPatchInput(**body)
            payload = merge_patch_with_event(event, patch)
        updated = update_event(event, user.id, payload)
    except ValidationError as exc:
        return json_error(
            "VALIDATION_ERROR",
            "Please correct the highlighted event details.",
            422,
            details=format_pydantic_errors(exc),
        )
    except DuplicateEventError as exc:
        return json_error("DUPLICATE_EVENT", str(exc), 409)

    current_app.logger.info("Event updated id=%s owner=%s", updated.id, user.id)
    return jsonify({"data": {"event": updated.to_dict()}}), 200


@api_v1_bp.delete("/events/<string:event_id>")
@api_events_bp.delete("/events/<string:event_id>")
@login_required
def api_delete_event(event_id: str):
    """Delete an owned event."""
    event, err_response = _load_owned_event_or_error(event_id)
    if err_response is not None:
        return err_response

    user = load_current_user()
    delete_event(event, user.id)
    current_app.logger.info("Event deleted id=%s owner=%s", event_id, user.id)
    return jsonify({"data": {"deleted": True, "event_id": event_id}}), 200


# ==============================================================================
# Phase 3: Groq Three-Agent AI Workflow REST Endpoints
# ==============================================================================


@api_v1_bp.post("/events/<string:event_id>/ai/runs")
@api_events_bp.post("/events/<string:event_id>/ai/runs")
@login_required
def api_start_event_ai_run(event_id: str):
    """Start a Mastermind -> Workhorse -> Devil's Advocate AI run for an owned event."""
    event, err_response = _load_owned_event_or_error(event_id)
    if err_response is not None:
        return err_response

    user = load_current_user()
    try:
        outcome = run_event_planning(event.id, user.id)
    except DuplicateAgentRunError as exc:
        return json_error("DUPLICATE_RUN", str(exc), 409)
    except DuplicateVendorError as exc:
        return json_error("DUPLICATE_VENDOR", str(exc), 409)
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)

    if not outcome.succeeded:
        code, status_code = map_ai_error_to_http(outcome.error)
        current_app.logger.warning(
            "AI run failed id=%s event=%s code=%s stage=%s",
            outcome.run.id,
            event.id,
            code,
            outcome.run.current_stage,
        )
        return json_error(
            code,
            outcome.error.user_message,
            status_code,
            details={"run": outcome.run.to_dict(include_logs=True)},
        )

    current_app.logger.info(
        "AI run completed id=%s event=%s plan_id=%s version=%s tokens=%s",
        outcome.run.id,
        event.id,
        outcome.plan.id,
        outcome.plan.version_number,
        outcome.run.total_tokens,
    )
    return (
        jsonify(
            {
                "data": {
                    "run": outcome.run.to_dict(include_logs=True),
                    "plan": outcome.plan.to_dict(),
                }
            }
        ),
        201,
    )


@api_v1_bp.get("/events/<string:event_id>/ai/runs")
@api_events_bp.get("/events/<string:event_id>/ai/runs")
@login_required
def api_list_event_ai_runs(event_id: str):
    """List agent execution history for an owned event."""
    user = load_current_user()
    try:
        recover_stale_runs_for_event(event_id, user.id)
        runs = list_event_agent_runs(event_id, user.id)
    except DuplicateVendorError as exc:
        return json_error("DUPLICATE_VENDOR", str(exc), 409)
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)

    return (
        jsonify(
            {
                "data": {
                    "runs": [run.to_dict(include_logs=True) for run in runs],
                    "count": len(runs),
                }
            }
        ),
        200,
    )


@api_v1_bp.get("/events/<string:event_id>/ai/runs/<string:run_id>")
@api_events_bp.get("/events/<string:event_id>/ai/runs/<string:run_id>")
@login_required
def api_get_event_ai_run(event_id: str, run_id: str):
    """Retrieve execution status and individual agent logs for a specific AI run."""
    user = load_current_user()
    try:
        run = get_event_agent_run(event_id, run_id, user.id)
    except (EventNotFoundError, EventPermissionError, AgentRunNotFoundError):
        return json_error("NOT_FOUND", "Agent run not found.", 404)

    return jsonify({"data": {"run": run.to_dict(include_logs=True)}}), 200


@api_v1_bp.post("/events/<string:event_id>/ai/runs/<string:run_id>/cancel")
@api_events_bp.post("/events/<string:event_id>/ai/runs/<string:run_id>/cancel")
@login_required
def api_cancel_event_ai_run(event_id: str, run_id: str):
    """Cancel an active AI planning run for an owned event."""
    user = load_current_user()
    try:
        run = cancel_event_agent_run(event_id, run_id, user.id)
    except (EventNotFoundError, EventPermissionError, AgentRunNotFoundError):
        return json_error("NOT_FOUND", "Agent run not found.", 404)

    return jsonify({"data": {"run": run.to_dict(include_logs=True)}}), 200


@api_v1_bp.get("/events/<string:event_id>/plans")
@api_events_bp.get("/events/<string:event_id>/plans")
@login_required
def api_list_event_plans(event_id: str):
    """List all saved AI plan versions for an owned event."""
    user = load_current_user()
    try:
        plans = list_event_plans(event_id, user.id)
    except DuplicateVendorError as exc:
        return json_error("DUPLICATE_VENDOR", str(exc), 409)
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)

    return (
        jsonify(
            {
                "data": {
                    "plans": [plan.to_dict(include_outputs=False) for plan in plans],
                    "count": len(plans),
                }
            }
        ),
        200,
    )


@api_v1_bp.get("/events/<string:event_id>/plans/latest")
@api_events_bp.get("/events/<string:event_id>/plans/latest")
@login_required
def api_get_latest_event_plan(event_id: str):
    """Retrieve the latest generated plan for an owned event."""
    user = load_current_user()
    try:
        plan = get_latest_event_plan(event_id, user.id)
    except DuplicateVendorError as exc:
        return json_error("DUPLICATE_VENDOR", str(exc), 409)
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)

    if plan is None:
        return json_error("PLAN_NOT_FOUND", "No AI plan has been generated for this event yet.", 404)

    return jsonify({"data": {"plan": plan.to_dict()}}), 200

# ==============================================================================
# Increment 2: Schedule, Budget & Checklist Workspace Endpoints
# ==============================================================================


def _handle_workspace_mutation(mutator_fn):
    try:
        plan = mutator_fn()
    except ValidationError as exc:
        return json_error(
            "VALIDATION_ERROR",
            "Please correct the highlighted workspace input errors.",
            422,
            details=format_pydantic_errors(exc),
        )
    except PlanValidationError as exc:
        return json_error("VALIDATION_ERROR", str(exc), 422)
    except PlanConflictError as exc:
        return json_error("PLAN_CONFLICT", str(exc), 409)
    except (EventNotFoundError, EventPermissionError, EventPlanNotFoundError, PlanItemNotFoundError):
        return json_error("NOT_FOUND", "Plan or item not found.", 404)
    return jsonify({"data": {"plan": plan.to_dict()}}), 200

@api_v1_bp.post("/events/<string:event_id>/plans/<string:plan_id>/schedule")
@api_events_bp.post("/events/<string:event_id>/plans/<string:plan_id>/schedule")
@login_required
def api_add_schedule_item(event_id: str, plan_id: str):
    """Add a validated schedule item and rerun deterministic validation."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return json_error("INVALID_JSON", "Request body must be a valid JSON object.", 400)
    user = load_current_user()
    return _handle_workspace_mutation(
        lambda: add_schedule_item(event_id, plan_id, user.id, ScheduleItemInput(**body))
    )


@api_v1_bp.patch("/events/<string:event_id>/plans/<string:plan_id>/schedule/<int:item_index>")
@api_events_bp.patch("/events/<string:event_id>/plans/<string:plan_id>/schedule/<int:item_index>")
@login_required
def api_update_schedule_item(event_id: str, plan_id: str, item_index: int):
    """Update an existing schedule item and rerun deterministic validation."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return json_error("INVALID_JSON", "Request body must be a valid JSON object.", 400)
    user = load_current_user()
    return _handle_workspace_mutation(
        lambda: update_schedule_item(event_id, plan_id, item_index, user.id, ScheduleItemInput(**body))
    )


@api_v1_bp.delete("/events/<string:event_id>/plans/<string:plan_id>/schedule/<int:item_index>")
@api_events_bp.delete("/events/<string:event_id>/plans/<string:plan_id>/schedule/<int:item_index>")
@login_required
def api_delete_schedule_item(event_id: str, plan_id: str, item_index: int):
    """Delete a schedule item and rerun deterministic validation."""
    body = request.get_json(silent=True) or {}
    expected_ts = body.get("expected_updated_at") if isinstance(body, dict) else None
    user = load_current_user()
    return _handle_workspace_mutation(
        lambda: delete_schedule_item(
            event_id, plan_id, item_index, user.id, expected_updated_at=expected_ts
        )
    )


@api_v1_bp.post("/events/<string:event_id>/plans/<string:plan_id>/schedule/reorder")
@api_events_bp.post("/events/<string:event_id>/plans/<string:plan_id>/schedule/reorder")
@login_required
def api_reorder_schedule_items(event_id: str, plan_id: str):
    """Reorder schedule items and rerun deterministic validation."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return json_error("INVALID_JSON", "Request body must be a valid JSON object.", 400)
    user = load_current_user()
    return _handle_workspace_mutation(
        lambda: reorder_schedule_items(event_id, plan_id, user.id, ScheduleReorderInput(**body))
    )


@api_v1_bp.patch("/events/<string:event_id>/plans/<string:plan_id>/budget/<int:item_index>")
@api_events_bp.patch("/events/<string:event_id>/plans/<string:plan_id>/budget/<int:item_index>")
@login_required
def api_update_budget_item(event_id: str, plan_id: str, item_index: int):
    """Update estimated/actual budget amounts using Decimal math and revalidate."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return json_error("INVALID_JSON", "Request body must be a valid JSON object.", 400)
    user = load_current_user()
    return _handle_workspace_mutation(
        lambda: update_budget_item(event_id, plan_id, item_index, user.id, BudgetItemPatchInput(**body))
    )


@api_v1_bp.post("/events/<string:event_id>/plans/<string:plan_id>/checklist")
@api_events_bp.post("/events/<string:event_id>/plans/<string:plan_id>/checklist")
@login_required
def api_add_checklist_task(event_id: str, plan_id: str):
    """Add a checklist task and revalidate."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return json_error("INVALID_JSON", "Request body must be a valid JSON object.", 400)
    user = load_current_user()
    return _handle_workspace_mutation(
        lambda: add_checklist_task(event_id, plan_id, user.id, ChecklistTaskInput(**body))
    )


@api_v1_bp.patch("/events/<string:event_id>/plans/<string:plan_id>/checklist/<int:item_index>")
@api_events_bp.patch("/events/<string:event_id>/plans/<string:plan_id>/checklist/<int:item_index>")
@login_required
def api_update_checklist_task(event_id: str, plan_id: str, item_index: int):
    """Edit checklist task fields and revalidate."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return json_error("INVALID_JSON", "Request body must be a valid JSON object.", 400)
    user = load_current_user()
    return _handle_workspace_mutation(
        lambda: update_checklist_task(event_id, plan_id, item_index, user.id, ChecklistTaskInput(**body))
    )


@api_v1_bp.patch("/events/<string:event_id>/plans/<string:plan_id>/checklist/<int:item_index>/status")
@api_events_bp.patch("/events/<string:event_id>/plans/<string:plan_id>/checklist/<int:item_index>/status")
@login_required
def api_update_checklist_task_status(event_id: str, plan_id: str, item_index: int):
    """Toggle checklist task status (todo | done | blocked)."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return json_error("INVALID_JSON", "Request body must be a valid JSON object.", 400)
    user = load_current_user()
    return _handle_workspace_mutation(
        lambda: update_checklist_task_status(
            event_id, plan_id, item_index, user.id, ChecklistTaskStatusInput(**body)
        )
    )


# ==============================================================================
# Increment 3: Vendor Management REST Endpoints
# ==============================================================================


@api_v1_bp.get("/events/<string:event_id>/vendors")
@api_events_bp.get("/events/<string:event_id>/vendors")
@login_required
def api_list_event_vendors(event_id: str):
    """List vendors for an owned event with budget integration & same-category comparison."""
    user = load_current_user()
    category = request.args.get("category")
    try:
        event = get_user_event(event_id, user.id)
        all_vendors = list_event_vendors(event.id, user.id)
        filtered = list_event_vendors(event.id, user.id, category=category) if category else all_vendors
        latest_plan = get_latest_event_plan(event.id, user.id)
    except DuplicateVendorError as exc:
        return json_error("DUPLICATE_VENDOR", str(exc), 409)
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)

    return (
        jsonify(
            {
                "data": {
                    "vendors": [v.to_dict() for v in filtered],
                    "count": len(filtered),
                    "budget_summary": compute_vendor_budget_summary(event, all_vendors, latest_plan),
                    "comparisons": group_vendors_for_comparison(all_vendors),
                }
            }
        ),
        200,
    )


@api_v1_bp.post("/events/<string:event_id>/vendors")
@api_events_bp.post("/events/<string:event_id>/vendors")
@login_required
def api_create_event_vendor(event_id: str):
    """Create a vendor record scoped to an owned event."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return json_error("INVALID_JSON", "Request body must be a valid JSON object.", 400)
    user = load_current_user()
    try:
        payload = VendorCreateInput(**body)
        vendor = create_event_vendor(event_id, user.id, payload)
    except ValidationError as exc:
        return json_error(
            "VALIDATION_ERROR",
            "Please correct the highlighted vendor details.",
            422,
            details=format_pydantic_errors(exc),
        )
    except DuplicateVendorError as exc:
        return json_error("DUPLICATE_VENDOR", str(exc), 409)
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)
    return jsonify({"data": {"vendor": vendor.to_dict()}}), 201


@api_v1_bp.get("/events/<string:event_id>/vendors/<string:vendor_id>")
@api_events_bp.get("/events/<string:event_id>/vendors/<string:vendor_id>")
@login_required
def api_get_event_vendor(event_id: str, vendor_id: str):
    """Retrieve a single vendor scoped to an owned event."""
    user = load_current_user()
    try:
        vendor = get_event_vendor(event_id, vendor_id, user.id)
    except (EventNotFoundError, EventPermissionError, VendorNotFoundError):
        return json_error("NOT_FOUND", "Vendor not found.", 404)
    return jsonify({"data": {"vendor": vendor.to_dict()}}), 200


@api_v1_bp.patch("/events/<string:event_id>/vendors/<string:vendor_id>")
@api_events_bp.patch("/events/<string:event_id>/vendors/<string:vendor_id>")
@login_required
def api_update_event_vendor(event_id: str, vendor_id: str):
    """Edit vendor details scoped to an owned event."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return json_error("INVALID_JSON", "Request body must be a valid JSON object.", 400)
    user = load_current_user()
    try:
        payload = VendorUpdateInput(**body)
        vendor = update_event_vendor(event_id, vendor_id, user.id, payload)
    except ValidationError as exc:
        return json_error(
            "VALIDATION_ERROR",
            "Please correct the highlighted vendor details.",
            422,
            details=format_pydantic_errors(exc),
        )
    except (EventNotFoundError, EventPermissionError, VendorNotFoundError):
        return json_error("NOT_FOUND", "Vendor not found.", 404)
    return jsonify({"data": {"vendor": vendor.to_dict()}}), 200


@api_v1_bp.patch("/events/<string:event_id>/vendors/<string:vendor_id>/quotation")
@api_events_bp.patch("/events/<string:event_id>/vendors/<string:vendor_id>/quotation")
@login_required
def api_update_vendor_quotation(event_id: str, vendor_id: str):
    """Update a vendor's quotation price, currency, or linked budget category."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return json_error("INVALID_JSON", "Request body must be a valid JSON object.", 400)
    user = load_current_user()
    try:
        payload = VendorQuotationInput(**body)
        vendor = update_vendor_quotation(event_id, vendor_id, user.id, payload)
    except ValidationError as exc:
        return json_error(
            "VALIDATION_ERROR",
            "Please provide valid quotation details.",
            422,
            details=format_pydantic_errors(exc),
        )
    except (EventNotFoundError, EventPermissionError, VendorNotFoundError):
        return json_error("NOT_FOUND", "Vendor not found.", 404)
    return jsonify({"data": {"vendor": vendor.to_dict()}}), 200


@api_v1_bp.patch("/events/<string:event_id>/vendors/<string:vendor_id>/status")
@api_events_bp.patch("/events/<string:event_id>/vendors/<string:vendor_id>/status")
@login_required
def api_update_vendor_status(event_id: str, vendor_id: str):
    """Update a vendor's booking status."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return json_error("INVALID_JSON", "Request body must be a valid JSON object.", 400)
    user = load_current_user()
    try:
        payload = VendorStatusInput(**body)
        vendor = update_vendor_status(event_id, vendor_id, user.id, payload)
    except ValidationError as exc:
        return json_error(
            "VALIDATION_ERROR",
            "Invalid booking status.",
            422,
            details=format_pydantic_errors(exc),
        )
    except (EventNotFoundError, EventPermissionError, VendorNotFoundError):
        return json_error("NOT_FOUND", "Vendor not found.", 404)
    return jsonify({"data": {"vendor": vendor.to_dict()}}), 200


@api_v1_bp.delete("/events/<string:event_id>/vendors/<string:vendor_id>")
@api_events_bp.delete("/events/<string:event_id>/vendors/<string:vendor_id>")
@login_required
def api_delete_event_vendor(event_id: str, vendor_id: str):
    """Delete a vendor scoped to an owned event."""
    user = load_current_user()
    try:
        delete_event_vendor(event_id, vendor_id, user.id)
    except (EventNotFoundError, EventPermissionError, VendorNotFoundError):
        return json_error("NOT_FOUND", "Vendor not found.", 404)
    return jsonify({"data": {"deleted": True, "vendor_id": vendor_id}}), 200


# ==============================================================================
# Increment 4: Event-Aware AI Assistant REST Endpoints
# ==============================================================================


@api_v1_bp.get("/events/<string:event_id>/assistant/messages")
@api_events_bp.get("/events/<string:event_id>/assistant/messages")
@login_required
def api_list_assistant_messages(event_id: str):
    """Retrieve persistent assistant conversation history for an owned event."""
    user = load_current_user()
    try:
        messages = list_assistant_messages(event_id, user.id)
    except DuplicateVendorError as exc:
        return json_error("DUPLICATE_VENDOR", str(exc), 409)
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)
    return jsonify({"data": {"messages": [m.to_dict() for m in messages], "count": len(messages)}}), 200


@api_v1_bp.post("/events/<string:event_id>/assistant/messages")
@api_events_bp.post("/events/<string:event_id>/assistant/messages")
@login_required
def api_send_assistant_message(event_id: str):
    """Send a question to the event-aware AI Assistant (rate-limited & bounded)."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return json_error("INVALID_JSON", "Request body must be a valid JSON object.", 400)

    user = load_current_user()
    rate_key = f"assistant:{user.id}:{event_id}"
    max_msgs = int(current_app.config.get("ASSISTANT_RATE_LIMIT_MAX", 20))
    window_s = int(current_app.config.get("ASSISTANT_RATE_LIMIT_WINDOW_SECONDS", 60))
    limited, retry_after = assistant_rate_limiter.is_limited(
        rate_key, max_attempts=max_msgs, window_seconds=window_s
    )
    if limited:
        return json_error(
            "RATE_LIMITED",
            "Too many assistant requests. Please wait a moment before sending another question.",
            429,
            headers={"Retry-After": str(retry_after)},
        )

    try:
        payload = AssistantMessageInput(**body)
    except ValidationError as exc:
        return json_error(
            "VALIDATION_ERROR",
            "Please enter a valid question (2 to 1000 characters).",
            422,
            details=format_pydantic_errors(exc),
        )

    assistant_rate_limiter.record_failure(rate_key, window_seconds=window_s)
    try:
        user_msg, assistant_msg = send_assistant_message(event_id, user.id, payload.message)
    except DuplicateVendorError as exc:
        return json_error("DUPLICATE_VENDOR", str(exc), 409)
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)
    except AIError as exc:
        code, status_code = map_ai_error_to_http(exc)
        return json_error(code, exc.user_message, status_code)

    return (
        jsonify(
            {
                "data": {
                    "user_message": user_msg.to_dict(),
                    "assistant_message": assistant_msg.to_dict(),
                }
            }
        ),
        201,
    )


@api_v1_bp.delete("/events/<string:event_id>/assistant/messages")
@api_events_bp.delete("/events/<string:event_id>/assistant/messages")
@login_required
def api_clear_assistant_messages(event_id: str):
    """Clear assistant conversation history for the current user and event."""
    user = load_current_user()
    try:
        deleted_count = clear_assistant_messages(event_id, user.id)
    except DuplicateVendorError as exc:
        return json_error("DUPLICATE_VENDOR", str(exc), 409)
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)
    return jsonify({"data": {"cleared": True, "deleted_count": deleted_count}}), 200


@api_v1_bp.post("/events/<string:event_id>/assistant/proposals/<string:message_id>/confirm")
@api_events_bp.post("/events/<string:event_id>/assistant/proposals/<string:message_id>/confirm")
@login_required
def api_confirm_assistant_proposal(event_id: str, message_id: str):
    """Explicitly confirm and apply a pending assistant action proposal."""
    user = load_current_user()
    try:
        updated_msg, updated_plan = confirm_assistant_proposal(event_id, message_id, user.id)
    except (EventNotFoundError, EventPermissionError, AssistantMessageNotFoundError):
        return json_error("NOT_FOUND", "Proposal or event not found.", 404)
    except PlanConflictError as exc:
        return json_error("PLAN_CONFLICT", str(exc), 409)
    except (AssistantProposalError, PlanValidationError, PlanItemNotFoundError) as exc:
        return json_error("VALIDATION_ERROR", str(exc), 422)
    return (
        jsonify(
            {
                "data": {
                    "assistant_message": updated_msg.to_dict(),
                    "plan": updated_plan.to_dict(),
                }
            }
        ),
        200,
    )


# ==============================================================================
# Increment 5: Agent Review, AI Decision Room & Version Comparison Endpoints
# ==============================================================================


@api_v1_bp.get("/events/<string:event_id>/decision-room")
@api_events_bp.get("/events/<string:event_id>/decision-room")
@login_required
def api_get_decision_room(event_id: str):
    """Read-only Decision Room timeline, issue explorer, comparisons, and sanitized logs."""
    user = load_current_user()
    plan_id = request.args.get("plan_id")
    run_id = request.args.get("run_id")
    try:
        event = get_user_event(event_id, user.id)
        plan = get_event_plan(event.id, plan_id, user.id) if plan_id else get_latest_event_plan(event.id, user.id)
        if run_id:
            run = get_event_agent_run(event.id, run_id, user.id)
        elif plan and plan.agent_run_id:
            run = get_event_agent_run(event.id, plan.agent_run_id, user.id)
        else:
            runs = list_event_agent_runs(event.id, user.id)
            run = runs[0] if runs else None
    except (EventNotFoundError, EventPermissionError, EventPlanNotFoundError, AgentRunNotFoundError):
        return json_error("NOT_FOUND", "Event, plan, or run not found.", 404)

    payload = build_decision_room_payload(event, run=run, plan=plan)
    return jsonify({"data": {"decision_room": payload}}), 200


@api_v1_bp.get("/events/<string:event_id>/plans/compare")
@api_events_bp.get("/events/<string:event_id>/plans/compare")
@login_required
def api_compare_event_plans(event_id: str):
    """Read-only comparison between two historical EventPlan versions for an owned event."""
    user = load_current_user()
    base_id = request.args.get("base", "").strip()
    target_id = request.args.get("target", "").strip()
    if not base_id or not target_id:
        return json_error("VALIDATION_ERROR", "Both 'base' and 'target' plan IDs are required.", 422)

    try:
        event = get_user_event(event_id, user.id)
        base_plan = get_event_plan(event.id, base_id, user.id)
        target_plan = get_event_plan(event.id, target_id, user.id)
    except (EventNotFoundError, EventPermissionError, EventPlanNotFoundError):
        return json_error("NOT_FOUND", "Event or plan version not found.", 404)

    comparison = compare_plan_versions(base_plan, target_plan)
    return jsonify({"data": {"comparison": comparison}}), 200


@api_v1_bp.get("/events/<string:event_id>/plans/<string:plan_id>")
@api_events_bp.get("/events/<string:event_id>/plans/<string:plan_id>")
@login_required
def api_get_event_plan(event_id: str, plan_id: str):
    """Retrieve a specific generated plan version for an owned event."""
    user = load_current_user()
    try:
        plan = get_event_plan(event_id, plan_id, user.id)
    except (EventNotFoundError, EventPermissionError, EventPlanNotFoundError):
        return json_error("NOT_FOUND", "Event plan not found.", 404)

    return jsonify({"data": {"plan": plan.to_dict()}}), 200


# ==============================================================================
# Agent Trio 2.0: Impact, Restore, Vendor Quote Extraction, Brainstorming,
# Exports, Sharing, Risk Intelligence, What-If Simulator & Approvals
# ==============================================================================


@api_v1_bp.post("/events/<string:event_id>/plans/<string:plan_id>/schedule/impact")
@api_events_bp.post("/events/<string:event_id>/plans/<string:plan_id>/schedule/impact")
@login_required
def api_preview_schedule_impact(event_id: str, plan_id: str):
    """Preview downstream schedule items affected by a proposed timing change."""
    from app.services.plan_workspace_service import (
        PlanItemNotFoundError,
        PlanValidationError,
        preview_schedule_impact,
    )

    body = request.get_json(silent=True) or {}
    try:
        idx = int(body.get("item_index", -1))
        new_start = int(body.get("start_offset_minutes", 0))
        new_dur = int(body.get("duration_minutes", 30))
    except (TypeError, ValueError):
        return json_error("VALIDATION_ERROR", "item_index, start_offset_minutes, and duration_minutes must be integers.", 422)

    user = load_current_user()
    try:
        impact = preview_schedule_impact(
            event_id,
            plan_id,
            user.id,
            item_index=idx,
            new_start_offset_minutes=new_start,
            new_duration_minutes=new_dur,
        )
    except (EventNotFoundError, EventPermissionError, EventPlanNotFoundError, PlanItemNotFoundError):
        return json_error("NOT_FOUND", "Event, plan, or schedule item not found.", 404)
    except PlanValidationError as exc:
        return json_error("VALIDATION_ERROR", str(exc), 422)
    return jsonify({"data": {"impact": impact}}), 200


@api_v1_bp.post("/events/<string:event_id>/plans/<string:plan_id>/checklist/<int:item_index>/delay-impact")
@api_events_bp.post("/events/<string:event_id>/plans/<string:plan_id>/checklist/<int:item_index>/delay-impact")
@login_required
def api_preview_checklist_delay_impact(event_id: str, plan_id: str, item_index: int):
    """Preview downstream tasks impacted if a checklist task is delayed."""
    from app.services.plan_workspace_service import PlanItemNotFoundError, preview_checklist_delay_impact

    body = request.get_json(silent=True) or {}
    try:
        delay_days = max(0, int(body.get("delay_days", 1)))
    except (TypeError, ValueError):
        return json_error("VALIDATION_ERROR", "delay_days must be a non-negative integer.", 422)

    user = load_current_user()
    try:
        impact = preview_checklist_delay_impact(
            event_id, plan_id, user.id, task_index=item_index, delay_days=delay_days
        )
    except (EventNotFoundError, EventPermissionError, EventPlanNotFoundError, PlanItemNotFoundError):
        return json_error("NOT_FOUND", "Event, plan, or checklist task not found.", 404)
    return jsonify({"data": {"impact": impact}}), 200


@api_v1_bp.post("/events/<string:event_id>/plans/<string:plan_id>/restore")
@api_events_bp.post("/events/<string:event_id>/plans/<string:plan_id>/restore")
@login_required
def api_restore_plan_version(event_id: str, plan_id: str):
    """Restore a historical EventPlan version as a new current version."""
    from app.services.plan_workspace_service import restore_plan_version

    user = load_current_user()
    try:
        restored = restore_plan_version(event_id, plan_id, user.id)
    except (EventNotFoundError, EventPermissionError, EventPlanNotFoundError):
        return json_error("NOT_FOUND", "Event or plan version not found.", 404)
    return jsonify({"data": {"plan": restored.to_dict()}}), 201


@api_v1_bp.post("/events/<string:event_id>/vendors/extract-quote")
@api_events_bp.post("/events/<string:event_id>/vendors/extract-quote")
@login_required
def api_extract_vendor_quote(event_id: str):
    """Safely extract vendor quote fields from uploaded text file (.txt/.md/.csv) or pasted text."""
    from app.services.vendor_service import extract_vendor_quote

    user = load_current_user()
    quote_text = ""
    source_name = "pasted_quote.txt"

    if request.files and "quote_file" in request.files:
        f = request.files["quote_file"]
        fname = (f.filename or "").strip()
        ext = fname.rsplit(".", 1)[-1].lower() if "." in fname else ""
        if ext not in ("txt", "md", "csv"):
            return json_error("VALIDATION_ERROR", "Only .txt, .md, and .csv quote files are supported.", 422)
        raw_bytes = f.read(524289)
        if len(raw_bytes) > 524288:
            return json_error("VALIDATION_ERROR", "Quote file exceeds the 512 KB limit.", 422)
        try:
            quote_text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            return json_error("VALIDATION_ERROR", "Quote file must be valid UTF-8 text.", 422)
        source_name = fname[:160] or source_name
    else:
        body = request.get_json(silent=True) or {}
        quote_text = str(body.get("quote_text") or "")
        source_name = str(body.get("source_filename") or source_name)[:160]

    try:
        validated = VendorQuoteExtractionInput(quote_text=quote_text, source_filename=source_name)
        extracted = extract_vendor_quote(
            event_id,
            user.id,
            quote_text=validated.quote_text,
            source_filename=validated.source_filename,
        )
    except ValidationError as exc:
        return json_error("VALIDATION_ERROR", "Invalid quote input.", 422, details=format_pydantic_errors(exc))
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)
    except AIError as exc:
        code, status_code = map_ai_error_to_http(exc)
        return json_error(code, exc.user_message, status_code)

    return jsonify({"data": {"extracted_quote": extracted}}), 200


@api_v1_bp.post("/events/<string:event_id>/vendors/<string:vendor_id>/decision")
@api_events_bp.post("/events/<string:event_id>/vendors/<string:vendor_id>/decision")
@login_required
def api_record_vendor_decision(event_id: str, vendor_id: str):
    """Record accept, reject, or verify_quote decision for an owned vendor."""
    from app.services.vendor_service import VendorNotFoundError, record_vendor_decision

    body = request.get_json(silent=True) or {}
    try:
        payload = VendorDecisionInput(**body)
    except ValidationError as exc:
        return json_error("VALIDATION_ERROR", "Invalid vendor decision.", 422, details=format_pydantic_errors(exc))

    user = load_current_user()
    try:
        vendor = record_vendor_decision(
            event_id, vendor_id, user.id, action=payload.action, note=payload.note
        )
    except (EventNotFoundError, EventPermissionError, VendorNotFoundError):
        return json_error("NOT_FOUND", "Vendor or event not found.", 404)

    return jsonify({"data": {"vendor": vendor.to_dict()}}), 200


@api_v1_bp.post("/events/<string:event_id>/assistant/brainstorm")
@api_events_bp.post("/events/<string:event_id>/assistant/brainstorm")
@login_required
def api_brainstorm_event_ideas(event_id: str):
    """Generate AI brainstorming ideas grounded in event context."""
    from app.services.assistant_service import brainstorm_event_ideas

    user = load_current_user()
    rate_key = f"assistant:{user.id}:{event_id}"
    max_msgs = int(current_app.config.get("ASSISTANT_RATE_LIMIT_MAX", 20))
    window_s = int(current_app.config.get("ASSISTANT_RATE_LIMIT_WINDOW_SECONDS", 60))
    limited, retry_after = assistant_rate_limiter.is_limited(
        rate_key, max_attempts=max_msgs, window_seconds=window_s
    )
    if limited:
        return json_error("RATE_LIMITED", "Too many assistant requests. Please wait.", 429, headers={"Retry-After": str(retry_after)})
    assistant_rate_limiter.record_failure(rate_key, window_seconds=window_s)

    body = request.get_json(silent=True) or {}
    category = str(body.get("category") or "themes")
    custom_focus = str(body.get("custom_focus") or "")
    try:
        count = int(body.get("count", 3))
    except (TypeError, ValueError):
        count = 3

    try:
        ideas = brainstorm_event_ideas(
            event_id, user.id, category=category, custom_focus=custom_focus, count=count
        )
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)
    except AIError as exc:
        code, status_code = map_ai_error_to_http(exc)
        return json_error(code, exc.user_message, status_code)

    return jsonify({"data": {"brainstorm": ideas}}), 200


@api_v1_bp.get("/events/<string:event_id>/exports/schedule.md")
@api_events_bp.get("/events/<string:event_id>/exports/schedule.md")
@login_required
def api_export_schedule_md(event_id: str):
    """Download event schedule as Markdown."""
    from app.services.reporting_service import export_schedule_markdown

    user = load_current_user()
    try:
        event = get_user_event(event_id, user.id)
        plan = get_latest_event_plan(event.id, user.id)
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)
    content = export_schedule_markdown(event, plan)
    return Response(
        content,
        mimetype="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="event-{event.id}-schedule.md"'},
    )


@api_v1_bp.get("/events/<string:event_id>/exports/schedule.ics")
@api_events_bp.get("/events/<string:event_id>/exports/schedule.ics")
@login_required
def api_export_schedule_ics(event_id: str):
    """Download event schedule as RFC 5545 .ics calendar."""
    from app.services.reporting_service import export_schedule_ics

    user = load_current_user()
    try:
        event = get_user_event(event_id, user.id)
        plan = get_latest_event_plan(event.id, user.id)
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)
    content = export_schedule_ics(event, plan)
    return Response(
        content,
        mimetype="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="event-{event.id}-schedule.ics"'},
    )


@api_v1_bp.get("/events/<string:event_id>/exports/budget.csv")
@api_events_bp.get("/events/<string:event_id>/exports/budget.csv")
@login_required
def api_export_budget_csv(event_id: str):
    """Download event budget as CSV."""
    from app.services.reporting_service import export_budget_csv

    user = load_current_user()
    try:
        event = get_user_event(event_id, user.id)
        plan = get_latest_event_plan(event.id, user.id)
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)
    content = export_budget_csv(event, plan)
    return Response(
        content,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="event-{event.id}-budget.csv"'},
    )


@api_v1_bp.get("/events/<string:event_id>/exports/checklist.csv")
@api_events_bp.get("/events/<string:event_id>/exports/checklist.csv")
@login_required
def api_export_checklist_csv(event_id: str):
    """Download event checklist as CSV."""
    from app.services.reporting_service import export_checklist_csv

    user = load_current_user()
    try:
        event = get_user_event(event_id, user.id)
        plan = get_latest_event_plan(event.id, user.id)
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)
    content = export_checklist_csv(event, plan)
    return Response(
        content,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="event-{event.id}-checklist.csv"'},
    )


@api_v1_bp.get("/events/<string:event_id>/exports/checklist.ics")
@api_events_bp.get("/events/<string:event_id>/exports/checklist.ics")
@login_required
def api_export_checklist_ics(event_id: str):
    """Download event checklist deadlines as .ics."""
    from app.services.reporting_service import export_checklist_ics

    user = load_current_user()
    try:
        event = get_user_event(event_id, user.id)
        plan = get_latest_event_plan(event.id, user.id)
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)
    content = export_checklist_ics(event, plan)
    return Response(
        content,
        mimetype="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="event-{event.id}-checklist.ics"'},
    )


@api_v1_bp.get("/events/<string:event_id>/exports/report.pdf")
@api_events_bp.get("/events/<string:event_id>/exports/report.pdf")
@login_required
def api_export_complete_report_pdf(event_id: str):
    """Download the complete authoritative multi-page Event Report PDF."""
    from app.services.pdf_report_service import (
        build_complete_event_dossier,
        generate_complete_event_pdf,
        sanitize_pdf_filename,
    )

    user = load_current_user()
    try:
        dossier = build_complete_event_dossier(event_id, user.id)
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)

    try:
        pdf_bytes = generate_complete_event_pdf(dossier)
    except Exception:
        current_app.logger.exception("Complete PDF generation failed for event=%s", event_id)
        return json_error("PDF_GENERATION_FAILED", "Could not generate the PDF report right now.", 500)

    filename = sanitize_pdf_filename(str(dossier["event"].get("title") or "event"))
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@api_v1_bp.get("/events/<string:event_id>/report")
@api_events_bp.get("/events/<string:event_id>/report")
@login_required
def api_get_event_report(event_id: str):
    """Return full event summary report JSON."""
    from app.services.reporting_service import build_event_report

    user = load_current_user()
    try:
        report = build_event_report(event_id, user.id)
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)
    return jsonify({"data": {"report": report}}), 200


@api_v1_bp.post("/events/<string:event_id>/share")
@api_events_bp.post("/events/<string:event_id>/share")
@login_required
def api_create_share_link(event_id: str):
    """Create a server-side access-controlled read-only share link."""
    from app.services.reporting_service import create_share_link

    body = request.get_json(silent=True) or {}
    try:
        expires_days = int(body.get("expires_days", 7))
    except (TypeError, ValueError):
        expires_days = 7

    user = load_current_user()
    try:
        share = create_share_link(event_id, user.id, expires_days=expires_days)
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)
    share["share_url"] = url_for("web.shared_event_page", token=share["token"], _external=False)
    return jsonify({"data": {"share": share}}), 201


@api_v1_bp.delete("/events/<string:event_id>/share")
@api_events_bp.delete("/events/<string:event_id>/share")
@login_required
def api_revoke_share_link(event_id: str):
    """Revoke all active share links for an owned event."""
    from app.services.reporting_service import revoke_share_link

    user = load_current_user()
    try:
        revoked_count = revoke_share_link(event_id, user.id)
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)
    return jsonify({"data": {"revoked_count": revoked_count}}), 200


@api_v1_bp.get("/events/<string:event_id>/intelligence")
@api_events_bp.get("/events/<string:event_id>/intelligence")
@login_required
def api_get_event_intelligence(event_id: str):
    """Return Risk Intelligence, Final Cost Forecast, and Human Approvals for an owned event."""
    from app.services.intelligence_service import analyze_event_risks, forecast_final_cost, list_event_approvals
    from app.services.vendor_service import list_event_vendors

    user = load_current_user()
    try:
        event = get_user_event(event_id, user.id)
        plan = get_latest_event_plan(event.id, user.id)
        vendors = list_event_vendors(event.id, user.id)
        approvals = list_event_approvals(event.id, user.id)
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)

    return (
        jsonify(
            {
                "data": {
                    "risks": analyze_event_risks(event, plan, vendors),
                    "forecast": forecast_final_cost(event, plan, vendors),
                    "approvals": approvals,
                }
            }
        ),
        200,
    )


@api_v1_bp.post("/events/<string:event_id>/simulate")
@api_events_bp.post("/events/<string:event_id>/simulate")
@login_required
def api_simulate_what_if(event_id: str):
    """Run an isolated What-If scenario simulation without modifying stored Event or EventPlan."""
    from app.services.intelligence_service import simulate_what_if

    body = request.get_json(silent=True) or {}
    try:
        guest_delta = int(body.get("guest_count_delta", 0))
        budget_delta = Decimal(str(body.get("budget_delta", "0.00")))
        duration_delta = int(body.get("duration_days_delta", 0))
        contingency_pct = int(body.get("contingency_percent", 10))
    except Exception:
        return json_error("VALIDATION_ERROR", "Invalid simulation parameters.", 422)

    user = load_current_user()
    try:
        event = get_user_event(event_id, user.id)
        plan = get_latest_event_plan(event.id, user.id)
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)

    sim = simulate_what_if(
        event,
        plan,
        guest_count_delta=guest_delta,
        budget_delta=budget_delta,
        duration_days_delta=duration_delta,
        contingency_percent=contingency_pct,
    )
    return jsonify({"data": {"simulation": sim}}), 200


@api_v1_bp.get("/events/<string:event_id>/approvals")
@api_events_bp.get("/events/<string:event_id>/approvals")
@login_required
def api_list_approvals(event_id: str):
    """List auditable human approval records for an owned event."""
    from app.services.intelligence_service import list_event_approvals

    user = load_current_user()
    try:
        approvals = list_event_approvals(event_id, user.id)
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)
    return jsonify({"data": {"approvals": approvals}}), 200


@api_v1_bp.post("/events/<string:event_id>/approvals")
@api_events_bp.post("/events/<string:event_id>/approvals")
@login_required
def api_create_approval(event_id: str):
    """Record an explicit human approval decision with authenticated identity and timestamp."""
    from app.services.intelligence_service import record_human_approval

    body = request.get_json(silent=True) or {}
    action_type = str(body.get("action_type") or "").strip()
    summary = str(body.get("summary") or "").strip()
    if len(action_type) < 2 or len(summary) < 4:
        return json_error("VALIDATION_ERROR", "action_type and summary are required.", 422)

    user = load_current_user()
    try:
        record = record_human_approval(
            event_id,
            user.id,
            user.full_name,
            action_type=action_type,
            summary=summary,
            metadata=body.get("metadata") if isinstance(body.get("metadata"), dict) else None,
        )
    except (EventNotFoundError, EventPermissionError):
        return json_error("NOT_FOUND", "Event not found.", 404)
    return jsonify({"data": {"approval": record}}), 201
