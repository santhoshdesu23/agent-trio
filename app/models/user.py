"""User document model for MongoDB persistence."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.db.mongo import ensure_utc


@dataclass
class User:
    """Registered user account stored in the `users` MongoDB collection."""

    email: str
    password_hash: str
    full_name: str
    timezone: str = "UTC"
    is_active: bool = True
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_doc(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "email": self.email,
            "email_lower": self.email.strip().lower(),
            "password_hash": self.password_hash,
            "full_name": self.full_name,
            "timezone": self.timezone,
            "is_active": bool(self.is_active),
            "created_at": ensure_utc(self.created_at),
            "updated_at": ensure_utc(self.updated_at),
        }

    @classmethod
    def from_doc(cls, doc: dict[str, Any]) -> "User":
        return cls(
            id=uuid.UUID(str(doc["id"])),
            email=str(doc["email"]),
            password_hash=str(doc["password_hash"]),
            full_name=str(doc["full_name"]),
            timezone=str(doc.get("timezone") or "UTC"),
            is_active=bool(doc.get("is_active", True)),
            created_at=ensure_utc(doc.get("created_at")) or datetime.now(timezone.utc),
            updated_at=ensure_utc(doc.get("updated_at")) or datetime.now(timezone.utc),
        )

    def to_safe_dict(self) -> dict[str, object]:
        """Serialize non-sensitive user fields for API responses and templates."""
        return {
            "id": str(self.id),
            "email": self.email,
            "full_name": self.full_name,
            "timezone": self.timezone,
            "is_active": self.is_active,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

    def __repr__(self) -> str:
        return f"<User id={self.id} active={self.is_active}>"
