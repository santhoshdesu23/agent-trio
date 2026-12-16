"""Pydantic schemas for Natural-Language Event Quick Prefill."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.event import EVENT_TYPES

_ALLOWED_EVENT_TYPES = tuple(code for code, _ in EVENT_TYPES)

_EVENT_TYPE_SYNONYMS: dict[str, str] = {
    "conference": "conference",
    "summit": "conference",
    "seminar": "conference",
    "symposium": "conference",
    "roundtable": "conference",
    "tech conference": "conference",
    "wedding": "wedding",
    "marriage": "wedding",
    "marriage function": "wedding",
    "shaadi": "wedding",
    "shadi": "wedding",
    "sangeet": "wedding",
    "mehendi": "wedding",
    "reception": "wedding",
    "baraat": "wedding",
    "nikah": "wedding",
    "workshop": "workshop",
    "training": "workshop",
    "bootcamp": "workshop",
    "hackathon": "workshop",
    "corporate": "corporate",
    "corporate gathering": "corporate",
    "corporate event": "corporate",
    "offsite": "corporate",
    "team building": "corporate",
    "townhall": "corporate",
    "birthday": "birthday",
    "birthday celebration": "birthday",
    "birthday party": "birthday",
    "bday": "birthday",
    "janamdin": "birthday",
    "private dinner": "private_dinner",
    "dinner": "private_dinner",
    "dinner party": "private_dinner",
    "gala": "gala",
    "gala & fundraiser": "gala",
    "fundraiser": "gala",
    "charity gala": "gala",
    "meetup": "meetup",
    "community meetup": "meetup",
    "networking": "meetup",
    "other": "other",
}


def parse_indian_budget_number(raw: Any) -> float | None:
    """Parse numeric or Indian-unit budget expressions (e.g. '15 lakh', '15L', '₹15,00,000')."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if 0.0 < val <= 999999999.99 else None

    text = str(raw).strip()
    if not text:
        return None
    lower = text.lower().replace(",", "").replace("₹", "").replace("rs.", "").replace("rs", "").replace("inr", "").strip()
    if lower.startswith("-"):
        return None

    m = re.search(r"(\d+(?:\.\d+)?)\s*(crore|crores|cr|lakh|lakhs|lac|lacs|l|k)?\b", lower)
    if not m:
        return None
    try:
        num = float(m.group(1))
    except ValueError:
        return None
    unit = (m.group(2) or "").lower()
    multiplier = 1.0
    if unit in ("crore", "crores", "cr"):
        multiplier = 10_000_000.0
    elif unit in ("lakh", "lakhs", "lac", "lacs", "l"):
        multiplier = 100_000.0
    elif unit == "k":
        multiplier = 1_000.0
    total = num * multiplier
    if 0.0 < total <= 999999999.99:
        return total
    return None


def parse_positive_guest_count(raw: Any) -> int | None:
    """Parse positive guest count from int, float, or text like '500 people'."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if 1 <= raw <= 100000 else None
    if isinstance(raw, float):
        iv = int(raw)
        return iv if 1 <= iv <= 100000 else None
    text = str(raw).strip().replace(",", "")
    if not text or text.startswith("-"):
        return None
    m = re.search(r"(?<![-\d])(\d{1,6})\b", text)
    if not m:
        return None
    iv = int(m.group(1))
    return iv if 1 <= iv <= 100000 else None


class EventPrefillRequest(BaseModel):
    """Validated user request for natural-language event prefill."""

    model_config = ConfigDict(str_strip_whitespace=True)

    description: str = Field(min_length=5, max_length=2000)
    user_timezone: str = Field(default="UTC", max_length=64)

    @field_validator("description", mode="after")
    @classmethod
    def _validate_non_empty(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if len(cleaned) < 5:
            raise ValueError("Please enter at least 5 characters describing your event.")
        return cleaned


class EventPrefillOutput(BaseModel):
    """Strict structured extraction returned by the AI prefill helper.

    Missing or ambiguous fields must remain null rather than being invented.
    """

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=200)
    event_type: Literal[
        "conference",
        "wedding",
        "workshop",
        "corporate",
        "birthday",
        "private_dinner",
        "gala",
        "meetup",
        "other",
    ] | None = None
    custom_event_type: str | None = Field(default=None, max_length=80)
    event_date: str | None = Field(default=None, max_length=20)
    end_date: str | None = Field(default=None, max_length=20)
    location: str | None = Field(default=None, max_length=255)
    guest_count: int | None = Field(default=None, ge=1, le=100000)
    budget_total: float | None = Field(default=None, gt=0.0, le=999999999.99)
    description: str = Field(default="", max_length=5000)
    style_vibe: str | None = Field(default=None, max_length=120)
    priorities: list[str] = Field(default_factory=list, max_length=10)
    additional_requirements: list[str] = Field(default_factory=list, max_length=15)
    ambiguity_notes: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("title", "custom_event_type", "location", "style_vibe", mode="before")
    @classmethod
    def _clean_optional_text(cls, value: Any) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(str(value).split())
        return cleaned or None

    @field_validator("event_type", mode="before")
    @classmethod
    def _normalize_event_type(cls, value: Any) -> str | None:
        if value is None:
            return None
        raw = " ".join(str(value).strip().lower().replace("_", " ").replace("-", " ").split())
        if not raw:
            return None
        if raw in _EVENT_TYPE_SYNONYMS:
            return _EVENT_TYPE_SYNONYMS[raw]
        underscored = raw.replace(" ", "_")
        if underscored in _ALLOWED_EVENT_TYPES:
            return underscored
        for phrase, mapped in _EVENT_TYPE_SYNONYMS.items():
            if phrase in raw:
                return mapped
        return None

    @field_validator("guest_count", mode="before")
    @classmethod
    def _normalize_guest_count(cls, value: Any) -> int | None:
        return parse_positive_guest_count(value)

    @field_validator("budget_total", mode="before")
    @classmethod
    def _normalize_budget_total(cls, value: Any) -> float | None:
        return parse_indian_budget_number(value)

    @field_validator("description", mode="before")
    @classmethod
    def _normalize_description(cls, value: Any) -> str:
        if value is None:
            return ""
        return " ".join(str(value).split())[:5000]

    @field_validator("priorities", "additional_requirements", "ambiguity_notes", mode="before")
    @classmethod
    def _normalize_str_list(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            items = [x.strip() for x in value.split(",") if x.strip()]
        elif isinstance(value, list):
            items = [" ".join(str(x).split()) for x in value if str(x).strip()]
        else:
            return []
        return list(dict.fromkeys(items))
