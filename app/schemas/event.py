"""Pydantic validation schemas for Phase 2 Event Management."""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, ClassVar
from zoneinfo import ZoneInfo, available_timezones

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_VALID_TIMEZONES = available_timezones() | {"UTC"}
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")

EVENT_TYPES: tuple[tuple[str, str], ...] = (
    ("conference", "Conference"),
    ("wedding", "Wedding"),
    ("workshop", "Workshop"),
    ("corporate", "Corporate Gathering"),
    ("birthday", "Birthday Celebration"),
    ("private_dinner", "Private Dinner"),
    ("gala", "Gala & Fundraiser"),
    ("meetup", "Community Meetup"),
    ("other", "Other"),
)
EVENT_TYPE_LABELS: dict[str, str] = dict(EVENT_TYPES)


def _parse_iso_datetime(value: Any, tz_name: str) -> datetime:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        raw = value.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
    else:
        raise ValueError("Invalid datetime format.")

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo(tz_name))
    return dt.astimezone(timezone.utc)


def _parse_decimal_budget(value: Any) -> Decimal:
    if isinstance(value, bool):
        raise ValueError("Budget must be a valid positive number.")
    try:
        dec = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Budget must be a valid monetary amount.") from exc
    if not dec.is_finite():
        raise ValueError("Budget must be a finite number.")
    if dec <= Decimal("0"):
        raise ValueError("Total budget must be greater than zero.")
    if dec > Decimal("999999999.99"):
        raise ValueError("Total budget exceeds maximum supported limit.")
    return dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class EventCreateInput(BaseModel):
    """Validated payload for creating an event (requires future start date/time)."""

    model_config = ConfigDict(str_strip_whitespace=True)
    _require_future_start: ClassVar[bool] = True

    title: str = Field(min_length=2, max_length=200)
    description: str = Field(default="", max_length=5000)
    event_type: str = Field(min_length=2, max_length=80)
    location: str = Field(min_length=2, max_length=255)
    timezone: str = Field(default="UTC", max_length=64)
    guest_count: int
    budget_total: Decimal
    currency: str = Field(default="INR", min_length=3, max_length=3)
    style_vibe: str = Field(default="", max_length=120)
    priorities: list[str] = Field(default_factory=list, max_length=15)
    custom_event_type: str = Field(default="", max_length=80)
    special_requirements: list[str] = Field(default_factory=list, max_length=20)

    # Supported schedule inputs (either ISO start_at/end_at OR date + time/duration)
    event_date: date | None = None
    end_date: date | None = None
    start_time: time | None = None
    end_time: time | None = None
    duration_minutes: int | None = None
    start_at: datetime | None = None
    end_at: datetime | None = None

    @field_validator("title", "location", mode="after")
    @classmethod
    def clean_required_text(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if len(cleaned) < 2:
            raise ValueError("Value must contain at least 2 non-space characters.")
        return cleaned

    @field_validator("event_type", mode="after")
    @classmethod
    def normalize_event_type(cls, value: str) -> str:
        cleaned = " ".join(value.split()).lower().replace(" ", "_")
        if len(cleaned) < 2:
            raise ValueError("Event type must be at least 2 characters.")
        return cleaned

    @field_validator("timezone", mode="after")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        tz = value or "UTC"
        if tz not in _VALID_TIMEZONES:
            raise ValueError("Please select a valid IANA timezone.")
        return tz

    @field_validator("guest_count", mode="before")
    @classmethod
    def validate_guest_count(cls, value: Any) -> int:
        if isinstance(value, bool):
            raise ValueError("Guest count must be a whole number.")
        try:
            count = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("Guest count must be a valid whole number.") from exc
        if count <= 0:
            raise ValueError("Guest count must be greater than zero.")
        if count > 100_000:
            raise ValueError("Guest count cannot exceed 100,000.")
        return count

    @field_validator("budget_total", mode="before")
    @classmethod
    def validate_budget_total(cls, value: Any) -> Decimal:
        return _parse_decimal_budget(value)

    @field_validator("currency", mode="before")
    @classmethod
    def validate_currency(cls, value: Any) -> str:
        code = str(value or "INR").strip().upper()
        if not _CURRENCY_RE.match(code):
            raise ValueError("Currency must be a 3-letter ISO code (e.g., INR, USD).")
        return code

    @field_validator("duration_minutes", mode="before")
    @classmethod
    def validate_duration_minutes(cls, value: Any) -> int | None:
        if value is None or value == "":
            return None
        if isinstance(value, bool):
            raise ValueError("Duration must be a whole number of minutes.")
        try:
            minutes = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("Duration must be a whole number of minutes.") from exc
        if minutes < 15 or minutes > 43_200:
            raise ValueError("Duration must be between 15 minutes and 30 days.")
        return minutes

    @model_validator(mode="after")
    def resolve_and_validate_schedule(self) -> "EventCreateInput":
        tz = ZoneInfo(self.timezone)
        resolved_start: datetime | None = None
        resolved_end: datetime | None = None

        if self.end_date is not None and self.event_date is not None and self.end_date < self.event_date:
            raise ValueError("End date cannot be earlier than start date.")

        if self.start_at is not None:
            resolved_start = _parse_iso_datetime(self.start_at, self.timezone)
            if self.end_at is not None:
                resolved_end = _parse_iso_datetime(self.end_at, self.timezone)
            elif self.duration_minutes is not None:
                resolved_end = resolved_start + timedelta(minutes=self.duration_minutes)
            else:
                raise ValueError("Provide either end_at or duration_minutes with start_at.")
        elif self.event_date is not None:
            effective_start_time = self.start_time or time(0, 0)
            local_start = datetime.combine(self.event_date, effective_start_time, tzinfo=tz)
            resolved_start = local_start.astimezone(timezone.utc)
            if self.end_time is not None:
                effective_end_date = self.end_date or self.event_date
                local_end = datetime.combine(effective_end_date, self.end_time, tzinfo=tz)
                resolved_end = local_end.astimezone(timezone.utc)
            elif self.duration_minutes is not None:
                resolved_end = resolved_start + timedelta(minutes=self.duration_minutes)
            else:
                effective_end_date = self.end_date or self.event_date
                local_end = datetime.combine(effective_end_date, time(23, 59), tzinfo=tz)
                resolved_end = local_end.astimezone(timezone.utc)
        else:
            raise ValueError(
                "Event date (or ISO start_at) is required."
            )

        now_utc = datetime.now(timezone.utc)
        if self._require_future_start and resolved_start <= now_utc:
            raise ValueError("Event start date and time must be in the future.")

        if resolved_end <= resolved_start:
            raise ValueError("Event end time must be after the start time.")

        duration_mins = (resolved_end - resolved_start).total_seconds() / 60
        if duration_mins < 15:
            raise ValueError("Event duration must be at least 15 minutes.")
        if duration_mins > 43_200:
            raise ValueError("Event duration cannot exceed 30 days.")

        self.start_at = resolved_start
        self.end_at = resolved_end
        return self


class EventUpdateInput(EventCreateInput):
    """Validated payload for editing an existing event (allows past start dates)."""

    _require_future_start: ClassVar[bool] = False


class EventPatchInput(BaseModel):
    """Partial update payload for PATCH /api/events/<id>."""

    model_config = ConfigDict(str_strip_whitespace=True)

    title: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    event_type: str | None = Field(default=None, min_length=2, max_length=80)
    location: str | None = Field(default=None, min_length=2, max_length=255)
    timezone: str | None = Field(default=None, max_length=64)
    guest_count: int | None = None
    budget_total: Decimal | None = None
    currency: str | None = None
    event_date: date | None = None
    end_date: date | None = None
    start_time: time | None = None
    end_time: time | None = None
    duration_minutes: int | None = None
    start_at: datetime | None = None
    end_at: datetime | None = None
