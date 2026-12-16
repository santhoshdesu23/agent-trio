"""Pydantic schemas for Natural-Language Event Quick Prefill."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.event import EVENT_TYPES

_ALLOWED_EVENT_TYPES = tuple(code for code, _ in EVENT_TYPES)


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
    """Strict structured extraction returned by the AI prefill helper (8-field form).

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
