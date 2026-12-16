"""Pydantic validation schemas for Increment 2 Plan Workspace editing."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _parse_non_negative_decimal(value: Any, field_name: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be a valid monetary amount.")
    try:
        dec = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{field_name} must be a valid decimal number.") from exc
    if not dec.is_finite():
        raise ValueError(f"{field_name} must be a finite number.")
    if dec < Decimal("0"):
        raise ValueError(f"{field_name} cannot be negative.")
    if dec > Decimal("100000000.00"):
        raise ValueError(f"{field_name} exceeds maximum supported limit.")
    return dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class ScheduleItemInput(BaseModel):
    """Validated schedule item payload for add/edit operations."""

    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=2, max_length=160)
    category: str = Field(min_length=2, max_length=100)
    start_offset_minutes: int = Field(ge=0, le=525600)
    duration_minutes: int = Field(ge=5, le=10080)
    assigned_role: str = Field(min_length=2, max_length=100)
    notes: str = Field(default="", max_length=500)
    priority: Literal["critical", "high", "medium", "low"] = "medium"
    dependencies: list[str] = Field(default_factory=list, max_length=20)
    buffer_minutes: int = Field(default=0, ge=0, le=1440)
    expected_updated_at: str | None = Field(default=None, max_length=64)


class ScheduleReorderInput(BaseModel):
    """Validated permutation of schedule item indices."""

    ordered_indices: list[int] = Field(min_length=1, max_length=200)
    expected_updated_at: str | None = Field(default=None, max_length=64)


class BudgetItemPatchInput(BaseModel):
    """Validated budget item update supporting Decimal estimated and actual amounts."""

    model_config = ConfigDict(str_strip_whitespace=True)

    category: str | None = Field(default=None, min_length=2, max_length=120)
    estimated_amount: Decimal | None = None
    actual_amount: Decimal | None = None
    committed_amount: Decimal | None = None
    paid_amount: Decimal | None = None
    locked: bool | None = None
    clear_actual_amount: bool = False
    price_source: Literal["ai_estimate", "user_input", "verified_quote"] | None = None
    rationale: str | None = Field(default=None, min_length=2, max_length=500)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    expected_updated_at: str | None = Field(default=None, max_length=64)

    @field_validator("estimated_amount", mode="before")
    @classmethod
    def _validate_estimated(cls, value: Any) -> Decimal | None:
        if value is None or value == "":
            return None
        return _parse_non_negative_decimal(value, "estimated_amount")

    @field_validator("actual_amount", "committed_amount", "paid_amount", mode="before")
    @classmethod
    def _validate_actual(cls, value: Any) -> Decimal | None:
        if value is None or value == "":
            return None
        return _parse_non_negative_decimal(value, "monetary_amount")

    @field_validator("currency", mode="before")
    @classmethod
    def _normalize_currency(cls, value: Any) -> str | None:
        if value is None or value == "":
            return None
        if not isinstance(value, str):
            raise ValueError("currency must be a 3-letter ISO code.")
        cleaned = value.strip().upper()
        if len(cleaned) != 3 or not cleaned.isalpha():
            raise ValueError("currency must be a 3-letter ISO code.")
        return cleaned


class ChecklistTaskInput(BaseModel):
    """Validated checklist task payload for add/edit operations."""

    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=2, max_length=200)
    category: str = Field(min_length=2, max_length=100)
    priority: Literal["critical", "high", "medium", "low"] = "medium"
    due_days_before_event: int = Field(ge=0, le=3650)
    assigned_role: str = Field(default="Organizer", min_length=2, max_length=100)
    status: Literal["todo", "in_progress", "done", "verified", "approved", "blocked"] = "todo"
    notes: str = Field(default="", max_length=500)
    dependencies: list[str] = Field(default_factory=list, max_length=20)
    expected_updated_at: str | None = Field(default=None, max_length=64)


class ChecklistTaskStatusInput(BaseModel):
    """Validated status transition for a checklist task."""

    status: Literal["todo", "in_progress", "done", "verified", "approved", "blocked"]
    expected_updated_at: str | None = Field(default=None, max_length=64)
