"""Pydantic validation schemas for Increment 3 Vendor Management."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


def _parse_optional_price(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("quoted_price must be a valid monetary amount.")
    try:
        dec = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("quoted_price must be a valid decimal number.") from exc
    if not dec.is_finite():
        raise ValueError("quoted_price must be a finite number.")
    if dec < Decimal("0"):
        raise ValueError("quoted_price cannot be negative.")
    if dec > Decimal("100000000.00"):
        raise ValueError("quoted_price exceeds maximum supported limit.")
    return dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


BookingStatusType = Literal[
    "not_contacted",
    "contacted",
    "quotation_received",
    "confirmed",
    "cancelled",
]


class VendorCreateInput(BaseModel):
    """Validated payload for creating a vendor scoped to an event."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=2, max_length=200)
    category: str = Field(min_length=2, max_length=100)
    contact_person: str | None = Field(default=None, max_length=150)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)
    quoted_price: Decimal | None = None
    currency: str = Field(default="USD", min_length=3, max_length=3)
    budget_category: str | None = Field(default=None, max_length=120)
    booking_status: BookingStatusType = "not_contacted"
    notes: str = Field(default="", max_length=2000)

    @field_validator("email", "contact_person", "phone", "budget_category", mode="before")
    @classmethod
    def _empty_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("quoted_price", mode="before")
    @classmethod
    def _validate_price(cls, value: Any) -> Decimal | None:
        return _parse_optional_price(value)

    @field_validator("currency", mode="before")
    @classmethod
    def _normalize_currency(cls, value: Any) -> str:
        text = str(value or "USD").strip().upper()
        if len(text) != 3 or not text.isalpha():
            raise ValueError("currency must be a 3-letter ISO code.")
        return text


class VendorUpdateInput(BaseModel):
    """Validated partial/full update payload for an existing vendor."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=2, max_length=200)
    category: str | None = Field(default=None, min_length=2, max_length=100)
    contact_person: str | None = Field(default=None, max_length=150)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)
    quoted_price: Decimal | None = None
    clear_quoted_price: bool = False
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    budget_category: str | None = Field(default=None, max_length=120)
    booking_status: BookingStatusType | None = None
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("email", "contact_person", "phone", "budget_category", mode="before")
    @classmethod
    def _empty_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("quoted_price", mode="before")
    @classmethod
    def _validate_price(cls, value: Any) -> Decimal | None:
        return _parse_optional_price(value)

    @field_validator("currency", mode="before")
    @classmethod
    def _normalize_currency(cls, value: Any) -> str | None:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        text = str(value).strip().upper()
        if len(text) != 3 or not text.isalpha():
            raise ValueError("currency must be a 3-letter ISO code.")
        return text


class VendorQuotationInput(BaseModel):
    """Validated quotation update payload."""

    model_config = ConfigDict(str_strip_whitespace=True)

    quoted_price: Decimal | None = None
    clear_quoted_price: bool = False
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    budget_category: str | None = Field(default=None, max_length=120)

    @field_validator("budget_category", mode="before")
    @classmethod
    def _empty_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("quoted_price", mode="before")
    @classmethod
    def _validate_price(cls, value: Any) -> Decimal | None:
        return _parse_optional_price(value)

    @field_validator("currency", mode="before")
    @classmethod
    def _normalize_currency(cls, value: Any) -> str | None:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        text = str(value).strip().upper()
        if len(text) != 3 or not text.isalpha():
            raise ValueError("currency must be a 3-letter ISO code.")
        return text


class VendorStatusInput(BaseModel):
    """Validated booking status transition payload."""

    booking_status: BookingStatusType
