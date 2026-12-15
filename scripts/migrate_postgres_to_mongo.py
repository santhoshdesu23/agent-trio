"""Standalone, repeatable PostgreSQL -> MongoDB data migration utility.

Reads from LEGACY_DATABASE_URL (read-only) and writes idempotently to MONGODB_URI /
MONGODB_DATABASE in dependency-safe order, preserving UUIDs, timestamps, Decimal
precision, JSONB structures, and plan/run history.

Usage:
    python scripts/migrate_postgres_to_mongo.py
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from pymongo import MongoClient


@dataclass
class TableMigrationStats:
    source_count: int = 0
    inserted_count: int = 0
    skipped_duplicate_count: int = 0
    failed_count: int = 0
    destination_count: int = 0
    errors: list[str] = field(default_factory=list)


def _norm_dt(val: Any) -> datetime | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    return val


def _norm_dec(val: Any) -> str | None:
    if val is None:
        return None
    return f"{Decimal(str(val)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}"


def transform_user_row(row: dict[str, Any]) -> dict[str, Any]:
    email = str(row["email"])
    return {
        "id": str(row["id"]),
        "email": email,
        "email_lower": email.strip().lower(),
        "password_hash": str(row["password_hash"]),
        "full_name": str(row["full_name"]),
        "timezone": str(row.get("timezone") or "UTC"),
        "is_active": bool(row.get("is_active", True)),
        "created_at": _norm_dt(row.get("created_at")),
        "updated_at": _norm_dt(row.get("updated_at")),
    }


def transform_event_row(row: dict[str, Any]) -> dict[str, Any]:
    title = str(row["title"])
    return {
        "id": str(row["id"]),
        "owner_user_id": str(row["owner_user_id"]),
        "title": title,
        "title_lower": title.strip().lower(),
        "description": str(row.get("description") or ""),
        "event_type": str(row["event_type"]),
        "start_at": _norm_dt(row["start_at"]),
        "end_at": _norm_dt(row["end_at"]),
        "timezone": str(row.get("timezone") or "UTC"),
        "location": str(row["location"]),
        "guest_count": int(row["guest_count"]),
        "budget_total": _norm_dec(row["budget_total"]) or "0.00",
        "currency": str(row.get("currency") or "USD").upper(),
        "status": str(row.get("status") or "draft"),
        "created_at": _norm_dt(row.get("created_at")),
        "updated_at": _norm_dt(row.get("updated_at")),
    }


def transform_agent_run_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "event_id": str(row["event_id"]),
        "triggered_by_user_id": str(row["triggered_by_user_id"]),
        "status": str(row["status"]),
        "current_stage": str(row["current_stage"]),
        "ai_provider": str(row.get("ai_provider") or "groq"),
        "ai_model": str(row.get("ai_model") or "unconfigured"),
        "prompt_tokens": int(row.get("prompt_tokens") or 0),
        "completion_tokens": int(row.get("completion_tokens") or 0),
        "total_tokens": int(row.get("total_tokens") or 0),
        "error_message": row.get("error_message"),
        "started_at": _norm_dt(row.get("started_at")),
        "completed_at": _norm_dt(row.get("completed_at")),
        "created_at": _norm_dt(row.get("created_at")),
    }


def transform_agent_log_row(row: dict[str, Any]) -> dict[str, Any]:
    inp = dict(row.get("input_payload") or {})
    meta = inp.get("_execution_meta") if isinstance(inp.get("_execution_meta"), dict) else {}
    return {
        "id": str(row["id"]),
        "agent_run_id": str(row["agent_run_id"]),
        "agent_role": str(row["agent_role"]),
        "execution_order": int(row["execution_order"]),
        "execution_sequence": int(meta.get("execution_sequence", row["execution_order"])),
        "correction_attempt": int(meta.get("correction_attempt", 0)),
        "api_key_slot": str(row["api_key_slot"]),
        "prompt_version": str(row["prompt_version"]),
        "status": str(row["status"]),
        "input_payload": inp,
        "output_payload": row.get("output_payload"),
        "raw_response_excerpt": row.get("raw_response_excerpt"),
        "error_detail": row.get("error_detail"),
        "latency_ms": row.get("latency_ms"),
        "prompt_tokens": int(row.get("prompt_tokens") or 0),
        "completion_tokens": int(row.get("completion_tokens") or 0),
        "total_tokens": int(row.get("total_tokens") or 0),
        "created_at": _norm_dt(row.get("created_at")),
    }


def transform_event_plan_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "event_id": str(row["event_id"]),
        "agent_run_id": str(row["agent_run_id"]) if row.get("agent_run_id") else None,
        "created_by_user_id": str(row["created_by_user_id"]),
        "version_number": int(row["version_number"]),
        "status": str(row.get("status") or "draft"),
        "is_current": bool(row.get("is_current", True)),
        "ai_verified": bool(row.get("ai_verified", False)),
        "strategy_summary": str(row.get("strategy_summary") or ""),
        "total_estimated_cost": _norm_dec(row.get("total_estimated_cost")) or "0.00",
        "currency": str(row.get("currency") or "USD").upper(),
        "mastermind_output": dict(row.get("mastermind_output") or {}),
        "workhorse_output": dict(row.get("workhorse_output") or {}),
        "devils_advocate_output": dict(row.get("devils_advocate_output") or {}),
        "schedule_items": list(row.get("schedule_items") or []),
        "budget_items": list(row.get("budget_items") or []),
        "checklist_tasks": list(row.get("checklist_tasks") or []),
        "review_issues": list(row.get("review_issues") or []),
        "created_at": _norm_dt(row.get("created_at")),
        "updated_at": _norm_dt(row.get("updated_at")),
    }


def transform_vendor_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "event_id": str(row["event_id"]),
        "created_by_user_id": str(row["created_by_user_id"]),
        "name": str(row["name"]),
        "category": str(row["category"]),
        "contact_person": row.get("contact_person"),
        "email": row.get("email"),
        "phone": row.get("phone"),
        "quoted_price": _norm_dec(row.get("quoted_price")),
        "currency": str(row.get("currency") or "USD").upper(),
        "budget_category": row.get("budget_category"),
        "booking_status": str(row.get("booking_status") or "not_contacted"),
        "notes": str(row.get("notes") or ""),
        "created_at": _norm_dt(row.get("created_at")),
        "updated_at": _norm_dt(row.get("updated_at")),
    }


def transform_assistant_message_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "event_id": str(row["event_id"]),
        "user_id": str(row["user_id"]),
        "role": str(row["role"]),
        "content": str(row["content"]),
        "response_type": str(row.get("response_type") or "informational"),
        "data_references": list(row.get("data_references") or []),
        "assumptions": list(row.get("assumptions") or []),
        "proposed_action": row.get("proposed_action"),
        "created_at": _norm_dt(row.get("created_at")),
    }


MIGRATION_ORDER = (
    ("users", transform_user_row),
    ("events", transform_event_row),
    ("agent_runs", transform_agent_run_row),
    ("agent_logs", transform_agent_log_row),
    ("event_plans", transform_event_plan_row),
    ("event_vendors", transform_vendor_row),
    ("event_assistant_messages", transform_assistant_message_row),
)


def migrate_rows_to_mongo(
    source_rows_by_table: dict[str, list[dict[str, Any]]],
    mongo_db,
) -> dict[str, Any]:
    """Idempotently transform and load rows into MongoDB in dependency-safe order."""
    report: dict[str, TableMigrationStats] = {}

    for table_name, transformer in MIGRATION_ORDER:
        rows = source_rows_by_table.get(table_name, [])
        stats = TableMigrationStats(source_count=len(rows))
        coll = mongo_db[table_name]
        for row in rows:
            try:
                doc = transformer(row)
                res = coll.update_one(
                    {"id": doc["id"]},
                    {"$setOnInsert": doc},
                    upsert=True,
                )
                if res.upserted_id is not None:
                    stats.inserted_count += 1
                else:
                    stats.skipped_duplicate_count += 1
            except Exception as exc:
                stats.failed_count += 1
                stats.errors.append(f"{table_name} id={row.get('id')}: {exc}")
        stats.destination_count = coll.count_documents({})
        report[table_name] = stats

    # Verify referential integrity in destination MongoDB
    user_ids = {d["id"] for d in mongo_db["users"].find({}, {"id": 1})}
    event_ids = {d["id"] for d in mongo_db["events"].find({}, {"id": 1})}
    run_ids = {d["id"] for d in mongo_db["agent_runs"].find({}, {"id": 1})}

    orphan_events = mongo_db["events"].count_documents({"owner_user_id": {"$nin": list(user_ids)}}) if user_ids else mongo_db["events"].count_documents({})
    orphan_plans = mongo_db["event_plans"].count_documents({"event_id": {"$nin": list(event_ids)}}) if event_ids else mongo_db["event_plans"].count_documents({})
    orphan_logs = mongo_db["agent_logs"].count_documents({"agent_run_id": {"$nin": list(run_ids)}}) if run_ids else mongo_db["agent_logs"].count_documents({})
    orphan_vendors = mongo_db["event_vendors"].count_documents({"event_id": {"$nin": list(event_ids)}}) if event_ids else mongo_db["event_vendors"].count_documents({})
    orphan_messages = mongo_db["event_assistant_messages"].count_documents({"event_id": {"$nin": list(event_ids)}}) if event_ids else mongo_db["event_assistant_messages"].count_documents({})

    return {
        "tables": {
            k: {
                "source_count": v.source_count,
                "inserted_count": v.inserted_count,
                "skipped_duplicate_count": v.skipped_duplicate_count,
                "failed_count": v.failed_count,
                "destination_count": v.destination_count,
                "errors": v.errors,
            }
            for k, v in report.items()
        },
        "integrity": {
            "orphan_events": orphan_events,
            "orphan_plans": orphan_plans,
            "orphan_logs": orphan_logs,
            "orphan_vendors": orphan_vendors,
            "orphan_assistant_messages": orphan_messages,
        },
    }


def run_postgres_to_mongo_migration(
    legacy_pg_url: str,
    mongodb_uri: str,
    mongodb_database: str = "agent_trio",
) -> dict[str, Any]:
    """Read-only export from PostgreSQL and idempotent import into MongoDB."""
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as exc:
        raise RuntimeError(
            "psycopg is required only for running the legacy PostgreSQL migration script."
        ) from exc

    pg_conn_str = legacy_pg_url.replace("postgresql+psycopg://", "postgresql://")
    source_rows: dict[str, list[dict[str, Any]]] = {}
    with psycopg.connect(pg_conn_str, row_factory=dict_row, autocommit=False) as pg_conn:
        with pg_conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            for table_name, _ in MIGRATION_ORDER:
                cur.execute(
                    "SELECT to_regclass(%s) IS NOT NULL AS exists",
                    (f"public.{table_name}",),
                )
                exists_row = cur.fetchone()
                if not exists_row or not exists_row["exists"]:
                    source_rows[table_name] = []
                    continue
                cur.execute(f"SELECT * FROM {table_name}")
                source_rows[table_name] = list(cur.fetchall())

    mongo_client = MongoClient(mongodb_uri, tz_aware=True, tzinfo=timezone.utc)
    try:
        mongo_db = mongo_client[mongodb_database]
        return migrate_rows_to_mongo(source_rows, mongo_db)
    finally:
        mongo_client.close()


if __name__ == "__main__":
    pg_url = os.getenv("LEGACY_DATABASE_URL", "").strip()
    mongo_uri = os.getenv("MONGODB_URI", "").strip()
    mongo_db_name = os.getenv("MONGODB_DATABASE", "agent_trio").strip() or "agent_trio"
    if not pg_url or not mongo_uri:
        print("Error: Set LEGACY_DATABASE_URL and MONGODB_URI before running migration.", file=sys.stderr)
        sys.exit(1)
    result = run_postgres_to_mongo_migration(pg_url, mongo_uri, mongo_db_name)
    import json
    print(json.dumps(result, indent=2, default=str))
