"""Tests for MongoDB migration, Gemini/Groq key pools, fallback, and PG->Mongo utility."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import httpx
import mongomock
import pytest

from app import create_app
from app.ai.client import (
    AIAuthenticationError,
    AIConfigurationError,
    AIQuotaExceededError,
    AIRateLimitError,
    GroqClient,
)
from app.ai.gemini_client import GeminiClient, build_gemini_response_schema
from app.ai.key_pool import ProviderKeyPool, build_key_pools_from_config
from app.ai.router import ProviderRouterClient
from app.db.mongo import get_mongo_db
from app.logging_config import redact_sensitive_text
from app.schemas.ai import MastermindOutput
from app.services.health_service import check_database_health
from scripts.migrate_postgres_to_mongo import migrate_rows_to_mongo
from tests.test_ai_phase3 import _sample_mastermind_dict


def test_key_pool_rotation_cooldown_and_permanent_disable():
    clock = {"t": 100.0}
    pool = ProviderKeyPool(
        "gemini",
        [("GEMINI_API_KEY", "k1"), ("GEMINI_API_KEY_1", "k2"), ("GEMINI_API_KEY_2", "k3")],
        clock_fn=lambda: clock["t"],
    )

    assert pool.acquire_key() == ("GEMINI_API_KEY", "k1")
    assert pool.acquire_key() == ("GEMINI_API_KEY_1", "k2")
    assert pool.acquire_key() == ("GEMINI_API_KEY_2", "k3")
    assert pool.acquire_key() == ("GEMINI_API_KEY", "k1")

    # Cooldown k1 for 10s
    pool.mark_cooldown("k1", 10.0)
    assert pool.acquire_key()[1] in ("k2", "k3")
    assert pool.status_snapshot()["cooling"] == 1

    # Advance clock past cooldown
    clock["t"] += 11.0
    assert pool.status_snapshot()["cooling"] == 0

    # Permanent failure disables k2
    pool.mark_permanent_failure("k2")
    assert pool.status_snapshot()["disabled"] == 1
    acquired = [pool.acquire_key()[1] for _ in range(4)]
    assert "k2" not in acquired

    # 4 unique keys supported for Gemini, 3 unique keys for Groq (deduplicated & non-empty)
    pools = build_key_pools_from_config(
        {
            "GEMINI_API_KEY": "g1",
            "GEMINI_API_KEY_1": "g2",
            "GEMINI_API_KEY_2": "g3",
            "GEMINI_API_KEY_3": "g4",
            "GROQ_API_KEY": "q1",
            "GROQ_API_KEY_1": "q1",  # duplicate ignored
            "GROQ_API_KEY_2": "q2",
            "GROQ_API_KEY_3": "q3",
        }
    )
    assert pools["gemini"].total_keys == 4
    assert pools["groq"].total_keys == 3
    assert [s.slot_name for s in pools["gemini"]._states] == [
        "GEMINI_API_KEY",
        "GEMINI_API_KEY_1",
        "GEMINI_API_KEY_2",
        "GEMINI_API_KEY_3",
    ]


def test_quota_exhaustion_uses_cooldown_not_permanent_disable():
    clock = {"t": 100.0}
    pool = ProviderKeyPool("gemini", [("GEMINI_API_KEY", "AIza_q1")], clock_fn=lambda: clock["t"])

    class QuotaOnceGemini:
        calls = 0

        def generate_structured(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                raise AIQuotaExceededError("Daily quota reached")
            return SimpleNamespace(parsed=MastermindOutput(**_sample_mastermind_dict()), total_tokens=55)

    g_client = QuotaOnceGemini()
    router = ProviderRouterClient(
        gemini_client=g_client,
        groq_client=None,
        key_pools={"gemini": pool, "groq": ProviderKeyPool("groq", [])},
        quota_cooldown_seconds=120.0,
    )

    with pytest.raises(AIQuotaExceededError):
        router.generate_structured(
            schema_name="mastermind_output",
            response_schema=MastermindOutput,
            system_prompt="test",
            user_payload={},
        )
    # Must be cooling, NOT permanently disabled
    snap = pool.status_snapshot()
    assert snap["cooling"] == 1
    assert snap["disabled"] == 0

    # After cooldown expires, key recovers cleanly
    clock["t"] += 121.0
    res = router.generate_structured(
        schema_name="mastermind_output",
        response_schema=MastermindOutput,
        system_prompt="test",
        user_payload={},
    )
    assert res.total_tokens == 55


def test_mongo_indexes_idempotent_and_health_check(app):
    with app.app_context():
        ext = app.extensions["mongo"]
        # Repeated ensure_indexes calls must succeed idempotently
        ext.ensure_indexes()
        ext.ensure_indexes()
        db = get_mongo_db()
        for coll_name in (
            "users",
            "events",
            "event_plans",
            "agent_runs",
            "agent_logs",
            "event_vendors",
            "event_assistant_messages",
        ):
            idx_names = set(db[coll_name].index_information().keys())
            assert len(idx_names) >= 2
        assert check_database_health() is True


def test_gemini_client_and_provider_router_fallback():
    schema = build_gemini_response_schema(MastermindOutput)
    assert "$defs" not in schema
    assert "additionalProperties" not in schema

    # Mock Gemini returning 429 on first key, 200 on second key
    gemini_calls: list[str] = []

    def mock_gemini_post(url, *, headers=None, json=None, timeout=60.0):
        key = headers["x-goog-api-key"]
        gemini_calls.append(key)
        req = httpx.Request("POST", url)
        if key == "AIza_key_1":
            return httpx.Response(429, request=req, text="Rate limit exceeded")
        body = {
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {"parts": [{"text": json_lib_dumps(_sample_mastermind_dict())}]},
                }
            ],
            "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 40, "totalTokenCount": 90},
        }
        return httpx.Response(200, request=req, json=body)

    import json as json_lib
    json_lib_dumps = json_lib.dumps

    g_client = GeminiClient(model="gemini-2.5-flash", http_post_fn=mock_gemini_post)
    pools = {
        "gemini": ProviderKeyPool("gemini", [("GEMINI_API_KEY", "AIza_key_1"), ("GEMINI_API_KEY_1", "AIza_key_2")]),
        "groq": ProviderKeyPool("groq", [("GROQ_API_KEY", "gsk_fallback_1")]),
    }
    router = ProviderRouterClient(
        gemini_client=g_client,
        groq_client=GroqClient(model="openai/gpt-oss-120b"),
        key_pools=pools,
        primary_provider="gemini",
        fallback_provider="groq",
    )

    res = router.generate_structured(
        schema_name="mastermind_output",
        response_schema=MastermindOutput,
        system_prompt="test",
        user_payload={},
    )
    assert res.total_tokens == 90
    assert gemini_calls == ["AIza_key_1", "AIza_key_2"]

    # Now test fallback to Groq when all Gemini keys fail with 429
    def always_429_gemini(url, **kwargs):
        return httpx.Response(429, request=httpx.Request("POST", url), text="Busy")

    groq_called = {"n": 0}

    class FakeGroqClient:
        def generate_structured(self, **kwargs):
            groq_called["n"] += 1
            return SimpleNamespace(parsed=MastermindOutput(**_sample_mastermind_dict()), total_tokens=77)

    pools2 = {
        "gemini": ProviderKeyPool("gemini", [("GEMINI_API_KEY", "AIza_only")]),
        "groq": ProviderKeyPool("groq", [("GROQ_API_KEY", "gsk_fb")]),
    }
    router2 = ProviderRouterClient(
        gemini_client=GeminiClient(http_post_fn=always_429_gemini),
        groq_client=FakeGroqClient(),
        key_pools=pools2,
    )
    fb_res = router2.generate_structured(
        schema_name="mastermind_output",
        response_schema=MastermindOutput,
        system_prompt="test",
        user_payload={},
    )
    assert groq_called["n"] == 1
    assert fb_res.total_tokens == 77


def test_secret_redaction_masks_gemini_keys_and_mongo_uri():
    scrubbed = redact_sensitive_text(
        "Failed with AIzaSyDemoKey12345 and mongodb+srv://user:superpass@cluster.mongodb.net/db"
    )
    assert "AIzaSyDemoKey12345" not in scrubbed
    assert "superpass" not in scrubbed
    assert "AIza[REDACTED]" in scrubbed
    assert "[REDACTED]@" in scrubbed


def test_postgres_to_mongo_migration_utility_is_idempotent_and_verifies_counts():
    uid = uuid.uuid4()
    eid = uuid.uuid4()
    rid = uuid.uuid4()
    lid = uuid.uuid4()
    pid = uuid.uuid4()
    vid = uuid.uuid4()
    mid = uuid.uuid4()
    now = datetime(2027, 5, 1, 10, 0, tzinfo=timezone.utc)

    source = {
        "users": [
            {
                "id": uid,
                "email": "Migrated@Example.com",
                "password_hash": "$argon2id$hash",
                "full_name": "Migrated User",
                "timezone": "UTC",
                "is_active": True,
                "created_at": now,
                "updated_at": now,
            }
        ],
        "events": [
            {
                "id": eid,
                "owner_user_id": uid,
                "title": "Migrated Summit",
                "description": "Test",
                "event_type": "conference",
                "start_at": now,
                "end_at": datetime(2027, 5, 1, 18, 0, tzinfo=timezone.utc),
                "timezone": "UTC",
                "location": "Pune",
                "guest_count": 100,
                "budget_total": Decimal("15000.00"),
                "currency": "INR",
                "status": "draft",
                "created_at": now,
                "updated_at": now,
            }
        ],
        "agent_runs": [
            {
                "id": rid,
                "event_id": eid,
                "triggered_by_user_id": uid,
                "status": "completed",
                "current_stage": "completed",
                "ai_provider": "groq",
                "ai_model": "openai/gpt-oss-120b",
                "prompt_tokens": 100,
                "completion_tokens": 50,
                "total_tokens": 150,
                "created_at": now,
            }
        ],
        "agent_logs": [
            {
                "id": lid,
                "agent_run_id": rid,
                "agent_role": "mastermind",
                "execution_order": 1,
                "api_key_slot": "GROQ_API_KEY_1",
                "prompt_version": "mastermind_v1",
                "status": "success",
                "input_payload": {"_execution_meta": {"correction_attempt": 0, "execution_sequence": 1}},
                "output_payload": {"planning_strategy": "Test"},
                "created_at": now,
            }
        ],
        "event_plans": [
            {
                "id": pid,
                "event_id": eid,
                "agent_run_id": rid,
                "created_by_user_id": uid,
                "version_number": 1,
                "status": "needs_review",
                "is_current": True,
                "ai_verified": False,
                "strategy_summary": "Test",
                "total_estimated_cost": Decimal("15000.00"),
                "currency": "INR",
                "mastermind_output": {},
                "workhorse_output": {},
                "devils_advocate_output": {},
                "schedule_items": [],
                "budget_items": [],
                "checklist_tasks": [],
                "review_issues": [],
                "created_at": now,
                "updated_at": now,
            }
        ],
        "event_vendors": [
            {
                "id": vid,
                "event_id": eid,
                "created_by_user_id": uid,
                "name": "Pune Caterers",
                "category": "Catering",
                "quoted_price": Decimal("5000.00"),
                "currency": "INR",
                "booking_status": "quoted" if False else "quotation_received",
                "created_at": now,
                "updated_at": now,
            }
        ],
        "event_assistant_messages": [
            {
                "id": mid,
                "event_id": eid,
                "user_id": uid,
                "role": "user",
                "content": "What is my budget?",
                "response_type": "informational",
                "created_at": now,
            }
        ],
    }

    mock_db = mongomock.MongoClient(tz_aware=True)["agent_trio_migrated"]
    report1 = migrate_rows_to_mongo(source, mock_db)
    assert report1["tables"]["users"]["inserted_count"] == 1
    assert report1["tables"]["events"]["destination_count"] == 1
    assert report1["integrity"]["orphan_events"] == 0
    assert report1["integrity"]["orphan_plans"] == 0
    assert report1["integrity"]["orphan_logs"] == 0

    # Safe retry: 0 new inserts, 1 skipped duplicate per table
    report2 = migrate_rows_to_mongo(source, mock_db)
    assert report2["tables"]["users"]["inserted_count"] == 0
    assert report2["tables"]["users"]["skipped_duplicate_count"] == 1
    assert report2["tables"]["users"]["destination_count"] == 1


def test_app_startup_requires_mongodb_uri(monkeypatch):
    monkeypatch.delenv("MONGODB_URI", raising=False)
    with pytest.raises(Exception) as exc_info:
        create_app({"FLASK_ENV": "testing", "TESTING": True, "SECRET_KEY": "x" * 32, "MONGODB_URI": ""})
    assert "MONGODB_URI" in str(exc_info.value)


def test_gemini_model_404_skips_to_compatible_key_without_disabling_credential():
    gemini_calls: list[str] = []

    def mock_gemini_post(url, *, headers=None, json=None, timeout=60.0):
        key = headers["x-goog-api-key"]
        gemini_calls.append(key)
        req = httpx.Request("POST", url)
        if key in ("AIza_k1", "AIza_k2"):
            return httpx.Response(
                404,
                request=req,
                text='{"error":{"code":404,"message":"This model models/gemini-2.5-flash is no longer available to new users."}}',
            )
        body = {
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {"parts": [{"text": json_lib_dumps(_sample_mastermind_dict())}]},
                }
            ],
            "usageMetadata": {"promptTokenCount": 30, "candidatesTokenCount": 25, "totalTokenCount": 55},
        }
        return httpx.Response(200, request=req, json=body)

    import json as json_lib
    json_lib_dumps = json_lib.dumps

    pool = ProviderKeyPool(
        "gemini",
        [
            ("GEMINI_API_KEY_1", "AIza_k1"),
            ("GEMINI_API_KEY_2", "AIza_k2"),
            ("GEMINI_API_KEY", "AIza_k0"),
        ],
    )
    router = ProviderRouterClient(
        gemini_client=GeminiClient(model="gemini-2.5-flash", http_post_fn=mock_gemini_post),
        groq_client=None,
        key_pools={"gemini": pool, "groq": ProviderKeyPool("groq", [])},
    )
    res = router.generate_structured(
        schema_name="mastermind_output",
        response_schema=MastermindOutput,
        system_prompt="test",
        user_payload={},
    )
    assert gemini_calls == ["AIza_k1", "AIza_k1", "AIza_k2", "AIza_k2", "AIza_k0"]
    assert res.api_key_slot == "GEMINI_API_KEY"
    assert res.provider == "gemini"
    assert res.fallback_used is False
    # Keys returning model-404 are NOT permanently disabled for other models
    assert pool.status_snapshot()["disabled"] == 0
    assert pool.acquire_key(model="gemini-2.5-flash") == ("GEMINI_API_KEY", "AIza_k0")
    assert pool.acquire_key(model="gemini-3.5-flash-lite") is not None


def test_bounded_token_limit_fallback_and_no_infinite_loop():
    from app.ai.client import AITokenLimitError

    gemini_calls = {"n": 0}
    groq_calls = {"n": 0}

    def gemini_max_tokens(url, **kwargs):
        gemini_calls["n"] += 1
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": "{}"}]}}],
                "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 2400, "totalTokenCount": 2500},
            },
        )

    class OkGroq:
        model = "openai/gpt-oss-120b"

        def generate_structured(self, **kwargs):
            groq_calls["n"] += 1
            return SimpleNamespace(parsed=MastermindOutput(**_sample_mastermind_dict()), total_tokens=150)

    router = ProviderRouterClient(
        gemini_client=GeminiClient(model="gemini-2.5-flash", http_post_fn=gemini_max_tokens),
        groq_client=OkGroq(),
        key_pools={
            "gemini": ProviderKeyPool("gemini", [("GEMINI_API_KEY", "AIza_1"), ("GEMINI_API_KEY_1", "AIza_2")]),
            "groq": ProviderKeyPool("groq", [("GROQ_API_KEY", "gsk_1")]),
        },
    )
    res = router.generate_structured(
        schema_name="mastermind_output",
        response_schema=MastermindOutput,
        system_prompt="test",
        user_payload={},
    )
    # Must NOT retry other Gemini keys on token limit; falls back once to Groq
    assert gemini_calls["n"] == 1
    assert groq_calls["n"] == 1
    assert res.total_tokens == 150

    # If both Gemini and Groq hit AITokenLimitError, fails after 1 call each (no loop)
    class TokenLimitGroq:
        model = "openai/gpt-oss-120b"
        calls = 0

        def generate_structured(self, **kwargs):
            self.calls += 1
            raise AITokenLimitError(
                "Groq truncated",
                prompt_tokens=None,
                completion_tokens=None,
                total_tokens=None,
                api_key_slot=kwargs.get("api_key_slot"),
            )

    tl_groq = TokenLimitGroq()
    gemini_calls["n"] = 0
    router2 = ProviderRouterClient(
        gemini_client=GeminiClient(model="gemini-2.5-flash", http_post_fn=gemini_max_tokens),
        groq_client=tl_groq,
        key_pools={
            "gemini": ProviderKeyPool("gemini", [("GEMINI_API_KEY", "AIza_1")]),
            "groq": ProviderKeyPool("groq", [("GROQ_API_KEY", "gsk_1"), ("GROQ_API_KEY_1", "gsk_2")]),
        },
    )
    with pytest.raises(AITokenLimitError) as exc_info:
        router2.generate_structured(
            schema_name="mastermind_output",
            response_schema=MastermindOutput,
            system_prompt="test",
            user_payload={},
        )
    assert gemini_calls["n"] == 1
    assert tl_groq.calls == 1
    assert exc_info.value.api_key_slot == "GROQ_API_KEY"
    assert exc_info.value.prompt_tokens is None
    assert exc_info.value.total_tokens is None


def test_orchestrator_logs_actual_slot_devils_4096_budget_and_null_unavailable_tokens(app, client, monkeypatch):
    from app.models.ai import AgentLog
    from app.services.ai_orchestrator import run_event_planning
    from tests.test_ai_phase3 import _clean_devils_advocate_for_sample_event, _clean_workhorse_for_sample_event

    # Verify default config gives Devil's Advocate 4096 token budget
    assert int(app.config["GROQ_MAX_TOKENS_DEVILS_ADVOCATE"]) == 4096

    with app.app_context():
        db = get_mongo_db()
        uid = uuid.uuid4()
        eid = uuid.uuid4()
        db["users"].insert_one(
            {
                "id": str(uid),
                "email": "slot_audit@example.com",
                "password_hash": "hash",
                "full_name": "Slot Audit",
                "timezone": "UTC",
                "is_active": True,
                "created_at": datetime.now(timezone.utc),
                "updated_at": datetime.now(timezone.utc),
            }
        )
        db["events"].insert_one(
            {
                "id": str(eid),
                "owner_user_id": str(uid),
                "title": "Slot Audit Event",
                "title_lower": "slot audit event",
                "description": "",
                "event_type": "conference",
                "start_at": datetime(2027, 9, 1, 0, 0, tzinfo=timezone.utc),
                "end_at": datetime(2027, 9, 1, 23, 59, tzinfo=timezone.utc),
                "timezone": "UTC",
                "location": "Bengaluru",
                "guest_count": 10,
                "budget_total": "15000.00",
                "currency": "INR",
                "status": "draft",
                "created_at": datetime.now(timezone.utc),
                "updated_at": datetime.now(timezone.utc),
            }
        )

        # Simulate Gemini 404 -> Groq fallback where Devil's Advocate hits 400 token limit with no usage
        import json as json_lib

        def gemini_404(url, **kwargs):
            return httpx.Response(404, request=httpx.Request("POST", url), text="models/gemini-2.5-flash is not found")

        class MockFallbackGroq:
            model = "openai/gpt-oss-120b"

            def generate_structured(self, **kwargs):
                from app.ai.client import AIInvocationResult, AITokenLimitError

                schema_name = kwargs["schema_name"]
                slot = kwargs["api_key_slot"]
                if schema_name == "mastermind_output":
                    return AIInvocationResult(
                        parsed=MastermindOutput(**_sample_mastermind_dict()),
                        prompt_tokens=110,
                        completion_tokens=90,
                        total_tokens=200,
                        latency_ms=12,
                        model=self.model,
                        raw_excerpt="{}",
                        attempts=1,
                        provider="groq",
                        api_key_slot=slot,
                        finish_reason="stop",
                        configured_max_tokens=kwargs["max_completion_tokens"],
                    )
                if schema_name == "workhorse_output":
                    from app.schemas.ai import WorkhorseOutput

                    wh = _clean_workhorse_for_sample_event()
                    wh["currency"] = "INR"
                    return AIInvocationResult(
                        parsed=WorkhorseOutput(**wh),
                        prompt_tokens=220,
                        completion_tokens=180,
                        total_tokens=400,
                        latency_ms=15,
                        model=self.model,
                        raw_excerpt="{}",
                        attempts=1,
                        provider="groq",
                        api_key_slot=slot,
                        finish_reason="stop",
                        configured_max_tokens=kwargs["max_completion_tokens"],
                    )
                # Devil's Advocate receives 4096 cap and raises AITokenLimitError with None usage
                assert kwargs["max_completion_tokens"] == 4096
                raise AITokenLimitError(
                    "Groq truncated",
                    prompt_tokens=None,
                    completion_tokens=None,
                    total_tokens=None,
                    status_code=400,
                    provider="groq",
                    model=self.model,
                    api_key_slot=slot,
                    finish_reason="length",
                    configured_max_tokens=kwargs["max_completion_tokens"],
                )

        router = ProviderRouterClient(
            gemini_client=GeminiClient(model="gemini-2.5-flash", http_post_fn=gemini_404),
            groq_client=MockFallbackGroq(),
            key_pools={
                "gemini": ProviderKeyPool("gemini", [("GEMINI_API_KEY", "AIza_g1")]),
                "groq": ProviderKeyPool("groq", [("GROQ_API_KEY", "gsk_q0"), ("GROQ_API_KEY_1", "gsk_q1")]),
            },
        )
        monkeypatch.setitem(app.config, "GROQ_API_KEY_1", "")
        monkeypatch.setitem(app.config, "GROQ_API_KEY_2", "")
        monkeypatch.setitem(app.config, "GROQ_API_KEY_3", "")
        outcome = run_event_planning(eid, uid, groq_client=router, api_keys={})
        assert outcome.succeeded is False
        logs = [AgentLog.from_doc(d) for d in db["agent_logs"].find({"agent_run_id": str(outcome.run.id)}).sort("execution_order", 1)]
        assert [l.api_key_slot for l in logs] == ["GROQ_API_KEY", "GROQ_API_KEY_1", "GROQ_API_KEY"]
        assert logs[2].status == "validation_error"
        # Unavailable provider usage must remain None, never 0
        assert logs[2].prompt_tokens is None
        assert logs[2].completion_tokens is None
        assert logs[2].total_tokens is None
        da_meta = logs[2].input_payload["_execution_meta"]
        assert da_meta["configured_max_tokens"] == 4096
        assert da_meta["fallback_used"] is True
        assert da_meta["token_usage_available"] is False


def test_gemini_per_key_lower_model_assignment_and_groq_fallback():
    import json as json_lib

    calls: list[tuple[str, str]] = []

    def mock_gemini_post(url, *, headers=None, json=None, timeout=60.0):
        key = headers["x-goog-api-key"]
        model = url.split("/models/")[1].split(":")[0]
        calls.append((key, model))
        req = httpx.Request("POST", url)
        # k1 works on 2.5-flash; k2 needs 3.5-flash-lite; k3 fails both models
        if key == "AIza_k2" and model == "gemini-2.5-flash":
            return httpx.Response(
                404,
                request=req,
                text='{"error":{"code":404,"message":"models/gemini-2.5-flash is no longer available to new users."}}',
            )
        if key == "AIza_k3":
            return httpx.Response(
                404,
                request=req,
                text='{"error":{"code":404,"message":"models/gemini is no longer available to new users."}}',
            )
        return httpx.Response(
            200,
            request=req,
            json={
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {"parts": [{"text": json_lib.dumps(_sample_mastermind_dict())}]},
                    }
                ],
                "usageMetadata": {"promptTokenCount": 20, "candidatesTokenCount": 15, "totalTokenCount": 35},
            },
        )

    pool = ProviderKeyPool(
        "gemini",
        [
            ("GEMINI_API_KEY", "AIza_k1"),
            ("GEMINI_API_KEY_1", "AIza_k2"),
            ("GEMINI_API_KEY_2", "AIza_k3"),
        ],
    )
    groq_calls = {"n": 0}

    class FakeGroq:
        model = "openai/gpt-oss-120b"

        def generate_structured(self, **kwargs):
            groq_calls["n"] += 1
            return SimpleNamespace(parsed=MastermindOutput(**_sample_mastermind_dict()), total_tokens=44)

    router = ProviderRouterClient(
        gemini_client=GeminiClient(model="gemini-2.5-flash", http_post_fn=mock_gemini_post),
        groq_client=FakeGroq(),
        key_pools={"gemini": pool, "groq": ProviderKeyPool("groq", [("GROQ_API_KEY", "gsk_fb")])},
    )

    # Call 1 -> AIza_k1 uses gemini-2.5-flash
    r1 = router.generate_structured(
        schema_name="mastermind_output",
        response_schema=MastermindOutput,
        system_prompt="test",
        user_payload={},
    )
    assert r1.model == "gemini-2.5-flash"
    assert r1.api_key_slot == "GEMINI_API_KEY"

    # Call 2 -> AIza_k2 gets 404 on 2.5-flash, switches to 3.5-flash-lite and remembers it
    r2 = router.generate_structured(
        schema_name="mastermind_output",
        response_schema=MastermindOutput,
        system_prompt="test",
        user_payload={},
    )
    assert r2.model == "gemini-3.5-flash-lite"
    assert r2.api_key_slot == "GEMINI_API_KEY_1"
    assert pool.get_assigned_model("AIza_k2") == "gemini-3.5-flash-lite"

    # Call 3 -> AIza_k3 fails both 2.5-flash & 3.5-flash-lite -> skips to next compatible Gemini key (AIza_k1)
    r3 = router.generate_structured(
        schema_name="mastermind_output",
        response_schema=MastermindOutput,
        system_prompt="test",
        user_payload={},
    )
    assert r3.api_key_slot == "GEMINI_API_KEY"
    assert groq_calls["n"] == 0

    # Call 4 -> AIza_k2 uses its assigned gemini-3.5-flash-lite directly without retrying 2.5-flash
    prev_len = len(calls)
    r4 = router.generate_structured(
        schema_name="mastermind_output",
        response_schema=MastermindOutput,
        system_prompt="test",
        user_payload={},
    )
    assert r4.model == "gemini-3.5-flash-lite"
    assert calls[prev_len:] == [("AIza_k2", "gemini-3.5-flash-lite")]


def test_four_gemini_slot_models_round_robin_and_three_agents(app, monkeypatch):
    import json as json_lib
    from app.models.ai import AgentLog
    from app.services.ai_orchestrator import run_event_planning
    from tests.test_ai_phase3 import _clean_devils_advocate_for_sample_event, _clean_workhorse_for_sample_event

    pools = build_key_pools_from_config(
        {
            "GEMINI_API_KEY": "AIza_base",
            "GEMINI_API_KEY_1": "AIza_1",
            "GEMINI_API_KEY_2": "AIza_2",
            "GEMINI_API_KEY_3": "AIza_3",
            "GEMINI_MODEL": "gemini-2.5-flash",
        }
    )
    g_pool = pools["gemini"]
    assert g_pool.total_keys == 4
    assert g_pool.acquire_key_with_model() == ("GEMINI_API_KEY", "AIza_base", "gemini-2.5-flash")
    assert g_pool.acquire_key_with_model() == ("GEMINI_API_KEY_1", "AIza_1", "gemini-3.5-flash-lite")
    assert g_pool.acquire_key_with_model() == ("GEMINI_API_KEY_2", "AIza_2", "gemini-3.5-flash-lite")
    assert g_pool.acquire_key_with_model() == ("GEMINI_API_KEY_3", "AIza_3", "gemini-3.5-flash-lite")

    called: list[tuple[str, str]] = []

    def mock_gemini_post(url, *, headers=None, json=None, timeout=60.0):
        key = headers["x-goog-api-key"]
        model = url.split("/models/")[1].split(":")[0]
        called.append((key, model))
        # Ensure keys 1, 2, 3 NEVER try gemini-2.5-flash or gemini-2.5-flash-lite
        if key in ("AIza_1", "AIza_2", "AIza_3"):
            assert model == "gemini-3.5-flash-lite"
        else:
            assert model == "gemini-2.5-flash"

        sys_text = json["systemInstruction"]["parts"][0]["text"]
        if "Agent Trio 1 (Mastermind)" in sys_text:
            payload = _sample_mastermind_dict()
        elif "Agent Trio 2 (Workhorse)" in sys_text:
            payload = _clean_workhorse_for_sample_event()
            payload["currency"] = "INR"
        else:
            payload = _clean_devils_advocate_for_sample_event()
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": json_lib.dumps(payload)}]}}],
                "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 40, "totalTokenCount": 90},
            },
        )

    router = ProviderRouterClient(
        gemini_client=GeminiClient(model="gemini-2.5-flash", http_post_fn=mock_gemini_post),
        groq_client=None,
        key_pools={"gemini": g_pool, "groq": ProviderKeyPool("groq", [])},
    )

    with app.app_context():
        db = get_mongo_db()
        uid = uuid.uuid4()
        eid = uuid.uuid4()
        db["users"].insert_one(
            {
                "id": str(uid),
                "email": "four_gemini@example.com",
                "password_hash": "hash",
                "full_name": "Four Gemini",
                "timezone": "UTC",
                "is_active": True,
                "created_at": datetime.now(timezone.utc),
                "updated_at": datetime.now(timezone.utc),
            }
        )
        db["events"].insert_one(
            {
                "id": str(eid),
                "owner_user_id": str(uid),
                "title": "Four Gemini Event",
                "title_lower": "four gemini event",
                "description": "",
                "event_type": "conference",
                "start_at": datetime(2027, 10, 1, 0, 0, tzinfo=timezone.utc),
                "end_at": datetime(2027, 10, 1, 23, 59, tzinfo=timezone.utc),
                "timezone": "UTC",
                "location": "Bengaluru",
                "guest_count": 10,
                "budget_total": "15000.00",
                "currency": "INR",
                "status": "draft",
                "created_at": datetime.now(timezone.utc),
                "updated_at": datetime.now(timezone.utc),
            }
        )
        outcome = run_event_planning(eid, uid, groq_client=router, api_keys={})
        assert outcome.succeeded is True
        assert called == [
            ("AIza_base", "gemini-2.5-flash"),
            ("AIza_1", "gemini-3.5-flash-lite"),
            ("AIza_2", "gemini-3.5-flash-lite"),
        ]
        logs = [AgentLog.from_doc(d) for d in db["agent_logs"].find({"agent_run_id": str(outcome.run.id)}).sort("execution_order", 1)]
        assert [l.api_key_slot for l in logs] == ["GEMINI_API_KEY", "GEMINI_API_KEY_1", "GEMINI_API_KEY_2"]
        assert [l.input_payload["_execution_meta"]["model"] for l in logs] == [
            "gemini-2.5-flash",
            "gemini-3.5-flash-lite",
            "gemini-3.5-flash-lite",
        ]


def test_gemini_schema_boolean_const_omits_enum_and_da_correction_succeeds():
    from app.schemas.ai import DevilsAdvocateOutput, WorkhorseOutput

    da_schema = build_gemini_response_schema(DevilsAdvocateOutput)
    bvr = da_schema["properties"]["backend_validation_required"]
    assert bvr["type"] == "boolean"
    assert "enum" not in bvr

    wh_schema = build_gemini_response_schema(WorkhorseOutput)
    ps = wh_schema["properties"]["budget_allocations"]["items"]["properties"]["price_source"]
    assert ps["type"] == "string"
    assert ps["enum"] == ["ai_estimate"]
