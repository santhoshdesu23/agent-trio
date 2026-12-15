"""Provider-independent AI client primitives and Groq structured-output implementation."""

from __future__ import annotations

import json
import logging
import random
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Generic, Mapping, TypeVar

import groq
from pydantic import BaseModel, ValidationError

from app.logging_config import redact_sensitive_text

logger = logging.getLogger(__name__)

SchemaT = TypeVar("SchemaT", bound=BaseModel)

_DURATION_PART_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(ms|h|m|s)", re.IGNORECASE)
_TRY_AGAIN_RE = re.compile(r"try again in\s+([0-9]+(?:\.[0-9]+)?)\s*(ms|s|m)\b", re.IGNORECASE)

_PERMANENT_QUOTA_MARKERS = (
    "insufficient_quota",
    "exceeded your current quota",
    "tokens per day (tpd)",
    "requests per day (rpd)",
    "billing_not_active",
    "organization has been restricted",
)


class AIError(Exception):
    """Base exception for AI integration failures."""

    error_category: str = "api_error"

    def __init__(
        self,
        message: str,
        *,
        user_message: str | None = None,
        raw_excerpt: str | None = None,
        status_code: int | None = None,
        provider: str | None = None,
        model: str | None = None,
        api_key_slot: str | None = None,
        finish_reason: str | None = None,
        fallback_used: bool = False,
        retry_count: int = 0,
        configured_max_tokens: int | None = None,
    ) -> None:
        safe_message = redact_sensitive_text(message)
        super().__init__(safe_message)
        self.user_message = redact_sensitive_text(user_message or safe_message)
        self.raw_excerpt = redact_sensitive_text(raw_excerpt) if raw_excerpt else None
        self.status_code = status_code
        self.provider = provider
        self.model = model
        self.api_key_slot = api_key_slot
        self.finish_reason = finish_reason
        self.fallback_used = fallback_used
        self.retry_count = retry_count
        self.configured_max_tokens = configured_max_tokens


def strip_json_fences(raw_text: str) -> str:
    """Strip optional markdown code fences (e.g. ```json ... ```) around JSON."""
    text = (raw_text or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].lstrip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


class AIConfigurationError(AIError):
    """Raised when required AI provider configuration or API key slot is missing."""

    error_category = "api_error"


class AIAuthenticationError(AIError):
    """Raised when the AI provider rejects an API key or permission."""

    error_category = "auth_error"


class AITimeoutError(AIError):
    """Raised when the AI provider request times out."""

    error_category = "timeout"


class AIRateLimitError(AIError):
    """Raised when the AI provider enforces a temporary rate limit."""

    error_category = "rate_limited"

    def __init__(
        self,
        message: str,
        *,
        user_message: str | None = None,
        retry_after_seconds: float | None = None,
        raw_excerpt: str | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(
            message,
            user_message=user_message,
            raw_excerpt=raw_excerpt,
            status_code=status_code,
        )
        self.retry_after_seconds = retry_after_seconds


class AIQuotaExceededError(AIError):
    """Raised when account billing quota or daily RPD/TPD allocation is exhausted."""

    # Mapped to 'rate_limited' log status to satisfy the PostgreSQL check constraint cleanly.
    error_category = "rate_limited"


class AIProviderError(AIError):
    """Raised on upstream AI provider errors."""

    error_category = "api_error"

    def __init__(
        self,
        message: str,
        *,
        user_message: str | None = None,
        retryable: bool = False,
        raw_excerpt: str | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(
            message,
            user_message=user_message,
            raw_excerpt=raw_excerpt,
            status_code=status_code,
        )
        self.retryable = retryable


class AIModelUnavailableError(AIProviderError):
    """Raised when a specific model is unavailable for a credential (e.g. HTTP 404)."""

    error_category = "api_error"

    def __init__(
        self,
        message: str,
        *,
        user_message: str | None = None,
        raw_excerpt: str | None = None,
        status_code: int | None = 404,
        provider: str | None = None,
        model: str | None = None,
        api_key_slot: str | None = None,
    ) -> None:
        super().__init__(
            message,
            user_message=user_message,
            retryable=True,
            raw_excerpt=raw_excerpt,
            status_code=status_code,
        )
        self.provider = provider
        self.model = model
        self.api_key_slot = api_key_slot


class AIValidationError(AIError):
    """Raised when AI output is malformed JSON or fails Pydantic schema validation."""

    error_category = "validation_error"

    def __init__(
        self,
        message: str,
        *,
        user_message: str | None = None,
        raw_excerpt: str | None = None,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        total_tokens: int | None = None,
        status_code: int | None = None,
        provider: str | None = None,
        model: str | None = None,
        api_key_slot: str | None = None,
        finish_reason: str | None = None,
        configured_max_tokens: int | None = None,
    ) -> None:
        super().__init__(
            message,
            user_message=user_message,
            raw_excerpt=raw_excerpt,
            status_code=status_code,
            provider=provider,
            model=model,
            api_key_slot=api_key_slot,
            finish_reason=finish_reason,
            configured_max_tokens=configured_max_tokens,
        )
        self.prompt_tokens = max(0, int(prompt_tokens)) if prompt_tokens is not None else None
        self.completion_tokens = max(0, int(completion_tokens)) if completion_tokens is not None else None
        self.total_tokens = max(0, int(total_tokens)) if total_tokens is not None else None


class AITokenLimitError(AIValidationError):
    """Raised when an AI response is truncated by completion-token limits."""

    error_category = "validation_error"


@dataclass(frozen=True)
class AIInvocationResult(Generic[SchemaT]):
    """Validated structured response and operational metrics from a single agent call."""

    parsed: SchemaT
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    latency_ms: int
    model: str
    raw_excerpt: str
    attempts: int
    rate_limit_remaining_tokens: int | None = None
    rate_limit_reset_seconds: float | None = None
    provider: str = ""
    api_key_slot: str = ""
    finish_reason: str | None = None
    fallback_used: bool = False
    configured_max_tokens: int | None = None


def parse_duration_seconds(raw_value: Any) -> float | None:
    """Parse numeric seconds or Groq duration syntax (e.g. '18.9375s', '1m5s', '500ms')."""
    if raw_value is None:
        return None
    text = str(raw_value).strip()
    if not text:
        return None

    try:
        numeric = float(text)
        return max(0.0, numeric)
    except ValueError:
        pass

    matches = _DURATION_PART_RE.findall(text)
    if not matches:
        return None

    total = 0.0
    for amount_str, unit in matches:
        amount = float(amount_str)
        lowered = unit.lower()
        if lowered == "ms":
            total += amount / 1000.0
        elif lowered == "s":
            total += amount
        elif lowered == "m":
            total += amount * 60.0
        elif lowered == "h":
            total += amount * 3600.0
    return max(0.0, total)


def extract_rate_limit_headers(headers: Mapping[str, Any] | None) -> tuple[int | None, float | None]:
    """Read x-ratelimit-remaining-tokens and x-ratelimit-reset-tokens from HTTP headers."""
    if not headers:
        return None, None
    lowered = {str(k).lower(): v for k, v in headers.items()}

    remaining_tokens: int | None = None
    raw_remaining = lowered.get("x-ratelimit-remaining-tokens")
    if raw_remaining is not None:
        try:
            remaining_tokens = max(0, int(str(raw_remaining).strip()))
        except ValueError:
            remaining_tokens = None

    reset_seconds = parse_duration_seconds(
        lowered.get("x-ratelimit-reset-tokens")
        or lowered.get("retry-after")
        or lowered.get("x-ratelimit-reset-requests")
    )
    return remaining_tokens, reset_seconds


def extract_retry_after_from_exception(exc: Exception) -> float | None:
    """Extract wait duration in seconds from Groq 429 headers or message body."""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) if response is not None else None
    if headers:
        lowered = {str(k).lower(): v for k, v in headers.items()}
        for header_name in (
            "retry-after",
            "x-ratelimit-reset-tokens",
            "x-ratelimit-reset-requests",
        ):
            parsed = parse_duration_seconds(lowered.get(header_name))
            if parsed is not None:
                return parsed

    msg = str(exc)
    match = _TRY_AGAIN_RE.search(msg)
    if match:
        amount = float(match.group(1))
        unit = match.group(2).lower()
        if unit == "ms":
            return amount / 1000.0
        if unit == "m":
            return amount * 60.0
        return amount
    return None


def is_permanent_quota_error(exc: Exception) -> bool:
    """Distinguish permanent billing/daily quota exhaustion from transient RPM/TPM limits."""
    text = str(exc).lower()
    if any(marker in text for marker in _PERMANENT_QUOTA_MARKERS):
        return True
    body = getattr(exc, "body", None)
    if isinstance(body, Mapping):
        err_obj = body.get("error") if isinstance(body.get("error"), Mapping) else body
        code = str(err_obj.get("code") or "").lower()
        err_type = str(err_obj.get("type") or "").lower()
        if code in {"insufficient_quota", "billing_not_active"} or err_type == "insufficient_quota":
            return True
    return False


def _truncate_excerpt(raw_text: str | None, limit: int = 1200) -> str:
    if not raw_text:
        return ""
    cleaned = redact_sensitive_text(str(raw_text)).strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit] + "...[truncated]"


def _enforce_strict_schema_node(node: Any, *, inside_properties: bool = False) -> Any:
    """Recursively ensure every JSON Schema object node conforms to strict mode."""
    if isinstance(node, list):
        return [_enforce_strict_schema_node(item, inside_properties=False) for item in node]
    if not isinstance(node, dict):
        return node

    if inside_properties:
        # Never drop actual field names (e.g. 'title' or 'default') inside a properties mapping.
        return {
            field_name: _enforce_strict_schema_node(field_schema, inside_properties=False)
            for field_name, field_schema in node.items()
        }

    updated: dict[str, Any] = {}
    for key, val in node.items():
        if key in ("default", "title"):
            continue
        updated[key] = _enforce_strict_schema_node(
            val,
            inside_properties=(key == "properties"),
        )

    if updated.get("type") == "object" or "properties" in updated:
        updated["type"] = "object"
        updated["additionalProperties"] = False
        props = updated.get("properties")
        if isinstance(props, dict):
            updated["required"] = list(props.keys())

    if "$defs" in updated and isinstance(updated["$defs"], dict):
        updated["$defs"] = {
            name: _enforce_strict_schema_node(defn, inside_properties=False)
            for name, defn in updated["$defs"].items()
        }

    return updated


def build_strict_json_schema(schema_cls: type[BaseModel]) -> dict[str, Any]:
    """Generate a Groq-compatible strict JSON Schema dictionary from a Pydantic model."""
    return _enforce_strict_schema_node(schema_cls.model_json_schema())


def _extract_usage_counts(response: Any) -> tuple[int | None, int | None, int | None]:
    usage = getattr(response, "usage", None)
    if usage is None:
        return None, None, None
    raw_pt = getattr(usage, "prompt_tokens", None)
    raw_ct = getattr(usage, "completion_tokens", None)
    raw_tt = getattr(usage, "total_tokens", None)
    if raw_pt is None and raw_ct is None and raw_tt is None:
        return None, None, None
    prompt_tokens = max(0, int(raw_pt or 0))
    completion_tokens = max(0, int(raw_ct or 0))
    total_tokens = max(0, int(raw_tt if raw_tt is not None else (prompt_tokens + completion_tokens)))
    return prompt_tokens, completion_tokens, total_tokens


def _extract_message_content(response: Any) -> str:
    choices = getattr(response, "choices", None)
    if not choices:
        raise AIValidationError(
            "AI provider returned no completion choices.",
            user_message="The AI agent returned an empty response.",
        )
    message = getattr(choices[0], "message", None)
    content = getattr(message, "content", None)
    if not isinstance(content, str) or not content.strip():
        raise AIValidationError(
            "AI provider returned an empty message payload.",
            user_message="The AI agent returned an incomplete response.",
        )
    return content.strip()


class GroqClient:
    """Shared, header-aware Groq structured-output client supporting per-agent API keys."""

    def __init__(
        self,
        *,
        model: str,
        timeout: float = 60.0,
        max_retries: int = 3,
        retry_backoff_seconds: float = 1.5,
        retry_max_wait_seconds: float = 25.0,
        max_completion_tokens: int = 4096,
        client_factory: Callable[..., Any] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        jitter_fn: Callable[[float, float], float] | None = None,
    ) -> None:
        self.model = (model or "").strip()
        self.timeout = max(1.0, float(timeout))
        self.max_retries = max(0, int(max_retries))
        self.retry_backoff_seconds = max(0.0, float(retry_backoff_seconds))
        self.retry_max_wait_seconds = max(1.0, float(retry_max_wait_seconds))
        self.max_completion_tokens = max(400, int(max_completion_tokens))
        self._client_factory = client_factory
        self.sleep_fn = sleep_fn or time.sleep
        self._jitter = jitter_fn or random.uniform

    def _build_client(self, api_key: str) -> Any:
        factory = self._client_factory or groq.Groq
        return factory(
            api_key=api_key,
            timeout=self.timeout,
            max_retries=0,
        )

    def _compute_backoff_delay(self, attempt: int, retry_after: float | None = None) -> float:
        """Compute bounded exponential backoff with jitter while respecting Retry-After."""
        if self.retry_backoff_seconds <= 0 and not retry_after:
            return 0.0

        exp_base = self.retry_backoff_seconds * (2 ** (attempt - 1))
        exp_jitter = exp_base * self._jitter(0.8, 1.25)
        bounded_exp = min(self.retry_max_wait_seconds, exp_jitter)

        if retry_after is not None and retry_after > 0:
            jitter_pad = self._jitter(0.25, 0.85) if self.retry_backoff_seconds > 0 else 0.0
            return min(self.retry_max_wait_seconds, max(bounded_exp, retry_after + jitter_pad))

        return bounded_exp

    def _invoke_chat_completion(
        self,
        client: Any,
        *,
        create_kwargs: dict[str, Any],
    ) -> tuple[Any, Mapping[str, Any] | None]:
        completions = client.chat.completions
        if hasattr(completions, "with_raw_response"):
            raw_resp = completions.with_raw_response.create(**create_kwargs)
            return raw_resp.parse(), getattr(raw_resp, "headers", None)
        response = completions.create(**create_kwargs)
        return response, None

    def generate_structured(
        self,
        *,
        api_key: str,
        api_key_slot: str,
        schema_name: str,
        response_schema: type[SchemaT],
        system_prompt: str,
        user_payload: dict[str, Any],
        temperature: float = 0.2,
        max_completion_tokens: int | None = None,
    ) -> AIInvocationResult[SchemaT]:
        """Call Groq chat completions with strict JSON Schema and header-aware retries."""
        normalized_key = (api_key or "").strip()
        if not normalized_key:
            raise AIConfigurationError(
                f"Missing required Groq API key for {api_key_slot}.",
                user_message=(
                    f"AI configuration is incomplete: {api_key_slot} is not configured on the server."
                ),
            )

        if not self.model:
            raise AIConfigurationError(
                "Missing required GROQ_MODEL configuration.",
                user_message="AI model configuration is missing on the server.",
            )

        strict_schema = build_strict_json_schema(response_schema)
        serialized_user_payload = json.dumps(user_payload, ensure_ascii=False, separators=(",", ":"))
        client = self._build_client(normalized_key)
        completion_cap = max_completion_tokens or self.max_completion_tokens

        create_kwargs = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": serialized_user_payload},
            ],
            "temperature": temperature,
            "max_completion_tokens": completion_cap,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": schema_name,
                    "strict": True,
                    "schema": strict_schema,
                },
            },
        }

        started_monotonic = time.monotonic()
        last_transient_error: AIError | None = None
        total_attempts = self.max_retries + 1

        for attempt in range(1, total_attempts + 1):
            retry_after_hint: float | None = None
            try:
                response, headers = self._invoke_chat_completion(
                    client,
                    create_kwargs=create_kwargs,
                )
            except (groq.AuthenticationError, groq.PermissionDeniedError) as exc:
                raise AIAuthenticationError(
                    f"Groq authentication failed for {api_key_slot}: {exc}",
                    user_message=(
                        f"AI provider authentication failed for {api_key_slot}. "
                        "Please verify your Groq API credentials."
                    ),
                ) from exc
            except groq.BadRequestError as exc:
                body = getattr(exc, "body", None)
                err_obj = (
                    body.get("error")
                    if isinstance(body, Mapping) and isinstance(body.get("error"), Mapping)
                    else (body if isinstance(body, Mapping) else {})
                )
                err_code = str(err_obj.get("code") or "").lower()
                err_text = str(exc).lower()
                if err_code == "json_validate_failed" or "json_validate_failed" in err_text:
                    failed_gen = err_obj.get("failed_generation")
                    excerpt = _truncate_excerpt(str(failed_gen)) if failed_gen else None
                    if "max completion tokens reached" in err_text or "output was truncated" in err_text:
                        raise AITokenLimitError(
                            f"Groq token limit truncated {schema_name} (cap={completion_cap}): {exc}",
                            user_message=(
                                "The AI agent reached its completion-token limit before finishing a complete plan. "
                                "Increase the agent completion token limit or retry."
                            ),
                            raw_excerpt=excerpt,
                            prompt_tokens=None,
                            completion_tokens=None,
                            total_tokens=None,
                            status_code=400,
                            provider="groq",
                            model=self.model,
                            api_key_slot=api_key_slot,
                            finish_reason="length",
                            configured_max_tokens=completion_cap,
                        ) from exc
                    raise AIValidationError(
                        f"Groq json_validate_failed for {schema_name}: {exc}",
                        user_message=(
                            "The AI agent failed strict JSON output validation on the provider. "
                            "Please retry the run."
                        ),
                        raw_excerpt=excerpt,
                    ) from exc
                raise AIProviderError(
                    f"Groq rejected request payload for {schema_name}: {exc}",
                    user_message="The AI service rejected the planning request configuration.",
                    retryable=False,
                ) from exc
            except groq.APITimeoutError as exc:
                last_transient_error = AITimeoutError(
                    f"Groq request timed out on attempt {attempt} for {api_key_slot}: {exc}",
                    user_message="The AI planning service timed out. Please try again shortly.",
                )
            except groq.RateLimitError as exc:
                if is_permanent_quota_error(exc):
                    raise AIQuotaExceededError(
                        f"Groq quota exhausted for {api_key_slot}: {exc}",
                        user_message=(
                            "Your Groq API quota or daily limit has been reached. "
                            "Check Groq billing or daily quota before retrying."
                        ),
                    ) from exc

                retry_after_hint = extract_retry_after_from_exception(exc)
                if retry_after_hint is not None and retry_after_hint > self.retry_max_wait_seconds:
                    wait_note = f" Please wait about {int(round(retry_after_hint))}s and retry."
                    raise AIRateLimitError(
                        f"Groq rate limit reset ({retry_after_hint:.2f}s) exceeds max retry wait ({self.retry_max_wait_seconds}s) for {api_key_slot}: {exc}",
                        user_message="The AI planning service is rate-limited." + wait_note,
                        retry_after_seconds=retry_after_hint,
                    ) from exc

                wait_hint = (
                    f" Please wait about {int(round(retry_after_hint))}s before retrying."
                    if retry_after_hint
                    else " Please wait a moment and try again."
                )
                last_transient_error = AIRateLimitError(
                    f"Groq rate limit reached on attempt {attempt} for {api_key_slot}: {exc}",
                    user_message=f"The AI planning service is temporarily rate-limited.{wait_hint}",
                    retry_after_seconds=retry_after_hint,
                )
            except (groq.APIConnectionError, groq.InternalServerError) as exc:
                last_transient_error = AIProviderError(
                    f"Transient Groq service error on attempt {attempt}: {exc}",
                    user_message="The AI planning service is temporarily unavailable. Please retry.",
                    retryable=True,
                )
            except groq.APIStatusError as exc:
                status_code = getattr(exc, "status_code", 500)
                if status_code in (401, 403):
                    raise AIAuthenticationError(
                        f"Groq status {status_code} for {api_key_slot}: {exc}",
                        user_message=(
                            f"AI provider authentication failed for {api_key_slot}. "
                            "Please verify your Groq API credentials."
                        ),
                    ) from exc
                if status_code == 429:
                    if is_permanent_quota_error(exc):
                        raise AIQuotaExceededError(
                            f"Groq HTTP 429 quota exhausted for {api_key_slot}: {exc}",
                            user_message=(
                                "Your Groq API quota or daily limit has been reached. "
                                "Check Groq billing or daily quota before retrying."
                            ),
                        ) from exc
                    retry_after_hint = extract_retry_after_from_exception(exc)
                    if retry_after_hint is not None and retry_after_hint > self.retry_max_wait_seconds:
                        raise AIRateLimitError(
                            f"Groq HTTP 429 wait ({retry_after_hint:.2f}s) exceeds max retry wait for {api_key_slot}: {exc}",
                            user_message=(
                                f"The AI planning service is rate-limited. Please wait about "
                                f"{int(round(retry_after_hint))}s and retry."
                            ),
                            retry_after_seconds=retry_after_hint,
                        ) from exc
                    last_transient_error = AIRateLimitError(
                        f"Groq HTTP 429 on attempt {attempt}: {exc}",
                        user_message="The AI planning service is temporarily rate-limited. Please wait and retry.",
                        retry_after_seconds=retry_after_hint,
                    )
                elif status_code >= 500:
                    last_transient_error = AIProviderError(
                        f"Groq HTTP {status_code} on attempt {attempt}: {exc}",
                        user_message="The AI planning service encountered a temporary upstream error.",
                        retryable=True,
                    )
                else:
                    raise AIProviderError(
                        f"Groq HTTP {status_code} error: {exc}",
                        user_message="The AI planning service could not process the request.",
                        retryable=False,
                    ) from exc
            except groq.GroqError as exc:
                raise AIProviderError(
                    f"Unexpected Groq SDK error: {exc}",
                    user_message="The AI planning service failed to complete the request.",
                    retryable=False,
                ) from exc
            else:
                prompt_tokens, completion_tokens, total_tokens = _extract_usage_counts(response)
                choices = getattr(response, "choices", None)
                finish_reason = getattr(choices[0], "finish_reason", None) if choices else None
                raw_content = _extract_message_content(response)
                excerpt = _truncate_excerpt(raw_content)

                if finish_reason == "length":
                    raise AITokenLimitError(
                        f"Completion truncated at finish_reason='length' for {schema_name} (cap={completion_cap}).",
                        user_message=(
                            "The AI agent reached its completion-token limit and returned partial output."
                        ),
                        raw_excerpt=excerpt,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        total_tokens=total_tokens,
                    )

                try:
                    decoded = json.loads(strip_json_fences(raw_content))
                except json.JSONDecodeError as exc:
                    raise AIValidationError(
                        f"Malformed JSON from {schema_name}: {exc}",
                        user_message="The AI agent returned invalid JSON that failed validation.",
                        raw_excerpt=excerpt,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        total_tokens=total_tokens,
                    ) from exc

                try:
                    parsed = response_schema.model_validate(decoded)
                except ValidationError as exc:
                    raise AIValidationError(
                        f"Pydantic schema validation failed for {schema_name}: {exc}",
                        user_message=(
                            "The AI agent response missed required fields or violated schema constraints."
                        ),
                        raw_excerpt=excerpt,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        total_tokens=total_tokens,
                    ) from exc

                remaining_tokens, reset_seconds = extract_rate_limit_headers(headers)
                latency_ms = max(0, int((time.monotonic() - started_monotonic) * 1000))

                logger.info(
                    "Groq call succeeded schema=%s slot=%s attempt=%s prompt_tokens=%s completion_tokens=%s remaining_tokens=%s latency_ms=%s",
                    schema_name,
                    api_key_slot,
                    attempt,
                    prompt_tokens,
                    completion_tokens,
                    remaining_tokens,
                    latency_ms,
                )

                return AIInvocationResult(
                    parsed=parsed,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=total_tokens,
                    latency_ms=latency_ms,
                    model=self.model,
                    raw_excerpt=excerpt,
                    attempts=attempt,
                    rate_limit_remaining_tokens=remaining_tokens,
                    rate_limit_reset_seconds=reset_seconds,
                    provider="groq",
                    api_key_slot=api_key_slot,
                    finish_reason=str(finish_reason) if finish_reason else None,
                    configured_max_tokens=completion_cap,
                )

            if attempt < total_attempts:
                delay = self._compute_backoff_delay(attempt, retry_after=retry_after_hint)
                logger.warning(
                    "Groq transient failure schema=%s slot=%s attempt=%s/%s retry_after=%s waiting=%.2fs",
                    schema_name,
                    api_key_slot,
                    attempt,
                    total_attempts,
                    retry_after_hint,
                    delay,
                )
                if delay > 0:
                    self.sleep_fn(delay)

        assert last_transient_error is not None
        raise last_transient_error
