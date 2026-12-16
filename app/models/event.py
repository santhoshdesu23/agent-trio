"""Event document model for MongoDB persistence."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any
from zoneinfo import ZoneInfo

from app.db.mongo import ensure_utc

EVENT_VALID_STATUSES = ("draft", "planning", "planned", "archived")


@dataclass
class Event:
    """User-owned event record stored in the `events` MongoDB collection."""

    owner_user_id: uuid.UUID
    title: str
    event_type: str
    start_at: datetime
    end_at: datetime
    location: str
    guest_count: int
    budget_total: Decimal
    description: str = ""
    timezone: str = "UTC"
    currency: str = "USD"
    status: str = "draft"
    style_vibe: str = ""
    priorities: list[str] = field(default_factory=list)
    custom_event_type: str = ""
    special_requirements: list[str] = field(default_factory=list)
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    vendors: list[Any] = field(default_factory=list, repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.budget_total, Decimal):
            self.budget_total = Decimal(str(self.budget_total)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        self.start_at = ensure_utc(self.start_at) or self.start_at
        self.end_at = ensure_utc(self.end_at) or self.end_at
        if self.status not in EVENT_VALID_STATUSES:
            raise ValueError(f"Invalid event status '{self.status}'.")
        if self.end_at <= self.start_at:
            raise ValueError("Event end_at must follow start_at.")
        if int(self.guest_count) <= 0:
            raise ValueError("Event guest_count must be positive.")
        if self.budget_total <= Decimal("0.00"):
            raise ValueError("Event budget_total must be positive.")

    @property
    def duration_minutes(self) -> int:
        """Return positive event duration in whole minutes."""
        delta = self.end_at - self.start_at
        return max(1, int(delta.total_seconds() // 60))

    @property
    def local_start(self) -> datetime:
        """Return start_at converted into the event's configured IANA timezone."""
        return self.start_at.astimezone(ZoneInfo(self.timezone or "UTC"))

    @property
    def local_end(self) -> datetime:
        """Return end_at converted into the event's configured IANA timezone."""
        return self.end_at.astimezone(ZoneInfo(self.timezone or "UTC"))

    def to_doc(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "owner_user_id": str(self.owner_user_id),
            "title": self.title,
            "title_lower": self.title.strip().lower(),
            "description": self.description,
            "event_type": self.event_type,
            "start_at": ensure_utc(self.start_at),
            "end_at": ensure_utc(self.end_at),
            "timezone": self.timezone,
            "location": self.location,
            "guest_count": int(self.guest_count),
            "budget_total": f"{self.budget_total:.2f}",
            "currency": self.currency.upper(),
            "status": self.status,
            "style_vibe": self.style_vibe,
            "priorities": list(self.priorities or []),
            "custom_event_type": self.custom_event_type,
            "special_requirements": list(self.special_requirements or []),
            "created_at": ensure_utc(self.created_at),
            "updated_at": ensure_utc(self.updated_at),
        }

    @classmethod
    def from_doc(cls, doc: dict[str, Any]) -> "Event":
        return cls(
            id=uuid.UUID(str(doc["id"])),
            owner_user_id=uuid.UUID(str(doc["owner_user_id"])),
            title=str(doc["title"]),
            description=str(doc.get("description") or ""),
            event_type=str(doc["event_type"]),
            start_at=ensure_utc(doc["start_at"]) or datetime.now(timezone.utc),
            end_at=ensure_utc(doc["end_at"]) or datetime.now(timezone.utc),
            timezone=str(doc.get("timezone") or "UTC"),
            location=str(doc["location"]),
            guest_count=int(doc["guest_count"]),
            budget_total=Decimal(str(doc["budget_total"])).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            ),
            currency=str(doc.get("currency") or "USD").upper(),
            status=str(doc.get("status") or "draft"),
            style_vibe=str(doc.get("style_vibe") or ""),
            priorities=[str(x) for x in (doc.get("priorities") or []) if str(x).strip()],
            custom_event_type=str(doc.get("custom_event_type") or ""),
            special_requirements=[str(x) for x in (doc.get("special_requirements") or []) if str(x).strip()],
            created_at=ensure_utc(doc.get("created_at")) or datetime.now(timezone.utc),
            updated_at=ensure_utc(doc.get("updated_at")) or datetime.now(timezone.utc),
        )

    def to_dict(self) -> dict[str, object]:
        """Serialize event fields cleanly for JSON API responses and templates."""
        local_start_dt = self.local_start
        local_end_dt = self.local_end
        return {
            "id": str(self.id),
            "owner_user_id": str(self.owner_user_id),
            "title": self.title,
            "description": self.description,
            "event_type": self.event_type,
            "event_date": local_start_dt.strftime("%Y-%m-%d"),
            "end_date": local_end_dt.strftime("%Y-%m-%d"),
            "start_time": local_start_dt.strftime("%H:%M"),
            "end_time": local_end_dt.strftime("%H:%M"),
            "start_at": self.start_at.isoformat(),
            "end_at": self.end_at.isoformat(),
            "duration_minutes": self.duration_minutes,
            "timezone": self.timezone,
            "location": self.location,
            "guest_count": self.guest_count,
            "budget_total": f"{Decimal(self.budget_total):.2f}",
            "currency": self.currency,
            "status": self.status,
            "style_vibe": self.style_vibe,
            "priorities": list(self.priorities or []),
            "custom_event_type": self.custom_event_type,
            "special_requirements": list(self.special_requirements or []),
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

    def __repr__(self) -> str:
        return f"<Event id={self.id} owner={self.owner_user_id}>"
