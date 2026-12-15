"""MongoDB connection manager, index initialization, and health helpers."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from flask import current_app
from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.database import Database
from pymongo.errors import OperationFailure, PyMongoError


def extract_database_name(uri: str, configured_name: str = "") -> str:
    """Resolve database name from explicit config or MongoDB URI path."""
    if configured_name and configured_name.strip():
        return configured_name.strip()
    if uri:
        parsed = urlparse(uri)
        path_db = (parsed.path or "").lstrip("/").split("?")[0].strip()
        if path_db:
            return path_db
    return "agent_trio"


class MongoManager:
    """Manages PyMongo client lifecycle and collection index initialization."""

    def __init__(self) -> None:
        self._client: MongoClient | None = None
        self._db_name: str = "agent_trio"

    def init_app(self, app) -> None:
        uri = str(app.config.get("MONGODB_URI") or "").strip()
        db_name = extract_database_name(
            uri, str(app.config.get("MONGODB_DATABASE") or "")
        )
        override = app.config.get("MONGO_CLIENT_OVERRIDE")
        if override is not None:
            client = override
        else:
            timeout_ms = int(app.config.get("MONGODB_CONNECT_TIMEOUT_MS", 5000))
            sel_timeout_ms = int(app.config.get("MONGODB_SERVER_SELECTION_TIMEOUT_MS", 5000))
            pool_size = int(app.config.get("MONGODB_MAX_POOL_SIZE", 50))
            client = MongoClient(
                uri,
                tz_aware=True,
                tzinfo=timezone.utc,
                connectTimeoutMS=timeout_ms,
                serverSelectionTimeoutMS=sel_timeout_ms,
                maxPoolSize=pool_size,
            )

        app_mgr = MongoManager()
        app_mgr._client = client
        app_mgr._db_name = db_name
        app.extensions["mongo"] = app_mgr

        # Keep module-level reference updated only if unset
        if self._client is None:
            self._client = client
            self._db_name = db_name

        if not app.config.get("SKIP_INDEX_INIT", False):
            try:
                app_mgr.ensure_indexes()
            except PyMongoError as exc:
                app.logger.warning("Deferred MongoDB index initialization: %s", exc)

    @property
    def client(self) -> MongoClient:
        if self._client is None:
            raise RuntimeError("MongoDB client has not been initialized.")
        return self._client

    @property
    def db(self) -> Database:
        return self.client[self._db_name]

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None

    def ensure_indexes(self) -> None:
        """Create required unique and compound indexes across all Agent Trio collections."""
        database = self.db
        try:
            existing = database["event_assistant_messages"].index_information()
            if "ix_assistant_msgs_event_user_created" in existing:
                return
        except PyMongoError:
            pass

        # 1. users
        database["users"].create_index([("id", ASCENDING)], unique=True, name="uq_users_id")
        database["users"].create_index([("email_lower", ASCENDING)], unique=True, name="uq_users_email_lower")

        # 2. events
        database["events"].create_index([("id", ASCENDING)], unique=True, name="uq_events_id")
        database["events"].create_index(
            [("owner_user_id", ASCENDING), ("start_at", ASCENDING)],
            name="ix_events_owner_start",
        )
        database["events"].create_index(
            [("owner_user_id", ASCENDING), ("title_lower", ASCENDING), ("start_at", ASCENDING)],
            unique=True,
            name="uq_events_owner_title_start",
        )

        # 3. event_plans
        database["event_plans"].create_index([("id", ASCENDING)], unique=True, name="uq_event_plans_id")
        database["event_plans"].create_index(
            [("event_id", ASCENDING), ("version_number", DESCENDING)],
            unique=True,
            name="uq_event_plans_event_version",
        )
        _create_partial_index_safe(
            database["event_plans"],
            [("event_id", ASCENDING)],
            name="uq_event_plans_current_event",
            unique=True,
            partial_filter={"is_current": True},
        )

        # 4. agent_runs
        database["agent_runs"].create_index([("id", ASCENDING)], unique=True, name="uq_agent_runs_id")
        database["agent_runs"].create_index(
            [("event_id", ASCENDING), ("created_at", DESCENDING)],
            name="ix_agent_runs_event_created",
        )
        _create_partial_index_safe(
            database["agent_runs"],
            [("event_id", ASCENDING)],
            name="uq_agent_runs_active_event",
            unique=True,
            partial_filter={"status": {"$in": ["pending", "running"]}},
        )

        # 5. agent_logs
        database["agent_logs"].create_index([("id", ASCENDING)], unique=True, name="uq_agent_logs_id")
        database["agent_logs"].create_index(
            [("agent_run_id", ASCENDING), ("execution_sequence", ASCENDING)],
            name="ix_agent_logs_run_seq",
        )
        database["agent_logs"].create_index(
            [("agent_run_id", ASCENDING), ("execution_order", ASCENDING)],
            name="ix_agent_logs_run_order",
        )

        # 6. event_vendors
        database["event_vendors"].create_index([("id", ASCENDING)], unique=True, name="uq_event_vendors_id")
        database["event_vendors"].create_index(
            [("event_id", ASCENDING), ("created_at", DESCENDING)],
            name="ix_event_vendors_event_created",
        )
        database["event_vendors"].create_index(
            [("event_id", ASCENDING), ("category", ASCENDING)],
            name="ix_event_vendors_event_category",
        )
        database["event_vendors"].create_index(
            [("event_id", ASCENDING), ("booking_status", ASCENDING)],
            name="ix_event_vendors_event_status",
        )
        database["event_vendors"].create_index(
            [("event_id", ASCENDING), ("category", ASCENDING), ("name", ASCENDING)],
            unique=True,
            name="uq_event_vendors_event_cat_name",
        )

        # 7. event_assistant_messages
        database["event_assistant_messages"].create_index([("id", ASCENDING)], unique=True, name="uq_assistant_msgs_id")
        database["event_assistant_messages"].create_index(
            [("event_id", ASCENDING), ("user_id", ASCENDING), ("created_at", ASCENDING)],
            name="ix_assistant_msgs_event_user_created",
        )


def _create_partial_index_safe(
    collection,
    keys: list[tuple[str, int]],
    *,
    name: str,
    unique: bool,
    partial_filter: dict[str, Any],
) -> None:
    """Create partial unique index in MongoDB (only falls back on mongomock NotImplementedError)."""
    try:
        collection.create_index(
            keys,
            name=name,
            unique=unique,
            partialFilterExpression=partial_filter,
        )
    except NotImplementedError:
        collection.create_index(keys, name=f"{name}_fallback", unique=False)


def get_mongo_db() -> Database:
    """Return the active MongoDB database instance from Flask extensions."""
    ext = current_app.extensions.get("mongo")
    if ext is None:
        raise RuntimeError("MongoDB extension is not initialized on current_app.")
    return ext.db


def ensure_utc(dt: datetime | None) -> datetime | None:
    """Normalize a datetime from MongoDB/mongomock to millisecond-precision UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.replace(microsecond=(dt.microsecond // 1000) * 1000)
