"""Browser-facing HTML routes for Phase 1 foundation."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from zoneinfo import available_timezones

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from pydantic import ValidationError

from app.schemas.auth import (
    LoginInput,
    PasswordChangeInput,
    ProfileUpdateInput,
    RegisterInput,
    format_pydantic_errors,
)
from app.schemas.event import (
    EVENT_TYPE_LABELS,
    EVENT_TYPES,
    EventCreateInput,
    EventUpdateInput,
)
from app.security.decorators import (
    anonymous_only,
    is_safe_redirect_url,
    load_current_user,
    login_required,
)
from app.security.rate_limit import login_rate_limiter
from app.ai.key_pool import build_key_pools_from_config
from app.services.ai_orchestrator import (
    get_latest_event_plan,
    is_ai_configured,
    list_event_agent_runs,
    list_event_plans,
    recover_stale_runs_for_event,
    start_event_planning_async,
)
from app.services.vendor_service import list_event_vendors
from app.services.auth_service import (
    DuplicateEmailError,
    InvalidCredentialsError,
    authenticate_user,
    change_user_password,
    register_user,
    update_user_profile,
)
from app.services.event_service import (
    DuplicateEventError,
    EventNotFoundError,
    EventPermissionError,
    create_event,
    delete_event,
    get_user_event,
    list_user_events,
    update_event,
)

web_bp = Blueprint("web", __name__)

_COMMON_TIMEZONES = sorted(
    {
        "UTC",
        "America/New_York",
        "America/Chicago",
        "America/Denver",
        "America/Los_Angeles",
        "Europe/London",
        "Europe/Berlin",
        "Asia/Kolkata",
        "Asia/Singapore",
        "Asia/Tokyo",
        "Australia/Sydney",
    }
    | (available_timezones() & {"UTC"})
)


def _client_rate_limit_key(email: str) -> str:
    ip_addr = request.remote_addr or "unknown"
    return f"login:{ip_addr}:{email.strip().lower()}"


@web_bp.get("/")
def index():
    """Public Agent Trio homepage."""
    return render_template("home/index.html")


@web_bp.get("/terms")
def terms():
    """Terms and Conditions page."""
    return render_template("pages/terms.html")


@web_bp.get("/privacy")
def privacy():
    """Privacy Policy page."""
    return render_template("pages/privacy.html")


@web_bp.get("/cookies")
def cookies():
    """Cookie Policy page."""
    return render_template("pages/cookies.html")


@web_bp.get("/security")
def security_page():
    """Security and Trust overview page."""
    return render_template("pages/security.html")


@web_bp.get("/faq")
def faq():
    """Help Center and Frequently Asked Questions page."""
    return render_template("pages/faq.html")


@web_bp.get("/roadmap")
def roadmap():
    """Customer-facing Product Roadmap page."""
    return render_template("pages/roadmap.html")


@web_bp.route("/register", methods=["GET", "POST"])
@anonymous_only
def register():
    """User registration screen and form handler."""
    form_errors: dict[str, str] = {}
    form_data = {
        "full_name": "",
        "email": "",
        "timezone": "UTC",
    }

    if request.method == "POST":
        form_data = {
            "full_name": request.form.get("full_name", "").strip(),
            "email": request.form.get("email", "").strip(),
            "timezone": request.form.get("timezone", "UTC").strip() or "UTC",
        }
        try:
            payload = RegisterInput(
                full_name=form_data["full_name"],
                email=form_data["email"],
                password=request.form.get("password", ""),
                confirm_password=request.form.get("confirm_password", ""),
                timezone=form_data["timezone"],
            )
            user = register_user(payload)
            session.clear()
            session["user_id"] = str(user.id)
            session.permanent = True
            current_app.logger.info("New user account registered id=%s", user.id)
            flash("Welcome to Agent Trio! Your account is ready.", "success")
            return redirect(url_for("web.dashboard"))
        except ValidationError as exc:
            form_errors = format_pydantic_errors(exc)
        except DuplicateEmailError as exc:
            form_errors["email"] = str(exc)

    return render_template(
        "auth/register.html",
        form_errors=form_errors,
        form_data=form_data,
        timezones=_COMMON_TIMEZONES,
    )


@web_bp.route("/login", methods=["GET", "POST"])
@anonymous_only
def login():
    """User login screen and form handler with rate limiting."""
    form_errors: dict[str, str] = {}
    email_value = ""
    next_url = request.args.get("next") or request.form.get("next")

    if request.method == "POST":
        email_value = request.form.get("email", "").strip()
        rate_key = _client_rate_limit_key(email_value)
        max_attempts = current_app.config["LOGIN_RATE_LIMIT_MAX_ATTEMPTS"]
        window_seconds = current_app.config["LOGIN_RATE_LIMIT_WINDOW_SECONDS"]

        limited, retry_after = login_rate_limiter.is_limited(
            rate_key,
            max_attempts=max_attempts,
            window_seconds=window_seconds,
        )
        if limited:
            flash(
                f"Too many failed login attempts. Please wait {retry_after} seconds and try again.",
                "error",
            )
            return (
                render_template(
                    "auth/login.html",
                    form_errors=form_errors,
                    email_value=email_value,
                    next_url=next_url,
                ),
                429,
            )

        try:
            payload = LoginInput(
                email=email_value,
                password=request.form.get("password", ""),
            )
            user = authenticate_user(payload)
            login_rate_limiter.clear(rate_key)
            session.clear()
            session["user_id"] = str(user.id)
            session.permanent = True
            current_app.logger.info("User signed in id=%s", user.id)
            flash("Signed in successfully.", "success")
            if is_safe_redirect_url(next_url):
                return redirect(next_url)
            return redirect(url_for("web.dashboard"))
        except ValidationError as exc:
            form_errors = format_pydantic_errors(exc)
        except InvalidCredentialsError as exc:
            login_rate_limiter.record_failure(rate_key, window_seconds=window_seconds)
            flash(str(exc), "error")
            return (
                render_template(
                    "auth/login.html",
                    form_errors=form_errors,
                    email_value=email_value,
                    next_url=next_url,
                ),
                401,
            )

    return render_template(
        "auth/login.html",
        form_errors=form_errors,
        email_value=email_value,
        next_url=next_url,
    )


@web_bp.post("/logout")
def logout():
    """Terminate current user session."""
    user = load_current_user()
    if user is not None:
        current_app.logger.info("User signed out id=%s", user.id)
    session.clear()
    flash("You have been signed out.", "info")
    return redirect(url_for("web.login"))


_CURRENCY_SYMBOLS: dict[str, str] = {
    "USD": "$",
    "EUR": "€",
    "GBP": "£",
    "INR": "₹",
    "JPY": "¥",
    "CAD": "CA$",
    "AUD": "A$",
}


def _format_currency_total(currency_code: str, amount: Decimal) -> str:
    symbol = _CURRENCY_SYMBOLS.get(currency_code, "")
    return f"{currency_code} {symbol}{amount:,.2f}"


@web_bp.get("/dashboard")
@login_required
def dashboard():
    """Authenticated Phase 2 Event Dashboard."""
    user = load_current_user()
    events = list_user_events(user.id)
    total_guests = sum(event.guest_count for event in events)

    totals_by_currency: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    for event in events:
        totals_by_currency[event.currency] += Decimal(event.budget_total)

    budget_totals = [
        {
            "currency": code,
            "amount": f"{amount:.2f}",
            "display": _format_currency_total(code, amount),
        }
        for code, amount in sorted(totals_by_currency.items())
    ]

    stats = {
        "event_count": len(events),
        "total_guests": total_guests,
        "budget_totals": budget_totals,
    }
    from app.services.intelligence_service import build_command_center

    command_center = build_command_center(user.id)
    return render_template(
        "dashboard/index.html",
        user=user,
        events=events,
        stats=stats,
        command_center=command_center,
        event_type_labels=EVENT_TYPE_LABELS,
    )


@web_bp.get("/events")
@login_required
def events_list():
    """Alias route for the Event Dashboard."""
    return dashboard()


def _load_owned_event_for_html(event_id: str, user_id):
    try:
        return get_user_event(event_id, user_id)
    except (EventNotFoundError, EventPermissionError):
        abort(404)


def _parse_csv_tags(raw: str) -> list[str]:
    return [item.strip() for item in (raw or "").split(",") if item.strip()]


def _extract_event_form_data(form) -> dict[str, Any]:
    priorities_list = [p.strip() for p in form.getlist("priorities") if p.strip()]
    priorities_text = _parse_csv_tags(form.get("priorities_text", ""))
    merged_priorities = list(dict.fromkeys(priorities_list + priorities_text))
    return {
        "title": form.get("title", "").strip(),
        "description": form.get("description", "").strip(),
        "event_type": form.get("event_type", "conference").strip(),
        "custom_event_type": form.get("custom_event_type", "").strip(),
        "event_date": form.get("event_date", "").strip(),
        "end_date": form.get("end_date", "").strip(),
        "start_time": form.get("start_time", "").strip(),
        "end_time": form.get("end_time", "").strip(),
        "duration_minutes": form.get("duration_minutes", "").strip(),
        "timezone": form.get("timezone", "UTC").strip() or "UTC",
        "location": form.get("location", "").strip(),
        "guest_count": form.get("guest_count", "").strip(),
        "budget_total": form.get("budget_total", "").strip(),
        "currency": (form.get("currency", "USD").strip() or "USD").upper(),
        "style_vibe": form.get("style_vibe", "").strip(),
        "priorities": merged_priorities,
        "special_requirements_text": form.get("special_requirements", "").strip(),
        "special_requirements": _parse_csv_tags(form.get("special_requirements", "")),
    }


@web_bp.route("/events/new", methods=["GET", "POST"])
@login_required
def event_new():
    """Create a new personal event."""
    user = load_current_user()
    form_errors: dict[str, str] = {}
    form_data = {
        "title": "",
        "description": "",
        "event_type": "conference",
        "event_date": "",
        "end_date": "",
        "start_time": "",
        "end_time": "",
        "duration_minutes": "",
        "timezone": user.timezone or "UTC",
        "location": "",
        "guest_count": "",
        "budget_total": "",
        "currency": current_app.config.get("DEFAULT_EVENT_CURRENCY", "INR") or "INR",
        "style_vibe": "",
        "custom_event_type": "",
        "priorities": [],
        "special_requirements_text": "",
    }

    if request.method == "POST":
        form_data = _extract_event_form_data(request.form)
        default_tz = user.timezone or current_app.config.get("DEFAULT_EVENT_TIMEZONE", "UTC") or "UTC"
        default_currency = current_app.config.get("DEFAULT_EVENT_CURRENCY", "INR") or "INR"
        effective_end_date = form_data["end_date"] or form_data["event_date"] or None
        raw_tz = (request.form.get("timezone") or "").strip()
        raw_currency = (request.form.get("currency") or "").strip().upper()
        try:
            payload = EventCreateInput(
                title=form_data["title"],
                description=form_data["description"],
                event_type=form_data["event_type"],
                event_date=form_data["event_date"] or None,
                end_date=effective_end_date,
                start_time=form_data["start_time"] or "00:00",
                end_time=form_data["end_time"] or "23:59",
                duration_minutes=form_data["duration_minutes"] or None,
                timezone=raw_tz or default_tz,
                location=form_data["location"],
                guest_count=form_data["guest_count"],
                budget_total=form_data["budget_total"],
                currency=raw_currency or default_currency,
                style_vibe=form_data.get("style_vibe", ""),
                custom_event_type=form_data.get("custom_event_type", ""),
                priorities=list(form_data.get("priorities") or []),
                special_requirements=list(form_data.get("special_requirements") or []),
            )
            event = create_event(user.id, payload)
            current_app.logger.info("Event created via UI id=%s owner=%s", event.id, user.id)
            if is_ai_configured(current_app.config) and current_app.config.get(
                "AI_AUTO_START_ON_CREATE", True
            ):
                try:
                    start_event_planning_async(event.id, user.id)
                    flash(
                        "Event created. Mastermind, Workhorse, and Devil's Advocate have started building your plan.",
                        "success",
                    )
                except Exception:
                    current_app.logger.warning(
                        "Auto-start AI planning dispatch failed for event=%s",
                        event.id,
                    )
                    flash("Event created successfully.", "success")
            else:
                flash("Event created successfully.", "success")
            return redirect(url_for("web.event_detail", event_id=event.id))
        except ValidationError as exc:
            form_errors = format_pydantic_errors(exc)
        except DuplicateEventError as exc:
            form_errors["title"] = str(exc)

    return render_template(
        "events/form.html",
        user=user,
        is_edit=False,
        event=None,
        form_data=form_data,
        form_errors=form_errors,
        event_types=EVENT_TYPES,
        timezones=_COMMON_TIMEZONES,
    )


@web_bp.get("/events/<string:event_id>")
@login_required
def event_detail(event_id: str):
    """Display details and AI Planning Studio for an owned event."""
    user = load_current_user()
    event = _load_owned_event_for_html(event_id, user.id)
    recover_stale_runs_for_event(event.id, user.id)
    run_history = list_event_agent_runs(event.id, user.id)
    latest_run = run_history[0] if run_history else None
    latest_plan = get_latest_event_plan(event.id, user.id)
    plan_versions = list_event_plans(event.id, user.id)
    vendors = list_event_vendors(event.id, user.id)
    pools = build_key_pools_from_config(current_app.config)
    ai_ready = bool(
        pools["gemini"].has_any_keys()
        or ((current_app.config.get("GROQ_MODEL") or "").strip() and pools["groq"].has_any_keys())
    )
    from app.services.pdf_report_service import build_complete_event_dossier

    dossier = build_complete_event_dossier(event.id, user.id)
    return render_template(
        "events/detail.html",
        user=user,
        event=event,
        event_type_labels=EVENT_TYPE_LABELS,
        run_history=run_history,
        latest_run=latest_run,
        latest_plan=latest_plan,
        plan_versions=plan_versions,
        vendor_count=len(vendors),
        ai_ready=ai_ready,
        dossier=dossier,
    )


@web_bp.route("/events/<string:event_id>/edit", methods=["GET", "POST"])
@login_required
def event_edit(event_id: str):
    """Edit an owned event (supports past and multi-day events)."""
    user = load_current_user()
    event = _load_owned_event_for_html(event_id, user.id)
    form_errors: dict[str, str] = {}

    local_start = event.local_start
    local_end = event.local_end
    form_data = {
        "title": event.title,
        "description": event.description,
        "event_type": event.event_type,
        "event_date": local_start.strftime("%Y-%m-%d"),
        "end_date": local_end.strftime("%Y-%m-%d"),
        "start_time": local_start.strftime("%H:%M"),
        "end_time": local_end.strftime("%H:%M"),
        "duration_minutes": "",
        "timezone": event.timezone,
        "location": event.location,
        "guest_count": str(event.guest_count),
        "budget_total": f"{event.budget_total:.2f}",
        "currency": event.currency,
        "style_vibe": event.style_vibe,
        "custom_event_type": event.custom_event_type,
        "priorities": list(event.priorities or []),
        "special_requirements_text": ", ".join(event.special_requirements or []),
    }

    if request.method == "POST":
        form_data = _extract_event_form_data(request.form)
        try:
            payload = EventUpdateInput(
                title=form_data["title"],
                description=form_data["description"],
                event_type=form_data["event_type"],
                event_date=form_data["event_date"] or None,
                end_date=form_data["end_date"] or None,
                start_time=form_data["start_time"] or None,
                end_time=form_data["end_time"] or None,
                duration_minutes=form_data["duration_minutes"] or None,
                timezone=form_data["timezone"],
                location=form_data["location"],
                guest_count=form_data["guest_count"],
                budget_total=form_data["budget_total"],
                currency=form_data["currency"],
                style_vibe=form_data.get("style_vibe", ""),
                custom_event_type=form_data.get("custom_event_type", ""),
                priorities=list(form_data.get("priorities") or []),
                special_requirements=list(form_data.get("special_requirements") or []),
            )
            update_event(event, user.id, payload)
            current_app.logger.info("Event updated via UI id=%s owner=%s", event.id, user.id)
            flash("Event updated successfully.", "success")
            return redirect(url_for("web.event_detail", event_id=event.id))
        except ValidationError as exc:
            form_errors = format_pydantic_errors(exc)
        except DuplicateEventError as exc:
            form_errors["title"] = str(exc)

    return render_template(
        "events/form.html",
        user=user,
        is_edit=True,
        event=event,
        form_data=form_data,
        form_errors=form_errors,
        event_types=EVENT_TYPES,
        timezones=_COMMON_TIMEZONES,
    )


@web_bp.post("/events/<string:event_id>/delete")
@login_required
def event_delete(event_id: str):
    """Delete an owned event."""
    user = load_current_user()
    event = _load_owned_event_for_html(event_id, user.id)
    delete_event(event, user.id)
    current_app.logger.info("Event deleted via UI id=%s owner=%s", event_id, user.id)
    flash("Event deleted.", "info")
    return redirect(url_for("web.dashboard"))


@web_bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    """Authenticated profile and settings screen."""
    user = load_current_user()
    profile_errors: dict[str, str] = {}
    password_errors: dict[str, str] = {}

    if request.method == "POST":
        action = request.form.get("action", "")
        if action == "update_profile":
            try:
                payload = ProfileUpdateInput(
                    full_name=request.form.get("full_name", "").strip(),
                    timezone=request.form.get("timezone", "UTC").strip(),
                )
                update_user_profile(user, payload)
                flash("Profile settings updated.", "success")
                return redirect(url_for("web.profile"))
            except ValidationError as exc:
                profile_errors = format_pydantic_errors(exc)
        elif action == "change_password":
            try:
                payload = PasswordChangeInput(
                    current_password=request.form.get("current_password", ""),
                    new_password=request.form.get("new_password", ""),
                    confirm_new_password=request.form.get("confirm_new_password", ""),
                )
                change_user_password(user, payload)
                flash("Password updated successfully.", "success")
                return redirect(url_for("web.profile"))
            except ValidationError as exc:
                password_errors = format_pydantic_errors(exc)
            except InvalidCredentialsError as exc:
                password_errors["current_password"] = str(exc)

    return render_template(
        "profile/settings.html",
        user=user,
        profile_errors=profile_errors,
        password_errors=password_errors,
        timezones=_COMMON_TIMEZONES,
    )


@web_bp.get("/events/<string:event_id>/report")
@login_required
def event_report_page(event_id: str):
    """Printable comprehensive event summary report."""
    from app.services.reporting_service import build_event_report

    user = load_current_user()
    _load_owned_event_for_html(event_id, user.id)
    report = build_event_report(event_id, user.id)
    return render_template("events/report.html", user=user, report=report)


@web_bp.get("/shared/<string:token>")
def shared_event_page(token: str):
    """Public read-only shared event summary (access-controlled by server-side hashed token)."""
    from app.services.reporting_service import get_shared_event_view

    shared = get_shared_event_view(token)
    if shared is None:
        abort(404)
    return render_template("events/shared.html", shared=shared)
