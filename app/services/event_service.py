"""Business logic for Event Management with strict ownership checks (MongoDB)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from pymongo import ASCENDING, DESCENDING
from pymongo.errors import DuplicateKeyError

from app.db.mongo import get_mongo_db
from app.models.event import Event
from app.models.vendor import EventVendor
from app.schemas.event import EventCreateInput, EventPatchInput, EventUpdateInput


class EventError(Exception):
    """Base event domain exception."""


class EventNotFoundError(EventError):
    """Raised when an event does not exist or ID is malformed."""


class EventPermissionError(EventError):
    """Raised when a user attempts to access or modify another user's event."""


class DuplicateEventError(EventError):
    """Raised when creating/updating a duplicate event title at the same start time."""


def list_user_events(user_id: uuid.UUID) -> list[Event]:
    """Return all events owned by user_id ordered chronologically."""
    db = get_mongo_db()
    cursor = db["events"].find({"owner_user_id": str(user_id)}).sort(
        [("start_at", ASCENDING), ("created_at", DESCENDING)]
    )
    return [Event.from_doc(doc) for doc in cursor]


def get_user_event(event_id: str, user_id: uuid.UUID) -> Event:
    """Fetch an event owned by user_id; return 404 semantics if missing or unowned."""
    try:
        event_uuid = uuid.UUID(str(event_id))
    except ValueError as exc:
        raise EventNotFoundError("Event not found.") from exc

    db = get_mongo_db()
    doc = db["events"].find_one({"id": str(event_uuid)})
    if doc is None or str(doc.get("owner_user_id")) != str(user_id):
        raise EventNotFoundError("Event not found.")

    event = Event.from_doc(doc)
    vendor_docs = db["event_vendors"].find({"event_id": str(event.id)}).sort("created_at", DESCENDING)
    event.vendors = [EventVendor.from_doc(v) for v in vendor_docs]
    return event


def _ensure_not_duplicate(
    owner_user_id: uuid.UUID,
    title: str,
    start_at: datetime,
    *,
    exclude_event_id: uuid.UUID | None = None,
) -> None:
    query: dict[str, Any] = {
        "owner_user_id": str(owner_user_id),
        "title_lower": title.strip().lower(),
        "start_at": start_at,
    }
    if exclude_event_id is not None:
        query["id"] = {"$ne": str(exclude_event_id)}
    if get_mongo_db()["events"].find_one(query) is not None:
        raise DuplicateEventError(
            "You already have an event with this name scheduled at the exact same start time."
        )


def create_event(user_id: uuid.UUID, payload: EventCreateInput) -> Event:
    """Create and persist a validated event owned strictly by user_id."""
    _ensure_not_duplicate(user_id, payload.title, payload.start_at)

    event = Event(
        owner_user_id=user_id,
        title=payload.title,
        description=payload.description,
        event_type=payload.event_type,
        start_at=payload.start_at,
        end_at=payload.end_at,
        timezone=payload.timezone,
        location=payload.location,
        guest_count=payload.guest_count,
        budget_total=payload.budget_total,
        currency=payload.currency,
        status="draft",
        style_vibe=payload.style_vibe,
        priorities=list(payload.priorities or []),
        custom_event_type=payload.custom_event_type,
        special_requirements=list(payload.special_requirements or []),
    )

    try:
        get_mongo_db()["events"].insert_one(event.to_doc())
    except DuplicateKeyError as exc:
        raise DuplicateEventError(
            "You already have an event with this name scheduled at the exact same start time."
        ) from exc

    return event


def merge_patch_with_event(event: Event, patch: EventPatchInput) -> EventUpdateInput:
    """Merge partial PATCH fields onto an existing event and run full validation."""
    raw_patch = patch.model_dump(exclude_unset=True)
    merged: dict[str, Any] = {
        "title": raw_patch.get("title", event.title),
        "description": raw_patch.get("description", event.description),
        "event_type": raw_patch.get("event_type", event.event_type),
        "location": raw_patch.get("location", event.location),
        "timezone": raw_patch.get("timezone", event.timezone),
        "guest_count": raw_patch.get("guest_count", event.guest_count),
        "budget_total": raw_patch.get("budget_total", event.budget_total),
        "currency": raw_patch.get("currency", event.currency),
        "style_vibe": raw_patch.get("style_vibe", event.style_vibe),
        "priorities": raw_patch.get("priorities", event.priorities),
        "custom_event_type": raw_patch.get("custom_event_type", event.custom_event_type),
        "special_requirements": raw_patch.get("special_requirements", event.special_requirements),
    }

    has_date_fields = any(
        key in raw_patch
        for key in ("event_date", "end_date", "start_time", "end_time", "duration_minutes")
    )
    has_iso_fields = any(key in raw_patch for key in ("start_at", "end_at"))

    if has_iso_fields:
        merged["start_at"] = raw_patch.get("start_at", event.start_at)
        if "end_at" in raw_patch:
            merged["end_at"] = raw_patch["end_at"]
        elif "duration_minutes" in raw_patch:
            merged["duration_minutes"] = raw_patch["duration_minutes"]
        else:
            merged["end_at"] = event.end_at
    elif has_date_fields:
        local_start = event.local_start
        local_end = event.local_end
        merged["event_date"] = raw_patch.get("event_date", local_start.date())
        merged["end_date"] = raw_patch.get("end_date", local_end.date())
        merged["start_time"] = raw_patch.get("start_time", local_start.time().replace(tzinfo=None))
        if "end_time" in raw_patch:
            merged["end_time"] = raw_patch["end_time"]
        elif "duration_minutes" in raw_patch:
            merged["duration_minutes"] = raw_patch["duration_minutes"]
        else:
            merged["end_time"] = local_end.time().replace(tzinfo=None)
    else:
        merged["start_at"] = event.start_at
        merged["end_at"] = event.end_at

    return EventUpdateInput(**merged)


def update_event(
    event: Event,
    user_id: uuid.UUID,
    payload: EventCreateInput,
) -> Event:
    """Update an owned event atomically."""
    if event.owner_user_id != user_id:
        raise EventNotFoundError("Event not found.")

    _ensure_not_duplicate(
        user_id,
        payload.title,
        payload.start_at,
        exclude_event_id=event.id,
    )

    now = datetime.now(timezone.utc)
    event.title = payload.title
    event.description = payload.description
    event.event_type = payload.event_type
    event.start_at = payload.start_at
    event.end_at = payload.end_at
    event.timezone = payload.timezone
    event.location = payload.location
    event.guest_count = payload.guest_count
    event.budget_total = payload.budget_total
    event.currency = payload.currency
    event.style_vibe = payload.style_vibe
    event.priorities = list(payload.priorities or [])
    event.custom_event_type = payload.custom_event_type
    event.special_requirements = list(payload.special_requirements or [])
    event.updated_at = now

    try:
        get_mongo_db()["events"].update_one(
            {"id": str(event.id), "owner_user_id": str(user_id)},
            {"$set": event.to_doc()},
        )
    except DuplicateKeyError as exc:
        raise DuplicateEventError(
            "You already have an event with this name scheduled at the exact same start time."
        ) from exc

    return event


def delete_event(event: Event, user_id: uuid.UUID) -> None:
    """Delete an owned event and cascade-delete all dependent documents."""
    if event.owner_user_id != user_id:
        raise EventNotFoundError("Event not found.")

    db = get_mongo_db()
    eid = str(event.id)
    run_ids = [doc["id"] for doc in db["agent_runs"].find({"event_id": eid}, {"id": 1})]
    if run_ids:
        db["agent_logs"].delete_many({"agent_run_id": {"$in": run_ids}})
    db["agent_runs"].delete_many({"event_id": eid})
    db["event_plans"].delete_many({"event_id": eid})
    db["event_vendors"].delete_many({"event_id": eid})
    db["event_assistant_messages"].delete_many({"event_id": eid})
    db["events"].delete_one({"id": eid, "owner_user_id": str(user_id)})
