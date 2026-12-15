"""Database connectivity and health verification service (MongoDB)."""

from __future__ import annotations

from pymongo.errors import PyMongoError

from app.db.mongo import get_mongo_db


def check_database_health() -> bool:
    """Verify MongoDB connection with a lightweight ping command."""
    try:
        get_mongo_db().command("ping")
        return True
    except (PyMongoError, RuntimeError):
        return False
