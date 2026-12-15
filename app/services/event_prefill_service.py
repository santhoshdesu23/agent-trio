"""Natural-language event prefill service reusing GroqClient."""

from __future__ import annotations

import logging
import re
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Mapping

from flask import current_app

from app.ai.client import AIError, GroqClient
from app.schemas.event_prefill import EventPrefillOutput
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

EVENT_PREFILL_PROMPT_VERSION = "event_prefill_v2"

EVENT_PREFILL_SYSTEM_PROMPT = """You extract structured event form fields from a user's English or Hinglish description.
Return strict JSON matching the schema only.

Supported fields ONLY:
- title (Event name)
- event_type (Event type)
- event_date (Start date, YYYY-MM-DD)
- end_date (End date, YYYY-MM-DD, optional)
- location (Location)
- guest_count (Expected guest count)
- budget_total (Total budget, numeric)
- description (Description & notes)

Rules:
1. NEVER invent missing values. If a required field (title, event_type, event_date, location, guest_count, budget_total) is not explicitly stated or unambiguous, set it to null.
2. Convert Indian numbering accurately (e.g. "8 lakh" = 800000, "1.5 crore" = 15000000) into budget_total.
3. Extract complete dates (including natural-language dates such as "20 January 2027") as "YYYY-MM-DD". If only month/day is given (e.g. "February 15") without a year, set event_date to null and add an ambiguity_notes entry asking only for the missing year. Do not invent a year.
4. If only one date is supplied, set event_date to that date and leave end_date null.
5. NEVER include or ask about timezone, currency, start time, end time, or duration in ambiguity_notes. Do not warn about missing end_date or description.
6. Put extra details/constraints (e.g. "simple ceremony", "premium catering", "outdoor") in description and additional_requirements."""

_TRACKED_FORM_FIELDS: tuple[tuple[str, str, bool], ...] = (
    ("title", "Event name", True),
    ("event_type", "Event type", True),
    ("event_date", "Start date", True),
    ("end_date", "End date", False),
    ("location", "Location", True),
    ("guest_count", "Expected guest count", True),
    ("budget_total", "Total budget", True),
    ("description", "Description & notes", False),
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


def _sanitize_extracted_fields(parsed: EventPrefillOutput) -> dict[str, Any]:
    """Validate extracted 8-field prefill values deterministically before returning to UI."""
    data = parsed.model_dump(mode="json")

    parsed_dates: dict[str, date | None] = {}
    for date_key in ("event_date", "end_date"):
        raw_date = data.get(date_key)
        parsed_dates[date_key] = None
        if raw_date is not None:
            if not isinstance(raw_date, str) or not _DATE_RE.match(raw_date):
                data[date_key] = None
            else:
                try:
                    parsed_dates[date_key] = date.fromisoformat(raw_date)
                except ValueError:
                    data[date_key] = None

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
                "model": last_attempt.get("model") or getattr(result_model := getattr(client, "gemini_client", None), "model", None) or "unknown",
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

    sanitized = _sanitize_extracted_fields(result.parsed)
    extracted_fields: list[str] = []
    missing_fields: list[str] = []
    for field_key, label, is_required in _TRACKED_FORM_FIELDS:
        val = sanitized.get(field_key)
        if val is not None and str(val).strip() != "":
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
