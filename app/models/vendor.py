"""EventVendor document model for MongoDB persistence."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from app.db.mongo import ensure_utc

VENDOR_BOOKING_STATUSES: tuple[str, ...] = (
    "not_contacted",
    "contacted",
    "quotation_received",
    "confirmed",
    "cancelled",
)


@dataclass
class EventVendor:
    """User-managed vendor record stored in `event_vendors` collection."""

    event_id: uuid.UUID
    created_by_user_id: uuid.UUID
    name: str
    category: str
    contact_person: str | None = None
    email: str | None = None
    phone: str | None = None
    quoted_price: Decimal | None = None
    currency: str = "USD"
    budget_category: str | None = None
    booking_status: str = "not_contacted"
    notes: str = ""
    included_services: list[str] = field(default_factory=list)
    excluded_services: list[str] = field(default_factory=list)
    cancellation_terms: str = ""
    additional_fees: str = ""
    quote_source_ref: str = ""
    quote_verified: bool = False
    decision_history: list[dict[str, Any]] = field(default_factory=list)
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        if self.booking_status not in VENDOR_BOOKING_STATUSES:
            raise ValueError(f"Invalid booking_status '{self.booking_status}'.")
        if self.quoted_price is not None:
            dec = Decimal(str(self.quoted_price)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if dec < Decimal("0.00"):
                raise ValueError("quoted_price cannot be negative.")
            self.quoted_price = dec
        self.currency = str(self.currency or "USD").upper()
        if len(self.currency) != 3:
            raise ValueError("currency must be a 3-letter ISO code.")

    def to_doc(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "event_id": str(self.event_id),
            "created_by_user_id": str(self.created_by_user_id),
            "name": self.name,
            "category": self.category,
            "contact_person": self.contact_person,
            "email": self.email,
            "phone": self.phone,
            "quoted_price": f"{self.quoted_price:.2f}" if self.quoted_price is not None else None,
            "currency": self.currency,
            "budget_category": self.budget_category,
            "booking_status": self.booking_status,
            "notes": self.notes,
            "included_services": list(self.included_services or []),
            "excluded_services": list(self.excluded_services or []),
            "cancellation_terms": self.cancellation_terms,
            "additional_fees": self.additional_fees,
            "quote_source_ref": self.quote_source_ref,
            "quote_verified": bool(self.quote_verified),
            "decision_history": list(self.decision_history or []),
            "created_at": ensure_utc(self.created_at),
            "updated_at": ensure_utc(self.updated_at),
        }

    @classmethod
    def from_doc(cls, doc: dict[str, Any]) -> "EventVendor":
        raw_price = doc.get("quoted_price")
        return cls(
            id=uuid.UUID(str(doc["id"])),
            event_id=uuid.UUID(str(doc["event_id"])),
            created_by_user_id=uuid.UUID(str(doc["created_by_user_id"])),
            name=str(doc["name"]),
            category=str(doc["category"]),
            contact_person=doc.get("contact_person"),
            email=doc.get("email"),
            phone=doc.get("phone"),
            quoted_price=Decimal(str(raw_price)) if raw_price is not None else None,
            currency=str(doc.get("currency") or "USD").upper(),
            budget_category=doc.get("budget_category"),
            booking_status=str(doc.get("booking_status") or "not_contacted"),
            notes=str(doc.get("notes") or ""),
            included_services=[str(x) for x in (doc.get("included_services") or []) if str(x).strip()],
            excluded_services=[str(x) for x in (doc.get("excluded_services") or []) if str(x).strip()],
            cancellation_terms=str(doc.get("cancellation_terms") or ""),
            additional_fees=str(doc.get("additional_fees") or ""),
            quote_source_ref=str(doc.get("quote_source_ref") or ""),
            quote_verified=bool(doc.get("quote_verified", False)),
            decision_history=list(doc.get("decision_history") or []),
            created_at=ensure_utc(doc.get("created_at")) or datetime.now(timezone.utc),
            updated_at=ensure_utc(doc.get("updated_at")) or datetime.now(timezone.utc),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "id": str(self.id),
            "event_id": str(self.event_id),
            "created_by_user_id": str(self.created_by_user_id),
            "name": self.name,
            "category": self.category,
            "contact_person": self.contact_person,
            "email": self.email,
            "phone": self.phone,
            "quoted_price": f"{Decimal(self.quoted_price):.2f}" if self.quoted_price is not None else None,
            "currency": self.currency,
            "budget_category": self.budget_category,
            "booking_status": self.booking_status,
            "notes": self.notes,
            "included_services": list(self.included_services or []),
            "excluded_services": list(self.excluded_services or []),
            "cancellation_terms": self.cancellation_terms,
            "additional_fees": self.additional_fees,
            "quote_source_ref": self.quote_source_ref,
            "quote_verified": bool(self.quote_verified),
            "decision_history": list(self.decision_history or []),
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
