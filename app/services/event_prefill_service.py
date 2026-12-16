"""Natural-language event prefill service reusing AI router and deterministic normalization."""

from __future__ import annotations

import logging
import re
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Mapping

from flask import current_app

from app.ai.client import AIError, GroqClient
from app.schemas.event_prefill import (
    EventPrefillOutput,
    parse_indian_budget_number,
    parse_positive_guest_count,
)
from app.services.ai_orchestrator import (
    build_ai_router_from_config,
    resolve_agent_api_keys,
)

logger = logging.getLogger(__name__)

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_REMOVED_FIELD_NOTE_RE = re.compile(
    r"\b(timezone|time\s*zone|start[\s_-]*time|end[\s_-]*time|duration|currency)\b",
    re.IGNORECASE,
)

_MONTH_NAMES = (
    "january|february|march|april|may|june|july|august|september|october|november|december|"
    "jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec"
)
_MONTH_MAP: dict[str, int] = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}

_GUEST_TEXT_RE = re.compile(
    r"(?:around|approx(?:imately)?|about|karib|lagbhag)?\s*(-?\d[\d,]*)\s*"
    r"(?:guests?|people|attendees?|persons?|pax|invitees?|log|mehman)\b",
    re.IGNORECASE,
)
_BUDGET_TEXT_RE = re.compile(
    r"(?:₹|rs\.?|inr)\s*(-?\d[\d,]*(?:\.\d+)?)\s*(crores?|cr|lakhs?|lacs?|l|k)?\b|"
    r"(-?\d[\d,]*(?:\.\d+)?)\s*(crores?|cr|lakhs?|lacs?|l)\b(?:\s*(?:ka\s+)?budget)?|"
    r"(?:budget(?:\s+(?:of|is|around|hai))?\s*(?:₹|rs\.?|inr)?\s*(-?\d[\d,]*(?:\.\d+)?)\s*(crores?|cr|lakhs?|lacs?|l|k)?)|"
    r"(-?\d[\d,]*(?:\.\d+)?)\s*(?:inr|rs\.?|rupees)\s*(?:ka\s+)?(?:budget)?",
    re.IGNORECASE,
)
_EVENT_TYPE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(wedding|marriage\s+function|marriage|shaadi|shadi|sangeet|mehendi|baraat|nikah)\b", re.I), "wedding"),
    (re.compile(r"\b(conference|summit|roundtable|symposium|seminar|conclave)\b", re.I), "conference"),
    (re.compile(r"\b(workshop|bootcamp|training\s+session|hackathon)\b", re.I), "workshop"),
    (re.compile(r"\b(corporate\s+(?:gathering|event|offsite|retreat)|town\s*hall|team\s+building|offsite)\b", re.I), "corporate"),
    (re.compile(r"\b(birthday|bday|janamdin)\b", re.I), "birthday"),
    (re.compile(r"\b(private\s+dinner|dinner\s+party|banquet\s+dinner)\b", re.I), "private_dinner"),
    (re.compile(r"\b(gala|fundraiser|charity\s+dinner)\b", re.I), "gala"),
    (re.compile(r"\b(meetup|community\s+meetup|networking\s+event)\b", re.I), "meetup"),
)
_DATE_SPAN_MONTH_FIRST_RE = re.compile(
    rf"\b({_MONTH_NAMES})\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:to|-|–)\s*(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b",
    re.IGNORECASE,
)
_DATE_SPAN_DAY_FIRST_RE = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:to|-|–)\s*(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH_NAMES}),?\s+(\d{{4}})\b",
    re.IGNORECASE,
)
_DATE_MONTH_FIRST_RE = re.compile(
    rf"\b({_MONTH_NAMES})\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b",
    re.IGNORECASE,
)
_DATE_DAY_FIRST_RE = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH_NAMES}),?\s+(\d{{4}})\b",
    re.IGNORECASE,
)
_DATE_ISO_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_LOCATION_PHRASE_RE = re.compile(
    r"(?:venue\s+(?:in|at)|held\s+(?:in|at)|in|at)\s+([A-Z][A-Za-z0-9\s.&'-]{1,60}?)"
    r"(?=\s*(?:,|;|\.|for\s+\d|with\s+\d|\d+\s*(?:guests?|people|attendees?|lakh|lac|crore|inr|rs)|\bon\s+[A-Z]|$))",
)

EVENT_PREFILL_PROMPT_VERSION = "event_prefill_v3"

EVENT_PREFILL_SYSTEM_PROMPT = """You extract structured event form fields from a user's English or Hinglish description.
Return a complete JSON object containing ALL schema keys.

Schema fields:
- title: Concise event name (e.g., "Hyderabad Wedding", "Tech Leadership Roundtable").
- event_type: One of ["conference", "wedding", "workshop", "corporate", "birthday", "private_dinner", "gala", "meetup", "other"]. Map "marriage function"/"shaadi"/"sangeet" -> "wedding", "roundtable"/"summit" -> "conference", "janamdin" -> "birthday".
- custom_event_type: Specific type label ONLY when event_type is "other", otherwise null.
- event_date: Start date as "YYYY-MM-DD" when a complete date WITH year is given, else null.
- end_date: End date as "YYYY-MM-DD" for multi-day events when complete date WITH year is given, else null.
- location: City and/or venue (e.g., "Hyderabad", "Indiranagar Convention Hall, Bengaluru").
- guest_count: Positive integer guest count (e.g., "500 people", "around 500 attendees", "300 log" -> 500).
- budget_total: Positive numeric budget (e.g., "15 lakh"/"15L"/"₹15,00,000" -> 1500000, "1.5 crore" -> 15000000).
- description: Clean summary of event goals, activities, and notes.
- style_vibe: Theme, ambiance, or tone if mentioned (e.g., "Royal traditional", "Simple ceremony", "Modern minimalist"), else null.
- priorities: List of key priorities. Use preset labels where applicable: "Catering", "Venue & Decor", "Schedule Flow", "Audio/AV", "Guest Experience", "Budget Control", plus any extra priority mentioned.
- additional_requirements: List of special requirements/constraints (e.g., "Premium catering", "Wheelchair access", "Stage mic", "Live dhol").
- ambiguity_notes: Notes ONLY for genuinely ambiguous/missing required details (e.g., missing year for a date).

Strict rules:
1. Extract every field that IS present in the description—never skip location, guest_count, budget_total, event_type, or dates when they are stated.
2. NEVER invent missing values. If a field is genuinely not mentioned, set it to null (or [] for lists).
3. If only month and day are given without a year (e.g., "February 15"), set event_date to null and note the missing year in ambiguity_notes.
4. For multi-day ranges with a year (e.g., "Two-day event from March 20 to 21, 2027"), set both event_date and end_date.
5. NEVER include or ask about timezone, currency, start time, end time, or duration in ambiguity_notes."""

_TRACKED_FORM_FIELDS: tuple[tuple[str, str, bool], ...] = (
    ("title", "Event name", True),
    ("event_type", "Event type", True),
    ("custom_event_type", "Custom event type", False),
    ("event_date", "Start date", True),
    ("end_date", "End date", False),
    ("location", "Location", True),
    ("guest_count", "Expected guest count", True),
    ("budget_total", "Total budget", True),
    ("description", "Description & notes", False),
    ("style_vibe", "Style / Vibe", False),
    ("priorities", "Event priorities", False),
    ("additional_requirements", "Special requirements", False),
)


def _select_prefill_api_key(keys: Mapping[str, str]) -> tuple[str, str]:
    for slot_name, env_name in (
        ("mastermind", "GROQ_API_KEY_1"),
        ("workhorse", "GROQ_API_KEY_2"),
        ("devils_advocate", "GROQ_API_KEY_3"),
    ):
        val = (keys.get(slot_name) or "").strip()
        if val:
            return val, env_name
    return "", "GROQ_API_KEY_1"


def _parse_natural_date_value(raw_date: str | None) -> str | None:
    if not raw_date or not isinstance(raw_date, str):
        return None
    cleaned = raw_date.strip()
    if _DATE_RE.match(cleaned):
        try:
            date.fromisoformat(cleaned)
            return cleaned
        except ValueError:
            return None
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%B %d %Y", "%b %d %Y", "%d %B %Y", "%d %b %Y", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(cleaned, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _extract_dates_from_text(text: str) -> tuple[str | None, str | None]:
    m = _DATE_SPAN_MONTH_FIRST_RE.search(text)
    if m:
        month = _MONTH_MAP.get(m.group(1).lower())
        d1, d2, year = int(m.group(2)), int(m.group(3)), int(m.group(4))
        if month:
            try:
                return date(year, month, d1).isoformat(), date(year, month, d2).isoformat()
            except ValueError:
                pass

    m = _DATE_SPAN_DAY_FIRST_RE.search(text)
    if m:
        d1, d2, month, year = int(m.group(1)), int(m.group(2)), _MONTH_MAP.get(m.group(3).lower()), int(m.group(4))
        if month:
            try:
                return date(year, month, d1).isoformat(), date(year, month, d2).isoformat()
            except ValueError:
                pass

    iso_matches = _DATE_ISO_RE.findall(text)
    if iso_matches:
        valid_isos: list[str] = []
        for candidate in iso_matches[:2]:
            parsed = _parse_natural_date_value(candidate)
            if parsed:
                valid_isos.append(parsed)
        if len(valid_isos) == 2:
            return valid_isos[0], valid_isos[1]
        if len(valid_isos) == 1:
            return valid_isos[0], None

    m = _DATE_MONTH_FIRST_RE.search(text)
    if m:
        month = _MONTH_MAP.get(m.group(1).lower())
        if month:
            try:
                return date(int(m.group(3)), month, int(m.group(2))).isoformat(), None
            except ValueError:
                pass

    m = _DATE_DAY_FIRST_RE.search(text)
    if m:
        month = _MONTH_MAP.get(m.group(2).lower())
        if month:
            try:
                return date(int(m.group(3)), month, int(m.group(1))).isoformat(), None
            except ValueError:
                pass

    return None, None


def _extract_deterministic_hints(source_description: str) -> dict[str, Any]:
    """Extract unambiguous fields from source text to recover missed AI fields without inventing data."""
    text = " ".join((source_description or "").split())
    if not text:
        return {}

    hints: dict[str, Any] = {}

    gm = _GUEST_TEXT_RE.search(text)
    if gm:
        guest_val = parse_positive_guest_count(gm.group(1))
        if guest_val is not None:
            hints["guest_count"] = guest_val

    bm = _BUDGET_TEXT_RE.search(text)
    if bm:
        budget_val = parse_indian_budget_number(bm.group(0))
        if budget_val is not None:
            hints["budget_total"] = budget_val

    for pattern, event_type_code in _EVENT_TYPE_PATTERNS:
        if pattern.search(text):
            hints["event_type"] = event_type_code
            break

    start_iso, end_iso = _extract_dates_from_text(text)
    if start_iso:
        hints["event_date"] = start_iso
    if end_iso:
        hints["end_date"] = end_iso

    lm = _LOCATION_PHRASE_RE.search(text)
    if lm:
        loc = " ".join(lm.group(1).split()).strip(" ,.-")
        if len(loc) >= 2 and not re.match(r"^(january|february|march|april|may|june|july|august|september|october|november|december)\b", loc, re.I):
            hints["location"] = loc[:255]

    return hints


def _sanitize_extracted_fields(
    parsed: EventPrefillOutput,
    *,
    source_description: str = "",
) -> dict[str, Any]:
    """Validate and normalize extracted prefill values deterministically before returning to UI."""
    data = parsed.model_dump(mode="json")
    hints = _extract_deterministic_hints(source_description)

    if data.get("event_type") is None and hints.get("event_type"):
        data["event_type"] = hints["event_type"]
    if data.get("event_type") != "other":
        data["custom_event_type"] = None

    if data.get("location") is None and hints.get("location"):
        data["location"] = hints["location"]
    if data.get("guest_count") is None and hints.get("guest_count") is not None:
        data["guest_count"] = hints["guest_count"]
    if data.get("budget_total") is None and hints.get("budget_total") is not None:
        data["budget_total"] = hints["budget_total"]

    parsed_dates: dict[str, date | None] = {}
    for date_key in ("event_date", "end_date"):
        raw_date = data.get(date_key)
        normalized_date = _parse_natural_date_value(raw_date)
        if normalized_date is None and hints.get(date_key):
            normalized_date = hints[date_key]
        data[date_key] = normalized_date
        parsed_dates[date_key] = date.fromisoformat(normalized_date) if normalized_date else None

    notes = [
        note
        for note in (data.get("ambiguity_notes") or [])
        if isinstance(note, str) and note.strip() and not _REMOVED_FIELD_NOTE_RE.search(note)
    ]

    if (
        parsed_dates.get("event_date") is not None
        and parsed_dates.get("end_date") is not None
        and parsed_dates["end_date"] < parsed_dates["event_date"]
    ):
        data["end_date"] = None
        notes.append("End date cannot be earlier than start date; please confirm.")

    data["ambiguity_notes"] = notes

    if data.get("budget_total") is not None:
        dec = Decimal(str(data["budget_total"])).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        data["budget_total"] = f"{dec:.2f}"

    return data


def prefill_event_from_description(
    description: str,
    *,
    user_timezone: str = "UTC",
    groq_client: GroqClient | None = None,
    api_keys: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Extract structured event form prefill fields without saving anything."""
    cfg = current_app.config
    client: Any = groq_client if groq_client is not None else build_ai_router_from_config(cfg)
    keys = dict(api_keys) if api_keys is not None else resolve_agent_api_keys(cfg)
    api_key, key_slot = _select_prefill_api_key(keys)

    try:
        result = client.generate_structured(
            api_key=api_key,
            api_key_slot=key_slot,
            schema_name="event_prefill_output",
            response_schema=EventPrefillOutput,
            system_prompt=EVENT_PREFILL_SYSTEM_PROMPT,
            user_payload={
                "description": description,
                "user_timezone": user_timezone,
            },
            temperature=0.1,
            max_completion_tokens=min(1500, int(cfg.get("GROQ_MAX_COMPLETION_TOKENS", 4096))),
        )
    except AIError as exc:
        attempts = getattr(exc, "provider_attempts", None) or getattr(client, "last_attempts", None) or []
        providers_tried = [str(a.get("provider")) for a in attempts if isinstance(a, dict)]
        last_attempt = attempts[-1] if attempts and isinstance(attempts[-1], dict) else {}
        logger.warning(
            "AI prefill failed",
            extra={
                "feature": "event_prefill",
                "provider_attempted": last_attempt.get("provider") or "unknown",
                "model": last_attempt.get("model") or getattr(getattr(client, "gemini_client", None), "model", None) or "unknown",
                "error_category": exc.error_category,
                "http_status": getattr(exc, "status_code", None) or last_attempt.get("http_status"),
                "fallback_attempted": len(set(providers_tried)) > 1,
                "final_failure_category": exc.error_category,
            },
        )
        raise

    attempts = getattr(client, "last_attempts", None) or []
    if attempts:
        providers_tried = [str(a.get("provider")) for a in attempts if isinstance(a, dict)]
        last_attempt = attempts[-1] if isinstance(attempts[-1], dict) else {}
        if len(set(providers_tried)) > 1:
            logger.info(
                "AI prefill succeeded via fallback provider",
                extra={
                    "feature": "event_prefill",
                    "provider_attempted": last_attempt.get("provider") or "unknown",
                    "model": getattr(result, "model", None) or last_attempt.get("model") or "unknown",
                    "error_category": None,
                    "http_status": 200,
                    "fallback_attempted": True,
                    "final_failure_category": None,
                },
            )

    sanitized = _sanitize_extracted_fields(result.parsed, source_description=description)
    extracted_fields: list[str] = []
    missing_fields: list[str] = []
    for field_key, label, is_required in _TRACKED_FORM_FIELDS:
        val = sanitized.get(field_key)
        has_value = bool(val) if isinstance(val, list) else (val is not None and str(val).strip() != "")
        if has_value:
            extracted_fields.append(label)
        elif is_required:
            missing_fields.append(label)

    return {
        "fields": sanitized,
        "extracted_fields": extracted_fields,
        "missing_fields": missing_fields,
        "ambiguity_notes": sanitized.get("ambiguity_notes", []),
        "additional_requirements": sanitized.get("additional_requirements", []),
    }
