"""Google Gemini structured-output REST client using httpx."""

from __future__ import annotations

import copy
import json
import time
from typing import Any, Callable, Type

import httpx
from pydantic import BaseModel, ValidationError

from app.ai.client import (
    AIAuthenticationError,
    AIConfigurationError,
    AIInvocationResult,
    AIModelUnavailableError,
    AIProviderError,
    AIQuotaExceededError,
    AIRateLimitError,
    AITimeoutError,
    AITokenLimitError,
    AIValidationError,
    _truncate_excerpt,
    extract_retry_after_from_exception,
    is_permanent_quota_error,
    strip_json_fences,
)

_UNSUPPORTED_GEMINI_SCHEMA_KEYS = frozenset(
    {
        "$defs",
        "$schema",
        "title",
        "default",
        "additionalProperties",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "minimum",
        "maximum",
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "pattern",
        "format",
        "multipleOf",
        "examples",
        "readOnly",
        "writeOnly",
        "deprecated",
    }
)


def _infer_type_from_const(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    return "string"


def _resolve_refs_for_gemini(node: Any, defs: dict[str, Any]) -> Any:
    """Inline JSON Schema $defs/$ref and strip unsupported keywords for Gemini responseSchema."""
    if isinstance(node, list):
        return [_resolve_refs_for_gemini(item, defs) for item in node]
    if not isinstance(node, dict):
        return node

    if "$ref" in node:
        ref_path = str(node["$ref"])
        ref_name = ref_path.split("/")[-1]
        if ref_name in defs:
            return _resolve_refs_for_gemini(copy.deepcopy(defs[ref_name]), defs)

    if "anyOf" in node and isinstance(node["anyOf"], list):
        branches = node["anyOf"]
        non_null = [
            item for item in branches if not (isinstance(item, dict) and item.get("type") == "null")
        ]
        has_null = len(non_null) < len(branches)
        if len(non_null) == 1:
            resolved = _resolve_refs_for_gemini(non_null[0], defs)
            if isinstance(resolved, dict):
                if has_null:
                    resolved["nullable"] = True
                if "description" in node and "description" not in resolved:
                    resolved["description"] = node["description"]
                return resolved
        elif len(non_null) > 1:
            resolved_branches = [_resolve_refs_for_gemini(item, defs) for item in non_null]
            enum_values: list[Any] = []
            if all(
                isinstance(b, dict) and isinstance(b.get("enum"), list) and len(b["enum"]) == 1
                for b in resolved_branches
            ):
                for b in resolved_branches:
                    enum_values.append(b["enum"][0])
                merged: dict[str, Any] = {
                    "type": _infer_type_from_const(enum_values[0]),
                    "enum": enum_values,
                }
                if has_null:
                    merged["nullable"] = True
                return merged
            first = resolved_branches[0]
            if isinstance(first, dict):
                if has_null:
                    first["nullable"] = True
                return first

    cleaned: dict[str, Any] = {}
    if "const" in node:
        const_val = node["const"]
        inferred_type = str(node.get("type") or _infer_type_from_const(const_val))
        cleaned["type"] = inferred_type
        # Gemini responseSchema only supports `enum` on STRING fields; boolean Literal[True]
        # must omit `enum` (Pydantic still enforces exact Literal[True] on validation).
        if isinstance(const_val, str):
            cleaned["enum"] = [const_val]

    for k, v in node.items():
        if k in _UNSUPPORTED_GEMINI_SCHEMA_KEYS or k in ("const", "anyOf"):
            continue
        if k == "properties" and isinstance(v, dict):
            # Preserve every property name (including fields named 'title' or 'default').
            cleaned["properties"] = {
                prop_name: _resolve_refs_for_gemini(prop_schema, defs)
                for prop_name, prop_schema in v.items()
            }
            continue
        cleaned[k] = _resolve_refs_for_gemini(v, defs)
    if isinstance(cleaned.get("properties"), dict):
        # Require all declared properties so Gemini emits every field (nullable ones as null)
        # instead of stopping early on a partial object like {"title": null}.
        cleaned["required"] = list(cleaned["properties"].keys())
    return cleaned


def build_gemini_response_schema(schema_cls: Type[BaseModel]) -> dict[str, Any]:
    """Convert a Pydantic model into a Gemini-compatible responseSchema."""
    raw = schema_cls.model_json_schema()
    defs = raw.get("$defs") if isinstance(raw.get("$defs"), dict) else {}
    return _resolve_refs_for_gemini(raw, defs)


class GeminiClient:
    """Structured JSON client for Google Gemini REST API."""

    BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(
        self,
        *,
        model: str = "gemini-2.5-flash",
        timeout: float = 60.0,
        max_completion_tokens: int = 4096,
        http_post_fn: Callable[..., httpx.Response] | None = None,
    ) -> None:
        self.model = (model or "gemini-2.5-flash").strip()
        self.timeout = float(timeout)
        self.max_completion_tokens = int(max_completion_tokens)
        self._http_post = http_post_fn

    def generate_structured(
        self,
        *,
        api_key: str,
        api_key_slot: str,
        schema_name: str,
        response_schema: Type[BaseModel],
        system_prompt: str,
        user_payload: dict[str, Any],
        temperature: float = 0.2,
        max_completion_tokens: int | None = None,
        model_override: str | None = None,
    ) -> AIInvocationResult[Any]:
        active_model = (model_override or self.model or "gemini-2.5-flash").strip()
        if not api_key or not api_key.strip():
            raise AIConfigurationError(
                f"Missing Gemini API key in {api_key_slot}.",
                user_message="AI planning credentials are not configured on the server.",
            )

        url = f"{self.BASE_URL}/{active_model}:generateContent"
        headers = {
            "x-goog-api-key": api_key.strip(),
            "Content-Type": "application/json",
        }
        body = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": json.dumps(user_payload, ensure_ascii=False)}],
                }
            ],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": int(max_completion_tokens or self.max_completion_tokens),
                "responseMimeType": "application/json",
                "responseSchema": build_gemini_response_schema(response_schema),
            },
        }

        started = time.monotonic()
        try:
            if self._http_post is not None:
                resp = self._http_post(url, headers=headers, json=body, timeout=self.timeout)
            else:
                with httpx.Client(timeout=self.timeout) as client:
                    resp = client.post(url, headers=headers, json=body)
        except httpx.TimeoutException as exc:
            raise AITimeoutError(
                f"Gemini timed out for {schema_name} ({api_key_slot}): {exc}",
                user_message="The AI service timed out while generating your plan. Please retry.",
            ) from exc
        except httpx.HTTPError as exc:
            raise AIProviderError(
                f"Gemini transport error ({api_key_slot}): {exc}",
                user_message="Unable to reach the AI service right now.",
                retryable=True,
            ) from exc

        latency_ms = int((time.monotonic() - started) * 1000)

        if resp.status_code in (401, 403):
            raise AIAuthenticationError(
                f"Gemini authentication failed ({api_key_slot}).",
                user_message="Server AI authentication failed.",
                status_code=resp.status_code,
            )

        if resp.status_code == 429:
            err_text = resp.text or "Rate limit exceeded"
            if is_permanent_quota_error(Exception(err_text)):
                raise AIQuotaExceededError(
                    f"Gemini quota exhausted ({api_key_slot}).",
                    user_message="AI quota limit reached. Please check API billing or try later.",
                    status_code=429,
                )
            retry_after = extract_retry_after_from_exception(
                type("R", (), {"response": resp, "__str__": lambda self: err_text})()
            )
            raise AIRateLimitError(
                f"Gemini rate limited ({api_key_slot}).",
                user_message="The AI service is temporarily busy. Please try again shortly.",
                retry_after_seconds=retry_after or 15.0,
                status_code=429,
            )

        if resp.status_code >= 500:
            raise AIProviderError(
                f"Gemini upstream server error HTTP {resp.status_code} ({api_key_slot}).",
                user_message="The AI provider experienced a temporary error.",
                retryable=True,
                status_code=resp.status_code,
            )

        if resp.status_code == 404:
            lower_text = (resp.text or "").lower()
            if any(
                marker in lower_text
                for marker in (
                    "no longer available to new users",
                    "is not found",
                    "not supported for generatecontent",
                    "models/",
                )
            ):
                raise AIModelUnavailableError(
                    f"Gemini model '{active_model}' unavailable for {api_key_slot}: {_truncate_excerpt(resp.text, 240)}",
                    user_message="The configured Gemini model is unavailable for this API key.",
                    status_code=404,
                    provider="gemini",
                    model=active_model,
                    api_key_slot=api_key_slot,
                )

        if resp.status_code >= 400:
            raise AIProviderError(
                f"Gemini rejected request HTTP {resp.status_code}: {_truncate_excerpt(resp.text, 300)}",
                user_message="The AI provider could not process this request.",
                retryable=False,
                status_code=resp.status_code,
            )

        data = resp.json()
        usage = data.get("usageMetadata")
        if isinstance(usage, dict) and (
            "promptTokenCount" in usage or "candidatesTokenCount" in usage or "totalTokenCount" in usage
        ):
            prompt_tokens: int | None = int(usage.get("promptTokenCount", 0) or 0)
            completion_tokens: int | None = int(usage.get("candidatesTokenCount", 0) or 0)
            total_tokens: int | None = int(
                usage.get("totalTokenCount", prompt_tokens + completion_tokens) or 0
            )
        else:
            prompt_tokens = None
            completion_tokens = None
            total_tokens = None

        configured_cap = int(max_completion_tokens or self.max_completion_tokens)

        candidates = data.get("candidates") or []
        if not candidates:
            raise AIValidationError(
                "Gemini returned no candidates.",
                user_message="The AI agent returned an empty response.",
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
            )

        cand = candidates[0]
        finish_reason = str(cand.get("finishReason") or "").upper()
        parts = ((cand.get("content") or {}).get("parts")) or []
        raw_text = "".join(str(p.get("text") or "") for p in parts).strip()

        if finish_reason == "MAX_TOKENS":
            raise AITokenLimitError(
                f"Gemini output truncated at MAX_TOKENS for {schema_name}.",
                user_message="The AI response exceeded its token limit before finishing.",
                raw_excerpt=_truncate_excerpt(raw_text),
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
                status_code=200,
                provider="gemini",
                model=active_model,
                api_key_slot=api_key_slot,
                finish_reason="MAX_TOKENS",
                configured_max_tokens=configured_cap,
            )

        try:
            parsed_json = json.loads(strip_json_fences(raw_text))
            validated = response_schema.model_validate(parsed_json)
        except (json.JSONDecodeError, ValidationError) as exc:
            raise AIValidationError(
                f"Gemini output failed {schema_name} validation: {exc}",
                user_message="The AI agent returned an invalid structured response.",
                raw_excerpt=_truncate_excerpt(raw_text),
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
            ) from exc

        return AIInvocationResult(
            parsed=validated,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            latency_ms=latency_ms,
            model=active_model,
            raw_excerpt=_truncate_excerpt(raw_text),
            attempts=1,
            provider="gemini",
            api_key_slot=api_key_slot,
            finish_reason=finish_reason or None,
            configured_max_tokens=configured_cap,
        )
