"""Tests for Natural-Language Event Quick Prefill (Increment 1)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.ai.client import build_strict_json_schema
from app.db.mongo import get_mongo_db
from app.models.event import Event
from app.schemas.event_prefill import EventPrefillOutput, EventPrefillRequest
from app.services.event_prefill_service import _sanitize_extracted_fields
from tests.test_ai_phase3 import (
    _fake_groq_response,
    _install_mock_groq_sdk,
    _register_and_login,
)


def test_prefill_schemas_and_sanitization_never_invent_missing_fields():
    req = EventPrefillRequest(
        description="Wedding in Pune, 200 guests, 8 lakh budget, February 15, simple ceremony with premium catering.",
        user_timezone="Asia/Kolkata",
    )
    assert req.description.startswith("Wedding in Pune")

    with pytest.raises(ValidationError):
        EventPrefillRequest(description="hi")

    parsed = EventPrefillOutput(
        title="Pune Wedding Celebration",
        event_type="wedding",
        event_date=None,
        end_date=None,
        location="Pune",
        guest_count=200,
        budget_total=800000.0,
        description="Simple ceremony with premium catering.",
        additional_requirements=["Simple ceremony", "Premium catering"],
        ambiguity_notes=["Year for February 15 was not specified."],
    )
    sanitized = _sanitize_extracted_fields(parsed)
    assert sanitized["event_date"] is None
    assert sanitized["budget_total"] == "800000.00"
    assert "timezone" not in sanitized
    assert "currency" not in sanitized
    assert "start_time" not in sanitized
    assert "end_time" not in sanitized
    assert "duration_minutes" not in sanitized

    # Invalid date strings and inverted end_date are sanitized to None rather than crashing.
    bad = EventPrefillOutput(
        title="Test",
        event_type="conference",
        event_date="not-a-date",
        end_date="2027-01-01",
        description="Notes",
    )
    cleaned = _sanitize_extracted_fields(bad)
    assert cleaned["event_date"] is None

    inverted = EventPrefillOutput(
        title="Test",
        event_type="conference",
        event_date="2027-05-10",
        end_date="2027-05-08",
        description="Notes",
        ambiguity_notes=["Start time not specified.", "Confirm year."],
    )
    cleaned_inv = _sanitize_extracted_fields(inverted)
    assert cleaned_inv["end_date"] is None
    assert all("start time" not in n.lower() for n in cleaned_inv["ambiguity_notes"])
    assert any("end date cannot be earlier" in n.lower() for n in cleaned_inv["ambiguity_notes"])

    schema = build_strict_json_schema(EventPrefillOutput)
    assert "title" in schema["properties"]
    for removed in ("timezone", "currency", "start_time", "end_time", "duration_minutes"):
        assert removed not in schema["properties"]
    assert "ambiguity_notes" in schema["required"]


def test_prefill_api_enforces_auth_csrf_and_never_auto_saves(app, client, csrf_client, monkeypatch):
    anon_csrf = csrf_client()
    unauth = client.post(
        "/api/events/prefill",
        headers={"X-CSRFToken": anon_csrf},
        json={"description": "Wedding in Pune, 200 guests, 8 lakh budget"},
    )
    assert unauth.status_code == 401

    token = _register_and_login(client, csrf_client, email="prefill@example.com")

    # Missing CSRF rejected
    no_csrf = client.post(
        "/api/events/prefill",
        json={"description": "Wedding in Pune, 200 guests"},
    )
    assert no_csrf.status_code == 400
    assert no_csrf.get_json()["error"]["code"] == "CSRF_INVALID"

    # Missing API key returns 503 cleanly
    monkeypatch.setitem(app.config, "GROQ_API_KEY_1", "")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_2", "")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_3", "")
    no_key_resp = client.post(
        "/api/events/prefill",
        headers={"X-CSRFToken": token},
        json={"description": "Wedding in Pune, 200 guests, 8 lakh budget"},
    )
    assert no_key_resp.status_code == 503
    assert no_key_resp.get_json()["error"]["code"] == "AI_NOT_CONFIGURED"

    # Valid mocked extraction returns prefill without creating an Event row
    monkeypatch.setitem(app.config, "GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setitem(app.config, "GROQ_API_KEY_1", "gsk_prefill_1")
    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_prefill_1": lambda _: _fake_groq_response(
                {
                    "title": "Pune Wedding Celebration",
                    "event_type": "wedding",
                    "event_date": None,
                    "end_date": None,
                    "location": "Pune",
                    "guest_count": 200,
                    "budget_total": 800000.0,
                    "description": "Simple ceremony with premium catering.",
                    "additional_requirements": ["Simple ceremony", "Premium catering"],
                    "ambiguity_notes": ["Please confirm the year for February 15."],
                }
            )
        },
    )

    resp = client.post(
        "/api/v1/events/prefill",
        headers={"X-CSRFToken": token},
        json={"description": "Wedding in Pune, 200 guests, 8 lakh budget, February 15, simple ceremony with premium catering."},
    )
    assert resp.status_code == 200
    prefill = resp.get_json()["data"]["prefill"]
    assert prefill["fields"]["budget_total"] == "800000.00"
    assert "Total budget" in prefill["extracted_fields"]
    assert "Start date" in prefill["missing_fields"]
    assert "Timezone" not in prefill["extracted_fields"]
    assert "Start time" not in prefill["missing_fields"]
    assert "End time" not in prefill["missing_fields"]
    assert "Duration" not in prefill["missing_fields"]
    assert "End date" not in prefill["missing_fields"]
    assert prefill["ambiguity_notes"]

    # Must NEVER auto-save an Event
    with app.app_context():
        assert get_mongo_db()["events"].count_documents({}) == 0

    # Create Event page renders Quick Pre-fill panel
    page_html = client.get("/events/new").get_data(as_text=True)
    assert "Quick Pre-fill from Description" in page_html
    assert "event-prefill-btn" in page_html



def _gemini_prefill_http_ok(url: str, payload: dict) -> "httpx.Response":
    import json as json_lib
    import httpx

    body = {
        "candidates": [
            {
                "finishReason": "STOP",
                "content": {"parts": [{"text": json_lib.dumps(payload)}]},
            }
        ],
        "usageMetadata": {"promptTokenCount": 40, "candidatesTokenCount": 30, "totalTokenCount": 70},
    }
    return httpx.Response(200, request=httpx.Request("POST", url), json=body)


def test_gemini_prefill_schema_preserves_title_and_strips_unsupported_keywords():
    from app.ai.gemini_client import build_gemini_response_schema
    from app.schemas.ai import DevilsAdvocateOutput, WorkhorseOutput

    prefill_schema = build_gemini_response_schema(EventPrefillOutput)
    props = prefill_schema["properties"]
    assert "title" in props
    assert "exclusiveMinimum" not in props.get("budget_total", {})
    assert "exclusiveMaximum" not in props.get("budget_total", {})

    for cls in (WorkhorseOutput, DevilsAdvocateOutput):
        import json as json_lib

        dumped = json_lib.dumps(build_gemini_response_schema(cls))
        assert '"const"' not in dumped


def test_prefill_gemini_success_english_and_hinglish(app, client, csrf_client, monkeypatch):
    import httpx
    from app.ai.gemini_client import GeminiClient
    from app.ai.key_pool import ProviderKeyPool
    from app.ai.router import ProviderRouterClient
    import app.services.event_prefill_service as prefill_svc

    token = _register_and_login(client, csrf_client, email="gemini_prefill@example.com")

    def fake_gemini_post(url, *, headers=None, json=None, timeout=60.0):
        user_text = json["contents"][0]["parts"][0]["text"]
        if "Shaadi" in user_text or "lakh" in user_text:
            return _gemini_prefill_http_ok(
                url,
                {
                    "title": "Jaipur Shaadi Reception",
                    "event_type": "wedding",
                    "event_date": None,
                    "end_date": None,
                    "location": "Jaipur",
                    "guest_count": 300,
                    "budget_total": 1200000.0,
                    "description": "Sangeet aur dinner with live dhol.",
                    "additional_requirements": ["Live dhol", "Dinner"],
                    "ambiguity_notes": ["Please confirm the event date and year."],
                },
            )
        return _gemini_prefill_http_ok(
            url,
            {
                "title": "Tech Leadership Roundtable",
                "event_type": "conference",
                "event_date": "2027-11-20",
                "end_date": None,
                "location": "Bengaluru",
                "guest_count": 85,
                "budget_total": 350000.0,
                "description": "Panel discussions and working lunch.",
                "additional_requirements": ["Panel discussions", "Working lunch"],
                "ambiguity_notes": [],
            },
        )

    router = ProviderRouterClient(
        gemini_client=GeminiClient(model="gemini-2.5-flash", http_post_fn=fake_gemini_post),
        groq_client=None,
        key_pools={
            "gemini": ProviderKeyPool("gemini", [("GEMINI_API_KEY", "AIza_test_1")]),
            "groq": ProviderKeyPool("groq", []),
        },
    )
    monkeypatch.setattr(prefill_svc, "build_ai_router_from_config", lambda cfg: router)

    # English description
    en_resp = client.post(
        "/api/v1/events/prefill",
        headers={"X-CSRFToken": token},
        json={
            "description": (
                "Tech Leadership Roundtable in Bengaluru, November 20, 2027, 10:00 AM "
                "for 240 minutes, 85 guests, 350000 INR budget, panel discussions and working lunch."
            )
        },
    )
    assert en_resp.status_code == 200
    en_prefill = en_resp.get_json()["data"]["prefill"]
    assert en_prefill["fields"]["title"] == "Tech Leadership Roundtable"
    assert en_prefill["fields"]["budget_total"] == "350000.00"
    assert "Event name" in en_prefill["extracted_fields"]

    # Hinglish description with missing date
    hi_resp = client.post(
        "/api/v1/events/prefill",
        headers={"X-CSRFToken": token},
        json={
            "description": "Jaipur mein Shaadi reception, 300 guests, 12 lakh budget, 7 PM, sangeet aur dinner with live dhol."
        },
    )
    assert hi_resp.status_code == 200
    hi_prefill = hi_resp.get_json()["data"]["prefill"]
    assert hi_prefill["fields"]["title"] == "Jaipur Shaadi Reception"
    assert hi_prefill["fields"]["budget_total"] == "1200000.00"
    assert "Start date" in hi_prefill["missing_fields"]
    assert hi_prefill["ambiguity_notes"]


def test_prefill_gemini_failure_falls_back_to_groq(app, client, csrf_client, monkeypatch, caplog):
    import httpx
    from app.ai.client import GroqClient
    from app.ai.gemini_client import GeminiClient
    from app.ai.key_pool import ProviderKeyPool
    from app.ai.router import ProviderRouterClient
    import app.services.event_prefill_service as prefill_svc

    token = _register_and_login(client, csrf_client, email="fallback_prefill@example.com")

    gemini_calls = {"n": 0}

    def gemini_400(url, *, headers=None, json=None, timeout=60.0):
        gemini_calls["n"] += 1
        return httpx.Response(400, request=httpx.Request("POST", url), text="Invalid schema")

    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={
            "gsk_fb_1": lambda _: _fake_groq_response(
                {
                    "title": "Fallback Gala",
                    "event_type": "gala",
                    "event_date": "2027-12-01",
                    "end_date": None,
                    "location": "Mumbai",
                    "guest_count": 120,
                    "budget_total": 500000.0,
                    "description": "Annual charity gala.",
                    "additional_requirements": [],
                    "ambiguity_notes": [],
                }
            )
        },
    )
    router = ProviderRouterClient(
        gemini_client=GeminiClient(model="gemini-2.5-flash", http_post_fn=gemini_400),
        groq_client=GroqClient(model="openai/gpt-oss-120b"),
        key_pools={
            "gemini": ProviderKeyPool(
                "gemini",
                [("GEMINI_API_KEY", "AIza_1"), ("GEMINI_API_KEY_1", "AIza_2")],
            ),
            "groq": ProviderKeyPool("groq", [("GROQ_API_KEY", "gsk_fb_1")]),
        },
    )
    monkeypatch.setattr(prefill_svc, "build_ai_router_from_config", lambda cfg: router)
    monkeypatch.setitem(app.config, "GROQ_API_KEY_1", "gsk_fb_1")

    with caplog.at_level("INFO"):
        resp = client.post(
            "/api/v1/events/prefill",
            headers={"X-CSRFToken": token},
            json={"description": "Annual charity gala in Mumbai for 120 guests on Dec 1, 2027, 5 lakh INR."},
        )
    assert resp.status_code == 200
    assert resp.get_json()["data"]["prefill"]["fields"]["title"] == "Fallback Gala"
    # Non-retryable 400 must not burn the second Gemini key before falling back to Groq
    assert gemini_calls["n"] == 1


def test_prefill_provider_error_modes_and_safe_diagnostics(app, client, csrf_client, monkeypatch, caplog):
    import httpx
    from app.ai.client import GroqClient
    from app.ai.gemini_client import GeminiClient
    from app.ai.key_pool import ProviderKeyPool
    from app.ai.router import ProviderRouterClient
    import app.services.event_prefill_service as prefill_svc

    token = _register_and_login(client, csrf_client, email="err_prefill@example.com")

    def _run_with_router(router_obj):
        monkeypatch.setattr(prefill_svc, "build_ai_router_from_config", lambda cfg: router_obj)
        return client.post(
            "/api/v1/events/prefill",
            headers={"X-CSRFToken": token},
            json={"description": "Product launch in Delhi for 100 guests on 2027-09-10."},
        )

    # 1. Both Gemini and Groq fail (rate limit) -> 429 and safe log without secrets
    def gemini_429(url, **kwargs):
        return httpx.Response(429, request=httpx.Request("POST", url), text="Rate limit exceeded")

    _install_mock_groq_sdk(
        monkeypatch,
        handlers_by_key={"gsk_err_1": lambda _: (_ for _ in ()).throw(RuntimeError("rate_limit"))},
    )

    class Always429Groq:
        model = "openai/gpt-oss-120b"

        def generate_structured(self, **kwargs):
            from app.ai.client import AIRateLimitError

            raise AIRateLimitError("Groq 429", retry_after_seconds=10.0, status_code=429)

    monkeypatch.setitem(app.config, "GROQ_API_KEY_1", "gsk_err_1")
    r_both_fail = ProviderRouterClient(
        gemini_client=GeminiClient(http_post_fn=gemini_429),
        groq_client=Always429Groq(),
        key_pools={
            "gemini": ProviderKeyPool("gemini", [("GEMINI_API_KEY", "AIza_secret_key_val")]),
            "groq": ProviderKeyPool("groq", [("GROQ_API_KEY", "gsk_err_1")]),
        },
    )
    with caplog.at_level("WARNING"):
        resp_429 = _run_with_router(r_both_fail)
    assert resp_429.status_code == 429
    assert "AIza_secret_key_val" not in caplog.text
    assert "gsk_err_1" not in caplog.text

    # 2. Quota cooldown handling (marks cooling, not permanently disabled)
    def gemini_quota(url, **kwargs):
        return httpx.Response(429, request=httpx.Request("POST", url), text="insufficient_quota")

    quota_pool = ProviderKeyPool("gemini", [("GEMINI_API_KEY", "AIza_q_1")])
    r_quota = ProviderRouterClient(
        gemini_client=GeminiClient(http_post_fn=gemini_quota),
        groq_client=None,
        key_pools={"gemini": quota_pool, "groq": ProviderKeyPool("groq", [])},
        quota_cooldown_seconds=180.0,
    )
    resp_quota = _run_with_router(r_quota)
    assert resp_quota.status_code == 429
    assert quota_pool.status_snapshot()["cooling"] == 1
    assert quota_pool.status_snapshot()["disabled"] == 0

    # 3. Authentication failure -> 502 and key permanently disabled
    def gemini_401(url, **kwargs):
        return httpx.Response(401, request=httpx.Request("POST", url), text="API key not valid")

    auth_pool = ProviderKeyPool("gemini", [("GEMINI_API_KEY", "AIza_bad_1")])
    r_auth = ProviderRouterClient(
        gemini_client=GeminiClient(http_post_fn=gemini_401),
        groq_client=None,
        key_pools={"gemini": auth_pool, "groq": ProviderKeyPool("groq", [])},
    )
    resp_auth = _run_with_router(r_auth)
    assert resp_auth.status_code == 503
    assert auth_pool.status_snapshot()["disabled"] == 1

    # 4. Malformed Gemini response (no candidates) -> 502
    def gemini_empty(url, **kwargs):
        return httpx.Response(200, request=httpx.Request("POST", url), json={"candidates": []})

    r_empty = ProviderRouterClient(
        gemini_client=GeminiClient(http_post_fn=gemini_empty),
        groq_client=None,
        key_pools={"gemini": ProviderKeyPool("gemini", [("GEMINI_API_KEY", "AIza_e_1")]), "groq": ProviderKeyPool("groq", [])},
    )
    assert _run_with_router(r_empty).status_code == 502

    # 5. Invalid JSON output from Gemini -> 502
    def gemini_bad_json(url, **kwargs):
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "{not-valid-json"}]}}]},
        )

    r_bad_json = ProviderRouterClient(
        gemini_client=GeminiClient(http_post_fn=gemini_bad_json),
        groq_client=None,
        key_pools={"gemini": ProviderKeyPool("gemini", [("GEMINI_API_KEY", "AIza_j_1")]), "groq": ProviderKeyPool("groq", [])},
    )
    assert _run_with_router(r_bad_json).status_code == 502

    # 6. Malformed Groq response -> 502
    class BadGroqClient(GroqClient):
        def _invoke_chat_completion(self, client, *, create_kwargs):
            from types import SimpleNamespace

            msg = SimpleNamespace(content="not-json-at-all")
            choice = SimpleNamespace(message=msg, finish_reason="stop")
            usage = SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15)
            return SimpleNamespace(choices=[choice], usage=usage), None

    _install_mock_groq_sdk(monkeypatch, handlers_by_key={"gsk_bad": lambda _: None})
    r_bad_groq = ProviderRouterClient(
        gemini_client=None,
        groq_client=BadGroqClient(model="openai/gpt-oss-120b"),
        key_pools={"gemini": ProviderKeyPool("gemini", []), "groq": ProviderKeyPool("groq", [("GROQ_API_KEY", "gsk_bad")])},
    )
    assert _run_with_router(r_bad_groq).status_code == 502


def test_prefill_eight_field_missing_detection_and_end_to_end_submission(app, client, csrf_client, monkeypatch):
    from app.ai.gemini_client import GeminiClient
    from app.ai.key_pool import ProviderKeyPool
    from app.ai.router import ProviderRouterClient
    import app.services.event_prefill_service as prefill_svc
    from tests.conftest import extract_csrf_token

    token = _register_and_login(client, csrf_client, email="eight_prefill@example.com")

    # 1. All 6 required fields missing, optional end_date and description also null -> only 6 required fields reported
    def gemini_all_missing(url, **kwargs):
        return _gemini_prefill_http_ok(
            url,
            {
                "title": None,
                "event_type": None,
                "event_date": None,
                "end_date": None,
                "location": None,
                "guest_count": None,
                "budget_total": None,
                "description": "",
                "additional_requirements": [],
                "ambiguity_notes": [
                    "Start time not specified.",
                    "Timezone could not be determined.",
                    "Currency is unknown.",
                    "Duration not specified.",
                    "Year for date is missing.",
                ],
            },
        )

    router_missing = ProviderRouterClient(
        gemini_client=GeminiClient(http_post_fn=gemini_all_missing),
        groq_client=None,
        key_pools={"gemini": ProviderKeyPool("gemini", [("GEMINI_API_KEY", "AIza_m_1")]), "groq": ProviderKeyPool("groq", [])},
    )
    monkeypatch.setattr(prefill_svc, "build_ai_router_from_config", lambda cfg: router_missing)

    resp_missing = client.post(
        "/api/v1/events/prefill",
        headers={"X-CSRFToken": token},
        json={"description": "Planning an upcoming gathering on February 15."},
    )
    assert resp_missing.status_code == 200
    p_missing = resp_missing.get_json()["data"]["prefill"]
    assert p_missing["missing_fields"] == [
        "Event name",
        "Event type",
        "Start date",
        "Location",
        "Expected guest count",
        "Total budget",
    ]
    assert "End date" not in p_missing["missing_fields"]
    assert "Description & notes" not in p_missing["missing_fields"]
    assert p_missing["ambiguity_notes"] == ["Year for date is missing."]

    # 2. All 6 required fields present, optional end_date & description omitted -> missing_fields is empty & submits cleanly
    def gemini_six_required(url, **kwargs):
        return _gemini_prefill_http_ok(
            url,
            {
                "title": "January Tech Workshop",
                "event_type": "workshop",
                "event_date": "2027-01-20",
                "end_date": None,
                "location": "Bengaluru",
                "guest_count": 75,
                "budget_total": 120000.0,
                "description": "",
                "additional_requirements": [],
                "ambiguity_notes": [],
            },
        )

    router_ok = ProviderRouterClient(
        gemini_client=GeminiClient(http_post_fn=gemini_six_required),
        groq_client=None,
        key_pools={"gemini": ProviderKeyPool("gemini", [("GEMINI_API_KEY", "AIza_m_2")]), "groq": ProviderKeyPool("groq", [])},
    )
    monkeypatch.setattr(prefill_svc, "build_ai_router_from_config", lambda cfg: router_ok)

    resp_ok = client.post(
        "/api/v1/events/prefill",
        headers={"X-CSRFToken": token},
        json={"description": "January Tech Workshop in Bengaluru on 20 January 2027, 75 guests, 120000 budget."},
    )
    assert resp_ok.status_code == 200
    p_ok = resp_ok.get_json()["data"]["prefill"]
    assert p_ok["missing_fields"] == []
    assert p_ok["extracted_fields"] == [
        "Event name",
        "Event type",
        "Start date",
        "Location",
        "Expected guest count",
        "Total budget",
    ]

    # Submit extracted values directly to the simplified Create Event form
    form_csrf = extract_csrf_token(client.get("/events/new").get_data(as_text=True))
    f = p_ok["fields"]
    create_resp = client.post(
        "/events/new",
        data={
            "csrf_token": form_csrf,
            "title": f["title"],
            "event_type": f["event_type"],
            "event_date": f["event_date"],
            "end_date": f["end_date"] or "",
            "location": f["location"],
            "guest_count": str(f["guest_count"]),
            "budget_total": f["budget_total"],
            "description": f["description"] or "",
        },
        follow_redirects=False,
    )
    assert create_resp.status_code == 302
    event_id = create_resp.headers["Location"].rstrip("/").split("/")[-1]
    with app.app_context():
        ev = get_mongo_db()["events"].find_one({"id": event_id})
        assert ev is not None
        assert ev["title"] == "January Tech Workshop"


def test_prefill_comprehensive_english_hinglish_currency_dates_and_fallbacks(app, client, csrf_client, monkeypatch):
    import httpx
    from app.ai.gemini_client import GeminiClient, build_gemini_response_schema
    from app.ai.key_pool import ProviderKeyPool
    from app.ai.router import ProviderRouterClient
    import app.services.event_prefill_service as prefill_svc

    # Gemini responseSchema must require all declared properties so Gemini cannot stop at {"title": null}.
    gemini_schema = build_gemini_response_schema(EventPrefillOutput)
    assert set(gemini_schema.get("required") or []) == set(gemini_schema["properties"].keys())

    token = _register_and_login(client, csrf_client, email="comprehensive_prefill@example.com")

    # 1. Complete English description (with style_vibe, priorities, special_requirements)
    def gemini_english(url, **kwargs):
        return _gemini_prefill_http_ok(
            url,
            {
                "title": "Hyderabad Wedding Celebration",
                "event_type": "wedding",
                "custom_event_type": None,
                "event_date": "2027-03-20",
                "end_date": None,
                "location": "Hyderabad",
                "guest_count": 500,
                "budget_total": 1500000.0,
                "description": "Grand wedding ceremony with premium catering and live music.",
                "style_vibe": "Royal traditional",
                "priorities": ["Catering", "Venue & Decor", "Live Photography"],
                "additional_requirements": ["Wheelchair access", "Valet parking"],
                "ambiguity_notes": [],
            },
        )

    monkeypatch.setattr(
        prefill_svc,
        "build_ai_router_from_config",
        lambda cfg: ProviderRouterClient(
            gemini_client=GeminiClient(http_post_fn=gemini_english),
            groq_client=None,
            key_pools={"gemini": ProviderKeyPool("gemini", [("GEMINI_API_KEY", "AIza_c_1")]), "groq": ProviderKeyPool("groq", [])},
        ),
    )
    r1 = client.post(
        "/api/v1/events/prefill",
        headers={"X-CSRFToken": token},
        json={"description": "Wedding in Hyderabad, 500 people, 15 lakh budget, March 20, 2027, royal traditional vibe, wheelchair access and valet parking."},
    )
    assert r1.status_code == 200
    p1 = r1.get_json()["data"]["prefill"]
    assert p1["fields"]["title"] == "Hyderabad Wedding Celebration"
    assert p1["fields"]["event_type"] == "wedding"
    assert p1["fields"]["event_date"] == "2027-03-20"
    assert p1["fields"]["location"] == "Hyderabad"
    assert p1["fields"]["guest_count"] == 500
    assert p1["fields"]["budget_total"] == "1500000.00"
    assert p1["fields"]["style_vibe"] == "Royal traditional"
    assert p1["fields"]["priorities"] == ["Catering", "Venue & Decor", "Live Photography"]
    assert p1["fields"]["additional_requirements"] == ["Wheelchair access", "Valet parking"]
    assert p1["missing_fields"] == []

    # 2. Complete Hinglish description + deterministic recovery when AI omits fields
    def gemini_partial_ai(url, **kwargs):
        # Simulate an AI response that only extracted title, leaving the rest null.
        return _gemini_prefill_http_ok(
            url,
            {
                "title": "Delhi Shaadi Function",
                "event_type": None,
                "custom_event_type": None,
                "event_date": None,
                "end_date": None,
                "location": None,
                "guest_count": None,
                "budget_total": None,
                "description": "Sangeet aur dinner with 350 log.",
                "style_vibe": None,
                "priorities": [],
                "additional_requirements": [],
                "ambiguity_notes": [],
            },
        )

    monkeypatch.setattr(
        prefill_svc,
        "build_ai_router_from_config",
        lambda cfg: ProviderRouterClient(
            gemini_client=GeminiClient(http_post_fn=gemini_partial_ai),
            groq_client=None,
            key_pools={"gemini": ProviderKeyPool("gemini", [("GEMINI_API_KEY", "AIza_c_2")]), "groq": ProviderKeyPool("groq", [])},
        ),
    )
    r2 = client.post(
        "/api/v1/events/prefill",
        headers={"X-CSRFToken": token},
        json={"description": "Shaadi function in Delhi, around 350 log, 15L budget, Two-day event from March 20 to 21, 2027."},
    )
    assert r2.status_code == 200
    p2 = r2.get_json()["data"]["prefill"]
    assert p2["fields"]["event_type"] == "wedding"
    assert p2["fields"]["location"] == "Delhi"
    assert p2["fields"]["guest_count"] == 350
    assert p2["fields"]["budget_total"] == "1500000.00"
    assert p2["fields"]["event_date"] == "2027-03-20"
    assert p2["fields"]["end_date"] == "2027-03-21"
    assert p2["missing_fields"] == []

    # 3. Partial description (missing event_type and location) -> never invented
    def gemini_missing_loc_type(url, **kwargs):
        return _gemini_prefill_http_ok(
            url,
            {
                "title": "Team Celebration",
                "event_type": None,
                "custom_event_type": None,
                "event_date": "2027-06-10",
                "end_date": None,
                "location": None,
                "guest_count": 40,
                "budget_total": 150000.0,
                "description": "Celebration dinner.",
                "style_vibe": None,
                "priorities": [],
                "additional_requirements": [],
                "ambiguity_notes": [],
            },
        )

    monkeypatch.setattr(
        prefill_svc,
        "build_ai_router_from_config",
        lambda cfg: ProviderRouterClient(
            gemini_client=GeminiClient(http_post_fn=gemini_missing_loc_type),
            groq_client=None,
            key_pools={"gemini": ProviderKeyPool("gemini", [("GEMINI_API_KEY", "AIza_c_3")]), "groq": ProviderKeyPool("groq", [])},
        ),
    )
    r3 = client.post(
        "/api/v1/events/prefill",
        headers={"X-CSRFToken": token},
        json={"description": "Team Celebration on June 10, 2027 for 40 guests with ₹1,50,000 budget."},
    )
    assert r3.status_code == 200
    p3 = r3.get_json()["data"]["prefill"]
    assert p3["fields"]["event_type"] is None
    assert p3["fields"]["location"] is None
    assert "Event type" in p3["missing_fields"]
    assert "Location" in p3["missing_fields"]

    # 4. Indian currency formats and invalid negative guest/budget rejection
    parsed_inr = EventPrefillOutput(
        title="Gala",
        event_type="gala",
        guest_count="-50",
        budget_total="₹15,00,000",
    )
    assert parsed_inr.guest_count is None
    assert parsed_inr.budget_total == 1500000.0
    parsed_neg_budget = EventPrefillOutput(title="Test", budget_total="-5000")
    assert parsed_neg_budget.budget_total is None

    # 5. Malformed AI JSON response -> clean 502 error
    def gemini_malformed(url, **kwargs):
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "{not valid json"}]}}]},
        )

    monkeypatch.setattr(
        prefill_svc,
        "build_ai_router_from_config",
        lambda cfg: ProviderRouterClient(
            gemini_client=GeminiClient(http_post_fn=gemini_malformed),
            groq_client=None,
            key_pools={"gemini": ProviderKeyPool("gemini", [("GEMINI_API_KEY", "AIza_c_4")]), "groq": ProviderKeyPool("groq", [])},
        ),
    )
    r_malformed = client.post(
        "/api/v1/events/prefill",
        headers={"X-CSRFToken": token},
        json={"description": "Conference in Mumbai for 100 people."},
    )
    assert r_malformed.status_code == 502
    assert r_malformed.get_json()["error"]["code"] == "AI_INVALID_OUTPUT"

    # 6. AI provider failure (timeout) -> clean 504 error
    def gemini_timeout(url, **kwargs):
        raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(
        prefill_svc,
        "build_ai_router_from_config",
        lambda cfg: ProviderRouterClient(
            gemini_client=GeminiClient(http_post_fn=gemini_timeout),
            groq_client=None,
            key_pools={"gemini": ProviderKeyPool("gemini", [("GEMINI_API_KEY", "AIza_c_5")]), "groq": ProviderKeyPool("groq", [])},
        ),
    )
    r_timeout = client.post(
        "/api/v1/events/prefill",
        headers={"X-CSRFToken": token},
        json={"description": "Conference in Mumbai for 100 people."},
    )
    assert r_timeout.status_code == 504
    assert r_timeout.get_json()["error"]["code"] == "AI_TIMEOUT"

    # 7. Verify frontend form HTML & main.js support all extracted fields and repeated non-destructive edits
    form_html = client.get("/events/new").get_data(as_text=True)
    for field_id in (
        'id="title"',
        'id="event_type"',
        'id="custom_event_type"',
        'id="event_date"',
        'id="end_date"',
        'id="location"',
        'id="guest_count"',
        'id="budget_total"',
        'id="description"',
        'id="style_vibe"',
        'id="priorities_text"',
        'id="special_requirements"',
    ):
        assert field_id in form_html

    js_text = open("app/static/js/main.js", encoding="utf-8").read()
    for token_name in (
        'setFieldValue("custom_event_type"',
        'setFieldValue("style_vibe"',
        'setFieldValue("priorities_text"',
        'setFieldValue("special_requirements"',
        "intake-optional-details",
    ):
        assert token_name in js_text
