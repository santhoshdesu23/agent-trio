"""Deterministic backend planning checks and Devil's Advocate preservation rules."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.models.event import Event
from app.schemas.ai import DevilsAdvocateOutput, WorkhorseOutput

_MIN_SETUP_MINUTES = 15
_MIN_TEARDOWN_MINUTES = 15

_MIN_PER_PERSON_CATERING: dict[str, Decimal] = {
    "USD": Decimal("12.00"),
    "EUR": Decimal("12.00"),
    "GBP": Decimal("10.00"),
    "CAD": Decimal("15.00"),
    "AUD": Decimal("16.00"),
    "INR": Decimal("150.00"),
}

_SETUP_KEYWORDS = ("setup", "load-in", "load in", "soundcheck", "staging", "prep")
_TEARDOWN_KEYWORDS = ("teardown", "tear down", "cleanup", "clean up", "strike", "load-out", "debrief")
_CATERING_KEYWORDS = ("cater", "food", "meal", "lunch", "dinner", "breakfast", "refreshment", "beverage", "tea", "snack")
_PRE_EVENT_TASK_KEYWORDS = ("venue", "contract", "permit", "cater", "vendor", "quote", "book", "deposit")


def _issue(
    *,
    code: str,
    category: str,
    severity: str,
    title: str,
    explanation: str,
    recommended_correction: str,
) -> dict[str, Any]:
    return {
        "code": code,
        "category": category,
        "severity": severity,
        "title": title,
        "explanation": explanation,
        "recommended_correction": recommended_correction,
        "source": "backend_audit",
    }


def compute_planning_window_minutes(event: Event) -> int:
    """Derive date-based planning window in minutes (inclusive event_days * 1440)."""
    try:
        start_d = event.local_start.date()
        end_d = max(start_d, event.local_end.date())
    except (ZoneInfoNotFoundError, AttributeError, TypeError, ValueError):
        start_d = event.start_at.date()
        end_d = max(start_d, event.end_at.date())
    event_days = max(1, (end_d - start_d).days + 1)
    return event_days * 1440


def verify_event_timing_and_timezone(event: Event) -> list[dict[str, Any]]:
    """Validate event timezone conversion and start/end window consistency."""
    issues: list[dict[str, Any]] = []
    if event.start_at is None or event.end_at is None or event.end_at <= event.start_at:
        issues.append(
            _issue(
                code="INVALID_EVENT_TIME_WINDOW",
                category="schedule",
                severity="critical",
                title="Invalid event start or end timestamp",
                explanation="Event end timestamp must strictly follow the start timestamp.",
                recommended_correction="Update event start and end times before generating or approving a plan.",
            )
        )
        return issues

    try:
        tz = ZoneInfo(event.timezone)
        local_start = event.start_at.astimezone(tz)
        local_end = event.end_at.astimezone(tz)
        if local_end <= local_start:
            raise ValueError("Converted local end does not follow local start.")
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        issues.append(
            _issue(
                code="INVALID_EVENT_TIMEZONE",
                category="schedule",
                severity="critical",
                title="Invalid event timezone configuration",
                explanation=f"Timezone '{event.timezone}' could not convert event timestamps reliably.",
                recommended_correction="Select a valid IANA timezone such as UTC or Asia/Kolkata.",
            )
        )
    return issues


def evaluate_plan_consistency(
    event: Event,
    workhorse: WorkhorseOutput,
) -> list[dict[str, Any]]:
    """Audit Workhorse draft plan against event budget, capacity, timing, and separation rules."""
    issues = verify_event_timing_and_timezone(event)

    # 1. Currency and Decimal budget equality checks
    if workhorse.currency != event.currency:
        issues.append(
            _issue(
                code="CURRENCY_MISMATCH",
                category="budget",
                severity="critical",
                title="Plan currency does not match event currency",
                explanation=(
                    f"Workhorse produced allocations in {workhorse.currency}, "
                    f"but the event budget is denominated in {event.currency}."
                ),
                recommended_correction=f"Regenerate or convert all allocations to {event.currency}.",
            )
        )

    event_budget = Decimal(str(event.budget_total)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    allocated_total = workhorse.compute_total_estimated_cost()
    diff = (allocated_total - event_budget).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if abs(diff) > Decimal("0.01"):
        direction = "exceeds" if diff > 0 else "falls below"
        issues.append(
            _issue(
                code="BUDGET_ALLOCATION_MISMATCH",
                category="budget",
                severity="critical" if diff > 0 else "high",
                title="Allocated budget does not equal total event budget",
                explanation=(
                    f"AI-estimated allocations total {event.currency} {allocated_total}, which {direction} "
                    f"the event budget of {event.currency} {event_budget} by {event.currency} {abs(diff)}."
                ),
                recommended_correction=f"Adjust category allocations so they sum exactly to {event.currency} {event_budget}.",
            )
        )

    # 2. Unrealistic per-person catering / total budget checks (Decimal math)
    guests = max(1, int(event.guest_count))
    catering_total = sum(
        (
            Decimal(str(item.estimated_amount))
            for item in workhorse.budget_allocations
            if any(kw in item.category.lower() or kw in item.rationale.lower() for kw in _CATERING_KEYWORDS)
        ),
        Decimal("0.00"),
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    min_catering_pp = _MIN_PER_PERSON_CATERING.get(event.currency, Decimal("10.00"))
    if catering_total > Decimal("0.00"):
        catering_pp = (catering_total / Decimal(guests)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if catering_pp < min_catering_pp:
            severity = "critical" if catering_pp < (min_catering_pp / Decimal("2")) else "high"
            issues.append(
                _issue(
                    code="UNREALISTIC_PER_PERSON_CATERING",
                    category="budget",
                    severity=severity,
                    title="Per-person catering budget appears unrealistic",
                    explanation=(
                        f"Estimated catering of {event.currency} {catering_total} for {guests} guests is "
                        f"{event.currency} {catering_pp} per person, below the baseline threshold of "
                        f"{event.currency} {min_catering_pp} per guest."
                    ),
                    recommended_correction="Verify actual catering vendor quotes per attendee or reduce guest count/menu scope.",
                )
            )
    elif (event_budget / Decimal(guests)) < min_catering_pp and event.duration_minutes >= 90:
        issues.append(
            _issue(
                code="LOW_TOTAL_BUDGET_PER_GUEST",
                category="budget",
                severity="high",
                title="Total budget per guest may be insufficient",
                explanation=(
                    f"Total budget is {(event_budget / Decimal(guests)).quantize(Decimal('0.01'))} {event.currency} "
                    f"per guest for {guests} attendees without a viable hospitality allocation."
                ),
                recommended_correction="Confirm vendor pricing or adjust scope before approving the plan.",
            )
        )

    # 3. Explicitly retain unverified cost & venue capacity gates
    if any(item.price_source == "ai_estimate" for item in workhorse.budget_allocations):
        issues.append(
            _issue(
                code="UNVERIFIED_MARKET_PRICES",
                category="budget",
                severity="medium",
                title="Budget relies on unverified AI cost estimates",
                explanation="All line items use AI estimates rather than verified vendor quotations.",
                recommended_correction="Replace AI estimates with signed vendor quotes before final approval.",
            )
        )

    issues.append(
        _issue(
            code="UNVERIFIED_VENUE_CAPACITY",
            category="capacity",
            severity="high",
            title="Venue capacity is unverified against guest count",
            explanation=(
                f"Expected attendance is {guests} guests at '{event.location}', "
                "but no confirmed venue capacity certificate or floor plan is attached."
            ),
            recommended_correction=f"Verify in writing that '{event.location}' safely accommodates at least {guests} guests.",
        )
    )

    # 4. Schedule bounds, overlaps, setup & teardown checks
    event_duration = compute_planning_window_minutes(event)
    sorted_blocks = sorted(
        workhorse.schedule_items,
        key=lambda b: (b.start_offset_minutes, b.start_offset_minutes + b.duration_minutes),
    )

    out_of_bounds = [
        b for b in sorted_blocks if b.start_offset_minutes + b.duration_minutes > event_duration
    ]
    if out_of_bounds:
        bad_names = ", ".join(b.title for b in out_of_bounds[:3])
        issues.append(
            _issue(
                code="SCHEDULE_EXCEEDS_EVENT_WINDOW",
                category="schedule",
                severity="critical",
                title="Schedule blocks exceed the configured event duration",
                explanation=(
                    f"Schedule block(s) ({bad_names}) end past the {event_duration}-minute event window."
                ),
                recommended_correction="Shorten activities or widen event start/end hours so all blocks finish inside event duration.",
            )
        )

    overlaps: list[str] = []
    for prev, curr in zip(sorted_blocks, sorted_blocks[1:]):
        prev_end = prev.start_offset_minutes + prev.duration_minutes
        if curr.start_offset_minutes < prev_end:
            overlaps.append(f"'{prev.title}' overlaps '{curr.title}'")
    if overlaps:
        issues.append(
            _issue(
                code="SCHEDULE_OVERLAP",
                category="schedule",
                severity="critical",
                title="Schedule contains overlapping time blocks",
                explanation="; ".join(overlaps[:3]) + ".",
                recommended_correction="Adjust start offsets or durations so schedule items do not collide.",
            )
        )

    setup_minutes = sum(
        b.duration_minutes
        for b in sorted_blocks
        if any(kw in b.category.lower() or kw in b.title.lower() for kw in _SETUP_KEYWORDS)
    )
    if setup_minutes < _MIN_SETUP_MINUTES:
        issues.append(
            _issue(
                code="INSUFFICIENT_SETUP_DURATION",
                category="schedule",
                severity="high",
                title="Dedicated setup duration is missing or too short",
                explanation=f"Scheduled setup time is {setup_minutes}m (minimum recommended is {_MIN_SETUP_MINUTES}m).",
                recommended_correction=f"Include at least {_MIN_SETUP_MINUTES} minutes of load-in and AV setup before sessions begin.",
            )
        )

    teardown_minutes = sum(
        b.duration_minutes
        for b in sorted_blocks
        if any(kw in b.category.lower() or kw in b.title.lower() for kw in _TEARDOWN_KEYWORDS)
    )
    if teardown_minutes < _MIN_TEARDOWN_MINUTES:
        issues.append(
            _issue(
                code="INSUFFICIENT_TEARDOWN_DURATION",
                category="schedule",
                severity="high",
                title="Dedicated teardown duration is missing or too short",
                explanation=f"Scheduled teardown/strike time is {teardown_minutes}m (minimum recommended is {_MIN_TEARDOWN_MINUTES}m).",
                recommended_correction=f"Include at least {_MIN_TEARDOWN_MINUTES} minutes of teardown and venue close-out.",
            )
        )

    # 5. Distinguish pre-event preparation tasks from event-day schedule items
    zero_day_prep = [
        task.title
        for task in workhorse.checklist_tasks
        if task.due_days_before_event == 0
        and any(kw in task.title.lower() or kw in task.category.lower() for kw in _PRE_EVENT_TASK_KEYWORDS)
    ]
    if zero_day_prep:
        issues.append(
            _issue(
                code="PRE_EVENT_TASK_DUE_DAY_ZERO",
                category="dependencies",
                severity="medium",
                title="Pre-event booking or contract task scheduled on event day",
                explanation=(
                    f"Preparation task(s) ({', '.join(zero_day_prep[:3])}) have due_days_before_event=0 instead of advance lead time."
                ),
                recommended_correction="Assign advance preparation lead times (>= 1 day before event) to pre-event logistics.",
            )
        )

    return issues


def merge_review_issues(
    devils_advocate: DevilsAdvocateOutput,
    backend_issues: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Preserve every unique Devil's Advocate issue and append non-duplicate backend audit findings."""
    merged: list[dict[str, Any]] = []
    seen_codes: set[str] = set()
    seen_titles: set[str] = set()
    for item in devils_advocate.identified_issues:
        dumped = item.model_dump(mode="json")
        dumped.setdefault("source", "devils_advocate")
        code_key = str(item.code).strip().upper()
        title_key = " ".join(str(item.title or "").lower().split())
        if code_key in seen_codes or (title_key and title_key in seen_titles):
            continue
        merged.append(dumped)
        seen_codes.add(code_key)
        if title_key:
            seen_titles.add(title_key)

    for issue in backend_issues:
        code = str(issue.get("code") or "").strip().upper()
        title_key = " ".join(str(issue.get("title") or "").lower().split())
        if code not in seen_codes and (not title_key or title_key not in seen_titles):
            merged.append(issue)
            seen_codes.add(code)
            if title_key:
                seen_titles.add(title_key)
    return merged


# External-verification or event-input gates that Workhorse cannot fix by regenerating JSON.
NON_CORRECTION_GATE_CODES = frozenset(
    {
        "UNVERIFIED_MARKET_PRICES",
        "UNVERIFIED_VENUE_CAPACITY",
        "INVALID_EVENT_TIME_WINDOW",
        "INVALID_EVENT_TIMEZONE",
        "LOW_TOTAL_BUDGET_PER_GUEST",
    }
)


def classify_actionable_issues(
    merged_issues: list[dict[str, Any]],
    devils_advocate: DevilsAdvocateOutput | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split merged issues into actionable correction triggers vs non-blocking/external gates.

    Actionable issues are those Workhorse can resolve in a correction pass:
    - Any deterministic backend audit issue not in NON_CORRECTION_GATE_CODES
      (UNREALISTIC_PER_PERSON_CATERING is treated as non-correction when LOW_TOTAL_BUDGET_PER_GUEST
      is also present, since total event budget cannot cover the per-guest baseline).
    - Any Devil's Advocate issue with severity 'critical' (unless in NON_CORRECTION_GATE_CODES).
    - Any Devil's Advocate issue with severity 'high' unless requires_correction is explicitly False.
    - Any Devil's Advocate issue explicitly marked requires_correction=True (unless in NON_CORRECTION_GATE_CODES).
    Duplicate issues by (code, title) are deduplicated.
    Medium/low warnings with requires_correction=False and cosmetic suggestions do not trigger loops.
    """
    actionable: list[dict[str, Any]] = []
    non_actionable: list[dict[str, Any]] = []
    all_codes = {str(item.get("code") or "").strip().upper() for item in merged_issues}
    low_total_budget = "LOW_TOTAL_BUDGET_PER_GUEST" in all_codes
    seen_keys: set[tuple[str, str]] = set()

    for issue in merged_issues:
        code = str(issue.get("code") or "").strip().upper()
        title_key = " ".join(str(issue.get("title") or "").lower().split())
        dedup_key = (code, title_key)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        source = str(issue.get("source") or "").lower()
        severity = str(issue.get("severity") or "").lower()
        has_explicit_flag = "requires_correction" in issue and issue.get("requires_correction") is not None
        explicit_fix = bool(issue.get("requires_correction", False))

        if code in NON_CORRECTION_GATE_CODES:
            non_actionable.append(issue)
            continue
        if code == "UNREALISTIC_PER_PERSON_CATERING" and low_total_budget:
            non_actionable.append(issue)
            continue

        if source == "backend_audit":
            actionable.append(issue)
        elif severity == "critical":
            actionable.append(issue)
        elif severity == "high":
            if has_explicit_flag and not explicit_fix:
                non_actionable.append(issue)
            else:
                actionable.append(issue)
        elif explicit_fix:
            actionable.append(issue)
        else:
            non_actionable.append(issue)

    return actionable, non_actionable


def diff_review_issues(
    previous_issues: list[dict[str, Any]],
    current_issues: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (resolved_issues, remaining_issues) comparing issue codes across attempts."""
    current_codes = {str(item.get("code") or "").upper() for item in current_issues}
    resolved = [
        item for item in previous_issues if str(item.get("code") or "").upper() not in current_codes
    ]
    return resolved, list(current_issues)


def _to_decimal(value: Any, default: str = "0.00") -> Decimal:
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except Exception:
        return Decimal(default)


def evaluate_plan_items_consistency(
    event: Event,
    *,
    schedule_items: list[dict[str, Any]],
    budget_items: list[dict[str, Any]],
    checklist_tasks: list[dict[str, Any]],
    currency: str,
) -> list[dict[str, Any]]:
    """Deterministically revalidate edited workspace items using Decimal arithmetic."""
    issues = verify_event_timing_and_timezone(event)

    if str(currency or "").upper() != event.currency:
        issues.append(
            _issue(
                code="CURRENCY_MISMATCH",
                category="budget",
                severity="critical",
                title="Plan currency does not match event currency",
                explanation=f"Plan currency is {currency}, while event budget is {event.currency}.",
                recommended_correction=f"Align plan currency to {event.currency}.",
            )
        )

    event_budget = _to_decimal(event.budget_total)
    allocated_total = sum(
        (_to_decimal(item.get("estimated_amount", 0)) for item in budget_items),
        Decimal("0.00"),
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    diff = (allocated_total - event_budget).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if abs(diff) > Decimal("0.01"):
        direction = "exceeds" if diff > 0 else "falls below"
        issues.append(
            _issue(
                code="BUDGET_ALLOCATION_MISMATCH",
                category="budget",
                severity="critical" if diff > 0 else "high",
                title="Allocated budget does not equal total event budget",
                explanation=(
                    f"Estimated allocations total {event.currency} {allocated_total}, which {direction} "
                    f"the event budget of {event.currency} {event_budget} by {event.currency} {abs(diff)}."
                ),
                recommended_correction=f"Adjust category allocations so they sum to {event.currency} {event_budget}.",
            )
        )

    actual_total = sum(
        (
            _to_decimal(item["actual_amount"])
            for item in budget_items
            if item.get("actual_amount") is not None and str(item.get("actual_amount")).strip() != ""
        ),
        Decimal("0.00"),
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if actual_total > event_budget:
        over = (actual_total - event_budget).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        issues.append(
            _issue(
                code="ACTUAL_BUDGET_EXCEEDED",
                category="budget",
                severity="critical",
                title="Actual recorded spending exceeds total event budget",
                explanation=(
                    f"Recorded actual expenses total {event.currency} {actual_total}, exceeding "
                    f"the event budget of {event.currency} {event_budget} by {event.currency} {over}."
                ),
                recommended_correction="Reduce remaining expenses or increase event budget cap.",
            )
        )

    if any(str(item.get("price_source") or "ai_estimate") == "ai_estimate" for item in budget_items):
        issues.append(
            _issue(
                code="UNVERIFIED_MARKET_PRICES",
                category="budget",
                severity="medium",
                title="Budget relies on unverified AI cost estimates",
                explanation="One or more budget items remain AI estimates rather than verified vendor quotations.",
                recommended_correction="Replace AI estimates with confirmed vendor quotes before final approval.",
            )
        )

    guests = max(1, int(event.guest_count))
    issues.append(
        _issue(
            code="UNVERIFIED_VENUE_CAPACITY",
            category="capacity",
            severity="high",
            title="Venue capacity is unverified against guest count",
            explanation=(
                f"Expected attendance is {guests} guests at '{event.location}', "
                "but no confirmed venue capacity certificate or floor plan is attached."
            ),
            recommended_correction=f"Verify in writing that '{event.location}' safely accommodates at least {guests} guests.",
        )
    )

    event_duration = compute_planning_window_minutes(event)
    sorted_blocks = sorted(
        schedule_items,
        key=lambda b: (
            int(b.get("start_offset_minutes", 0)),
            int(b.get("start_offset_minutes", 0)) + int(b.get("duration_minutes", 0)),
        ),
    )

    out_of_bounds = [
        b
        for b in sorted_blocks
        if int(b.get("start_offset_minutes", 0)) < 0
        or int(b.get("duration_minutes", 0)) <= 0
        or int(b.get("start_offset_minutes", 0)) + int(b.get("duration_minutes", 0)) > event_duration
    ]
    if out_of_bounds:
        bad_names = ", ".join(str(b.get("title") or "Block") for b in out_of_bounds[:3])
        issues.append(
            _issue(
                code="SCHEDULE_EXCEEDS_EVENT_WINDOW",
                category="schedule",
                severity="critical",
                title="Schedule blocks exceed the configured event duration",
                explanation=f"Schedule block(s) ({bad_names}) fall outside the {event_duration}-minute event window.",
                recommended_correction="Adjust offsets or durations so all blocks finish within event hours.",
            )
        )

    overlaps: list[str] = []
    for prev, curr in zip(sorted_blocks, sorted_blocks[1:]):
        prev_end = int(prev.get("start_offset_minutes", 0)) + int(prev.get("duration_minutes", 0))
        if int(curr.get("start_offset_minutes", 0)) < prev_end:
            overlaps.append(f"'{prev.get('title')}' overlaps '{curr.get('title')}'")
    if overlaps:
        issues.append(
            _issue(
                code="SCHEDULE_OVERLAP",
                category="schedule",
                severity="critical",
                title="Schedule contains overlapping time blocks",
                explanation="; ".join(overlaps[:3]) + ".",
                recommended_correction="Adjust start offsets or durations so schedule items do not collide.",
            )
        )

    setup_minutes = sum(
        int(b.get("duration_minutes", 0))
        for b in sorted_blocks
        if any(
            kw in str(b.get("category") or "").lower() or kw in str(b.get("title") or "").lower()
            for kw in _SETUP_KEYWORDS
        )
    )
    if setup_minutes < _MIN_SETUP_MINUTES:
        issues.append(
            _issue(
                code="INSUFFICIENT_SETUP_DURATION",
                category="schedule",
                severity="high",
                title="Dedicated setup duration is missing or too short",
                explanation=f"Scheduled setup time is {setup_minutes}m (minimum recommended is {_MIN_SETUP_MINUTES}m).",
                recommended_correction=f"Include at least {_MIN_SETUP_MINUTES} minutes of load-in and AV setup.",
            )
        )

    teardown_minutes = sum(
        int(b.get("duration_minutes", 0))
        for b in sorted_blocks
        if any(
            kw in str(b.get("category") or "").lower() or kw in str(b.get("title") or "").lower()
            for kw in _TEARDOWN_KEYWORDS
        )
    )
    if teardown_minutes < _MIN_TEARDOWN_MINUTES:
        issues.append(
            _issue(
                code="INSUFFICIENT_TEARDOWN_DURATION",
                category="schedule",
                severity="high",
                title="Dedicated teardown duration is missing or too short",
                explanation=f"Scheduled teardown/strike time is {teardown_minutes}m (minimum recommended is {_MIN_TEARDOWN_MINUTES}m).",
                recommended_correction=f"Include at least {_MIN_TEARDOWN_MINUTES} minutes of teardown and close-out.",
            )
        )

    zero_day_prep = [
        str(task.get("title") or "Task")
        for task in checklist_tasks
        if int(task.get("due_days_before_event", 0)) == 0
        and any(
            kw in str(task.get("title") or "").lower() or kw in str(task.get("category") or "").lower()
            for kw in _PRE_EVENT_TASK_KEYWORDS
        )
    ]
    if zero_day_prep:
        issues.append(
            _issue(
                code="PRE_EVENT_TASK_DUE_DAY_ZERO",
                category="dependencies",
                severity="medium",
                title="Pre-event booking or contract task scheduled on event day",
                explanation=(
                    f"Preparation task(s) ({', '.join(zero_day_prep[:3])}) have due_days_before_event=0."
                ),
                recommended_correction="Assign advance preparation lead times (>= 1 day before event).",
            )
        )

    return issues


def compute_workspace_metrics(
    event: Event,
    *,
    schedule_items: list[dict[str, Any]],
    budget_items: list[dict[str, Any]],
    checklist_tasks: list[dict[str, Any]],
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Compute deterministic Decimal budget, schedule conflict, and checklist progress metrics."""
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    event_budget = _to_decimal(event.budget_total)
    total_estimated = Decimal("0.00")
    total_actual = Decimal("0.00")
    categories_summary: list[dict[str, Any]] = []

    for idx, item in enumerate(budget_items):
        est = _to_decimal(item.get("estimated_amount", 0))
        raw_actual = item.get("actual_amount")
        has_actual = raw_actual is not None and str(raw_actual).strip() != ""
        act = _to_decimal(raw_actual) if has_actual else Decimal("0.00")
        total_estimated = (total_estimated + est).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        total_actual = (total_actual + act).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        if est > Decimal("0.00"):
            util = ((act / est) * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        elif act > Decimal("0.00"):
            util = Decimal("100.0")
        else:
            util = Decimal("0.0")

        categories_summary.append(
            {
                "index": idx,
                "category": str(item.get("category") or "Category"),
                "estimated_amount": f"{est:.2f}",
                "actual_amount": f"{act:.2f}" if has_actual else None,
                "utilization_percent": f"{util:.1f}",
                "is_overspent": bool(has_actual and est > Decimal("0.00") and act > est),
                "price_source": str(item.get("price_source") or "ai_estimate"),
            }
        )

    remaining_against_estimated = (event_budget - total_estimated).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    remaining_against_actual = (event_budget - total_actual).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    if event_budget > Decimal("0.00"):
        overall_util = ((total_actual / event_budget) * Decimal("100")).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
    else:
        overall_util = Decimal("0.0")

    # Schedule conflict detection
    event_duration = max(1, int(event.duration_minutes))
    indexed_blocks = [
        (idx, b)
        for idx, b in enumerate(schedule_items)
    ]
    sorted_indexed = sorted(
        indexed_blocks,
        key=lambda pair: (
            int(pair[1].get("start_offset_minutes", 0)),
            int(pair[1].get("start_offset_minutes", 0)) + int(pair[1].get("duration_minutes", 0)),
        ),
    )
    conflict_indices: set[int] = set()
    conflict_messages: list[str] = []
    for idx, block in indexed_blocks:
        start_m = int(block.get("start_offset_minutes", 0))
        dur_m = int(block.get("duration_minutes", 0))
        if start_m < 0 or dur_m <= 0 or (start_m + dur_m) > event_duration:
            conflict_indices.add(idx)
            conflict_messages.append(
                f"'{block.get('title', 'Block')}' exceeds the {event_duration}m event window."
            )
    for (idx_a, prev), (idx_b, curr) in zip(sorted_indexed, sorted_indexed[1:]):
        prev_end = int(prev.get("start_offset_minutes", 0)) + int(prev.get("duration_minutes", 0))
        if int(curr.get("start_offset_minutes", 0)) < prev_end:
            conflict_indices.add(idx_a)
            conflict_indices.add(idx_b)
            conflict_messages.append(
                f"'{prev.get('title', 'Block')}' overlaps '{curr.get('title', 'Block')}'."
            )

    # Checklist metrics
    total_tasks = len(checklist_tasks)
    completed = 0
    pending = 0
    blocked = 0
    overdue = 0
    event_start = event.start_at
    if event_start.tzinfo is None:
        event_start = event_start.replace(tzinfo=timezone.utc)

    for task in checklist_tasks:
        st = str(task.get("status") or "todo").lower()
        if st == "done":
            completed += 1
        elif st == "blocked":
            blocked += 1
        else:
            pending += 1

        if st != "done":
            due_days = max(0, int(task.get("due_days_before_event", 0)))
            due_dt = event_start - timedelta(days=due_days)
            if due_dt < now:
                overdue += 1

    completion_percent = int(round((completed / total_tasks) * 100)) if total_tasks > 0 else 0

    return {
        "budget": {
            "event_budget": f"{event_budget:.2f}",
            "total_estimated": f"{total_estimated:.2f}",
            "total_actual": f"{total_actual:.2f}",
            "remaining_estimated": f"{remaining_against_estimated:.2f}",
            "remaining_actual": f"{remaining_against_actual:.2f}",
            "is_estimated_over_budget": total_estimated > event_budget,
            "is_actual_over_budget": total_actual > event_budget,
            "actual_utilization_percent": f"{overall_util:.1f}",
            "categories": categories_summary,
        },
        "schedule": {
            "total": len(schedule_items),
            "conflict_indices": sorted(conflict_indices),
            "conflicts": conflict_messages,
            "has_conflicts": bool(conflict_indices),
        },
        "checklist": {
            "total": total_tasks,
            "completed": completed,
            "pending": pending,
            "blocked": blocked,
            "overdue": overdue,
            "completion_percent": completion_percent,
        },
    }


def is_plan_approvable(
    *,
    ai_verified: bool,
    review_issues: list[dict[str, Any]],
    has_verified_evidence: bool = False,
) -> tuple[bool, str | None]:
    """Never permit approval while unverified, critical issues exist, or evidence is missing."""
    if not ai_verified:
        return False, "Plan has not passed deterministic backend verification (Phase 4)."
    critical_issues = [
        issue for issue in review_issues if str(issue.get("severity") or "").lower() == "critical"
    ]
    if critical_issues:
        return False, f"Blocked by {len(critical_issues)} critical review issue(s)."
    if not has_verified_evidence:
        unverified = [
            issue
            for issue in review_issues
            if str(issue.get("code") or "") in ("UNVERIFIED_MARKET_PRICES", "UNVERIFIED_VENUE_CAPACITY")
        ]
        if unverified:
            return False, "Venue capacity and estimated costs remain unverified."
    return True, None
