"""EventAssistantMessage document model for MongoDB persistence."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.db.mongo import ensure_utc

ASSISTANT_ROLES = ("user", "assistant")
ASSISTANT_RESPONSE_TYPES = ("informational", "recommendation", "action_proposal")


@dataclass
class EventAssistantMessage:
    """Persistent assistant message scoped to (event_id, user_id) in `event_assistant_messages`."""

    event_id: uuid.UUID
    user_id: uuid.UUID
    role: str
    content: str
    response_type: str = "informational"
    data_references: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    proposed_action: dict[str, Any] | None = None
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        if self.role not in ASSISTANT_ROLES:
            raise ValueError(f"Invalid assistant role '{self.role}'.")
        if self.response_type not in ASSISTANT_RESPONSE_TYPES:
            raise ValueError(f"Invalid response_type '{self.response_type}'.")

    def to_doc(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "event_id": str(self.event_id),
            "user_id": str(self.user_id),
            "role": self.role,
            "content": self.content,
            "response_type": self.response_type,
            "data_references": list(self.data_references or []),
            "assumptions": list(self.assumptions or []),
            "proposed_action": self.proposed_action,
            "created_at": ensure_utc(self.created_at),
        }

    @classmethod
    def from_doc(cls, doc: dict[str, Any]) -> "EventAssistantMessage":
        return cls(
            id=uuid.UUID(str(doc["id"])),
            event_id=uuid.UUID(str(doc["event_id"])),
            user_id=uuid.UUID(str(doc["user_id"])),
            role=str(doc["role"]),
            content=str(doc["content"]),
            response_type=str(doc.get("response_type") or "informational"),
            data_references=list(doc.get("data_references") or []),
            assumptions=list(doc.get("assumptions") or []),
            proposed_action=doc.get("proposed_action"),
            created_at=ensure_utc(doc.get("created_at")) or datetime.now(timezone.utc),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "id": str(self.id),
            "event_id": str(self.event_id),
            "user_id": str(self.user_id),
            "role": self.role,
            "content": self.content,
            "response_type": self.response_type,
            "data_references": list(self.data_references or []),
            "assumptions": list(self.assumptions or []),
            "proposed_action": self.proposed_action,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
