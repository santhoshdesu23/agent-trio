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

        def _existing_names(collection_name: str) -> set[str]:
            try:
                return set(database[collection_name].index_information().keys())
            except PyMongoError:
                return set()

        def _ensure_standard(
            collection_name: str,
            specs: list[tuple[list[tuple[str, int]], str, bool]],
        ) -> None:
            existing = _existing_names(collection_name)
            col = database[collection_name]
            for keys, name, unique in specs:
                if name not in existing:
                    col.create_index(keys, unique=unique, name=name)

        # 1. users
        _ensure_standard(
            "users",
            [
                ([("id", ASCENDING)], "uq_users_id", True),
                ([("email_lower", ASCENDING)], "uq_users_email_lower", True),
            ],
        )

        # 2. events
        _ensure_standard(
            "events",
            [
                ([("id", ASCENDING)], "uq_events_id", True),
                ([("owner_user_id", ASCENDING), ("start_at", ASCENDING)], "ix_events_owner_start", False),
                ([("owner_user_id", ASCENDING), ("title_lower", ASCENDING), ("start_at", ASCENDING)], "uq_events_owner_title_start", True),
            ],
        )

        # 3. event_plans
        _ensure_standard(
            "event_plans",
            [
                ([("id", ASCENDING)], "uq_event_plans_id", True),
                ([("event_id", ASCENDING), ("version_number", DESCENDING)], "uq_event_plans_event_version", True),
            ],
        )
        if "uq_event_plans_current_event" not in _existing_names("event_plans"):
            _create_partial_index_safe(
                database["event_plans"],
                [("event_id", ASCENDING)],
                name="uq_event_plans_current_event",
                unique=True,
                partial_filter={"is_current": True},
            )

        # 4. agent_runs
        _ensure_standard(
            "agent_runs",
            [
                ([("id", ASCENDING)], "uq_agent_runs_id", True),
                ([("event_id", ASCENDING), ("created_at", DESCENDING)], "ix_agent_runs_event_created", False),
            ],
        )
        if "uq_agent_runs_active_event" not in _existing_names("agent_runs"):
            _create_partial_index_safe(
                database["agent_runs"],
                [("event_id", ASCENDING)],
                name="uq_agent_runs_active_event",
                unique=True,
                partial_filter={"status": {"$in": ["pending", "running"]}},
            )

        # 5. agent_logs
        _ensure_standard(
            "agent_logs",
            [
                ([("id", ASCENDING)], "uq_agent_logs_id", True),
                ([("agent_run_id", ASCENDING), ("execution_sequence", ASCENDING)], "ix_agent_logs_run_seq", False),
                ([("agent_run_id", ASCENDING), ("execution_order", ASCENDING)], "ix_agent_logs_run_order", False),
            ],
        )

        # 6. event_vendors
        _ensure_standard(
            "event_vendors",
            [
                ([("id", ASCENDING)], "uq_event_vendors_id", True),
                ([("event_id", ASCENDING), ("created_at", DESCENDING)], "ix_event_vendors_event_created", False),
                ([("event_id", ASCENDING), ("category", ASCENDING)], "ix_event_vendors_event_category", False),
                ([("event_id", ASCENDING), ("booking_status", ASCENDING)], "ix_event_vendors_event_status", False),
                ([("event_id", ASCENDING), ("category", ASCENDING), ("name", ASCENDING)], "uq_event_vendors_event_cat_name", True),
            ],
        )

        # 7. event_assistant_messages
        _ensure_standard(
            "event_assistant_messages",
            [
                ([("id", ASCENDING)], "uq_assistant_msgs_id", True),
                ([("event_id", ASCENDING), ("user_id", ASCENDING), ("created_at", ASCENDING)], "ix_assistant_msgs_event_user_created", False),
            ],
        )

        # 8. event_shares
        _ensure_standard(
            "event_shares",
            [
                ([("id", ASCENDING)], "uq_event_shares_id", True),
                ([("token_hash", ASCENDING)], "uq_event_shares_token_hash", True),
                ([("event_id", ASCENDING), ("revoked", ASCENDING)], "ix_event_shares_event_revoked", False),
            ],
        )

        # 9. event_approvals
        _ensure_standard(
            "event_approvals",
            [
                ([("id", ASCENDING)], "uq_event_approvals_id", True),
                ([("event_id", ASCENDING), ("approved_at", DESCENDING)], "ix_event_approvals_event_time", False),
            ],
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
