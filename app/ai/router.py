"""Multi-provider AI router with shared Gemini/Groq key pools, cooldowns, and fallback."""

from __future__ import annotations

from dataclasses import is_dataclass, replace
from typing import Any, Type

from pydantic import BaseModel

from app.ai.client import (
    AIAuthenticationError,
    AIConfigurationError,
    AIError,
    AIInvocationResult,
    AIModelUnavailableError,
    AIProviderError,
    AIQuotaExceededError,
    AIRateLimitError,
    AITimeoutError,
    AITokenLimitError,
    AIValidationError,
    GroqClient,
)
from app.ai.gemini_client import GeminiClient
from app.ai.key_pool import ProviderKeyPool


class ProviderRouterClient:
    """Routes structured-output requests across primary (Gemini) and fallback (Groq) key pools."""

    def __init__(
        self,
        *,
        gemini_client: GeminiClient | None,
        groq_client: GroqClient | None,
        key_pools: dict[str, ProviderKeyPool],
        primary_provider: str = "gemini",
        fallback_provider: str = "groq",
        ai_provider_mode: str = "auto",
        quota_cooldown_seconds: float = 300.0,
        gemini_fallback_models: tuple[str, ...] = ("gemini-3.5-flash-lite",),
    ) -> None:
        self.gemini_client = gemini_client
        self.groq_client = groq_client
        self.key_pools = key_pools
        self.primary_provider = primary_provider
        self.fallback_provider = fallback_provider
        self.ai_provider_mode = ai_provider_mode
        self.quota_cooldown_seconds = float(quota_cooldown_seconds)
        self.gemini_fallback_models = tuple(
            m.strip() for m in gemini_fallback_models if m and m.strip()
        )

    def _provider_sequence(self) -> list[str]:
        mode = (self.ai_provider_mode or "auto").strip().lower()
        if mode == "groq":
            return ["groq"]
        if mode == "gemini":
            return ["gemini"]
        seq: list[str] = []
        for p in (self.primary_provider, self.fallback_provider):
            if p in ("gemini", "groq") and p not in seq:
                seq.append(p)
        return seq or ["gemini", "groq"]

    def _invoke_provider(
        self,
        provider: str,
        *,
        api_key: str,
        api_key_slot: str,
        schema_name: str,
        response_schema: Type[BaseModel],
        system_prompt: str,
        user_payload: dict[str, Any],
        temperature: float,
        max_completion_tokens: int | None,
        model_override: str | None = None,
    ) -> AIInvocationResult[Any]:
        if provider == "gemini":
            if self.gemini_client is None:
                raise AIConfigurationError("Gemini client is not configured.")
            kwargs: dict[str, Any] = {
                "api_key": api_key,
                "api_key_slot": api_key_slot,
                "schema_name": schema_name,
                "response_schema": response_schema,
                "system_prompt": system_prompt,
                "user_payload": user_payload,
                "temperature": temperature,
                "max_completion_tokens": max_completion_tokens,
            }
            if model_override:
                kwargs["model_override"] = model_override
            return self.gemini_client.generate_structured(**kwargs)
        if self.groq_client is None:
            raise AIConfigurationError("Groq client is not configured.")
        return self.groq_client.generate_structured(
            api_key=api_key,
            api_key_slot=api_key_slot,
            schema_name=schema_name,
            response_schema=response_schema,
            system_prompt=system_prompt,
            user_payload=user_payload,
            temperature=temperature,
            max_completion_tokens=max_completion_tokens,
        )

    def _provider_model_name(self, provider: str) -> str:
        if provider == "gemini" and self.gemini_client is not None:
            return str(getattr(self.gemini_client, "model", "gemini") or "gemini")
        if provider == "groq" and self.groq_client is not None:
            return str(getattr(self.groq_client, "model", "groq") or "groq")
        return provider

    def _enrich_success_result(
        self,
        res: Any,
        *,
        provider: str,
        model_name: str,
        api_key_slot: str,
        fallback_used: bool,
        retry_count: int,
    ) -> Any:
        if is_dataclass(res) and isinstance(res, AIInvocationResult):
            return replace(
                res,
                provider=provider,
                model=res.model or model_name,
                api_key_slot=api_key_slot,
                fallback_used=fallback_used,
                attempts=max(1, retry_count + 1),
            )
        return res

    def _enrich_error(
        self,
        exc: AIError,
        *,
        provider: str,
        model_name: str,
        api_key_slot: str,
        fallback_used: bool,
        retry_count: int,
    ) -> AIError:
        exc.provider = provider
        exc.model = exc.model or model_name
        exc.api_key_slot = api_key_slot
        exc.fallback_used = fallback_used
        exc.retry_count = retry_count
        return exc

    def generate_structured(
        self,
        *,
        api_key: str = "",
        api_key_slot: str = "POOL",
        schema_name: str,
        response_schema: Type[BaseModel],
        system_prompt: str,
        user_payload: dict[str, Any],
        temperature: float = 0.2,
        max_completion_tokens: int | None = None,
    ) -> AIInvocationResult[Any]:
        """Try primary provider pool keys with cooldowns, then fall back to secondary provider."""
        last_error: AIError | None = None
        any_keys_configured = False
        attempts_meta: list[dict[str, Any]] = []
        self.last_attempts = attempts_meta
        retry_count = 0
        seq = self._provider_sequence()
        primary_provider = seq[0] if seq else "gemini"

        for provider in seq:
            pool = self.key_pools.get(provider)
            if pool is None or not pool.has_any_keys():
                continue
            any_keys_configured = True
            model_name = self._provider_model_name(provider)
            fallback_used = provider != primary_provider

            # Try at most total_keys keys in this provider pool (bounded)
            tried_keys: set[str] = set()
            stop_current_provider = False
            if provider == "groq" and api_key and api_key.strip():
                preferred = api_key.strip()
                tried_keys.add(preferred)
                try:
                    res = self._invoke_provider(
                        provider,
                        api_key=preferred,
                        api_key_slot=api_key_slot,
                        schema_name=schema_name,
                        response_schema=response_schema,
                        system_prompt=system_prompt,
                        user_payload=user_payload,
                        temperature=temperature,
                        max_completion_tokens=max_completion_tokens,
                    )
                    attempts_meta.append(
                        {
                            "provider": provider,
                            "model": model_name,
                            "api_key_slot": api_key_slot,
                            "status": "succeeded",
                            "error_category": None,
                            "http_status": 200,
                        }
                    )
                    return self._enrich_success_result(
                        res,
                        provider=provider,
                        model_name=model_name,
                        api_key_slot=api_key_slot,
                        fallback_used=fallback_used,
                        retry_count=retry_count,
                    )
                except AIAuthenticationError as exc:
                    pool.mark_permanent_failure(preferred)
                    last_error = self._enrich_error(
                        exc, provider=provider, model_name=model_name, api_key_slot=api_key_slot,
                        fallback_used=fallback_used, retry_count=retry_count,
                    )
                    retry_count += 1
                    attempts_meta.append(
                        {
                            "provider": provider,
                            "model": model_name,
                            "api_key_slot": api_key_slot,
                            "status": "failed",
                            "error_category": exc.error_category,
                            "http_status": getattr(exc, "status_code", None),
                        }
                    )
                except AIQuotaExceededError as exc:
                    pool.mark_cooldown(preferred, self.quota_cooldown_seconds)
                    last_error = self._enrich_error(
                        exc, provider=provider, model_name=model_name, api_key_slot=api_key_slot,
                        fallback_used=fallback_used, retry_count=retry_count,
                    )
                    retry_count += 1
                    attempts_meta.append(
                        {
                            "provider": provider,
                            "model": model_name,
                            "api_key_slot": api_key_slot,
                            "status": "failed",
                            "error_category": exc.error_category,
                            "http_status": getattr(exc, "status_code", None),
                        }
                    )
                except AIRateLimitError as exc:
                    pool.mark_cooldown(preferred, exc.retry_after_seconds or 15.0)
                    last_error = self._enrich_error(
                        exc, provider=provider, model_name=model_name, api_key_slot=api_key_slot,
                        fallback_used=fallback_used, retry_count=retry_count,
                    )
                    retry_count += 1
                    attempts_meta.append(
                        {
                            "provider": provider,
                            "model": model_name,
                            "api_key_slot": api_key_slot,
                            "status": "failed",
                            "error_category": exc.error_category,
                            "http_status": getattr(exc, "status_code", None),
                        }
                    )
                except AITimeoutError as exc:
                    pool.mark_cooldown(preferred, 5.0)
                    last_error = self._enrich_error(
                        exc, provider=provider, model_name=model_name, api_key_slot=api_key_slot,
                        fallback_used=fallback_used, retry_count=retry_count,
                    )
                    retry_count += 1
                    attempts_meta.append(
                        {
                            "provider": provider,
                            "model": model_name,
                            "api_key_slot": api_key_slot,
                            "status": "failed",
                            "error_category": exc.error_category,
                            "http_status": getattr(exc, "status_code", None),
                        }
                    )
                except AIModelUnavailableError as exc:
                    pool.mark_model_incompatible(preferred, model_name)
                    last_error = self._enrich_error(
                        exc, provider=provider, model_name=model_name, api_key_slot=api_key_slot,
                        fallback_used=fallback_used, retry_count=retry_count,
                    )
                    retry_count += 1
                    attempts_meta.append(
                        {
                            "provider": provider,
                            "model": model_name,
                            "api_key_slot": api_key_slot,
                            "status": "failed",
                            "error_category": exc.error_category,
                            "http_status": getattr(exc, "status_code", None),
                        }
                    )
                except AIProviderError as exc:
                    last_error = self._enrich_error(
                        exc, provider=provider, model_name=model_name, api_key_slot=api_key_slot,
                        fallback_used=fallback_used, retry_count=retry_count,
                    )
                    retry_count += 1
                    attempts_meta.append(
                        {
                            "provider": provider,
                            "model": model_name,
                            "api_key_slot": api_key_slot,
                            "status": "failed",
                            "error_category": exc.error_category,
                            "http_status": getattr(exc, "status_code", None),
                        }
                    )
                    if exc.retryable:
                        pool.mark_cooldown(preferred, 5.0)
                    else:
                        stop_current_provider = True
                except AITokenLimitError as exc:
                    last_error = self._enrich_error(
                        exc, provider=provider, model_name=model_name, api_key_slot=api_key_slot,
                        fallback_used=fallback_used, retry_count=retry_count,
                    )
                    retry_count += 1
                    attempts_meta.append(
                        {
                            "provider": provider,
                            "model": model_name,
                            "api_key_slot": api_key_slot,
                            "status": "failed",
                            "error_category": exc.error_category,
                            "http_status": getattr(exc, "status_code", None),
                        }
                    )
                    stop_current_provider = True
                except AIValidationError as exc:
                    last_error = self._enrich_error(
                        exc, provider=provider, model_name=model_name, api_key_slot=api_key_slot,
                        fallback_used=fallback_used, retry_count=retry_count,
                    )
                    retry_count += 1
                    attempts_meta.append(
                        {
                            "provider": provider,
                            "model": model_name,
                            "api_key_slot": api_key_slot,
                            "status": "failed",
                            "error_category": exc.error_category,
                            "http_status": getattr(exc, "status_code", None),
                        }
                    )
                    stop_current_provider = True

            if stop_current_provider:
                continue

            for _ in range(pool.total_keys):
                acquired = pool.acquire_key_with_model(model=model_name)
                if acquired is None:
                    break
                slot_name, key_val, assigned_slot_model = acquired
                if key_val in tried_keys:
                    continue
                tried_keys.add(key_val)
                try:
                    candidate_models: list[str] = []
                    if provider == "gemini":
                        assigned = assigned_slot_model or pool.get_assigned_model(key_val)
                        primary_m = assigned or model_name
                        candidate_models.append(primary_m)
                        for fb_m in self.gemini_fallback_models:
                            if fb_m not in candidate_models:
                                candidate_models.append(fb_m)
                    else:
                        candidate_models.append(model_name)

                    res = None
                    used_model = candidate_models[0]
                    for m_idx, cand_model in enumerate(candidate_models):
                        used_model = cand_model
                        try:
                            res = self._invoke_provider(
                                provider,
                                api_key=key_val,
                                api_key_slot=slot_name,
                                schema_name=schema_name,
                                response_schema=response_schema,
                                system_prompt=system_prompt,
                                user_payload=user_payload,
                                temperature=temperature,
                                max_completion_tokens=max_completion_tokens,
                                model_override=cand_model if provider == "gemini" else None,
                            )
                            if provider == "gemini" and m_idx > 0:
                                pool.assign_model(key_val, cand_model)
                            break
                        except AIModelUnavailableError as model_exc:
                            if m_idx == len(candidate_models) - 1:
                                raise
                            pool.mark_model_incompatible(key_val, cand_model)
                            last_error = self._enrich_error(
                                model_exc,
                                provider=provider,
                                model_name=cand_model,
                                api_key_slot=slot_name,
                                fallback_used=fallback_used,
                                retry_count=retry_count,
                            )
                            retry_count += 1
                            attempts_meta.append(
                                {
                                    "provider": provider,
                                    "model": cand_model,
                                    "api_key_slot": slot_name,
                                    "status": "failed",
                                    "error_category": model_exc.error_category,
                                    "http_status": getattr(model_exc, "status_code", None),
                                }
                            )

                    attempts_meta.append(
                        {
                            "provider": provider,
                            "model": used_model,
                            "api_key_slot": slot_name,
                            "status": "succeeded",
                            "error_category": None,
                            "http_status": 200,
                        }
                    )
                    return self._enrich_success_result(
                        res,
                        provider=provider,
                        model_name=used_model,
                        api_key_slot=slot_name,
                        fallback_used=fallback_used,
                        retry_count=retry_count,
                    )
                except AIAuthenticationError as exc:
                    pool.mark_permanent_failure(key_val)
                    last_error = self._enrich_error(
                        exc, provider=provider, model_name=model_name, api_key_slot=slot_name,
                        fallback_used=fallback_used, retry_count=retry_count,
                    )
                    retry_count += 1
                    attempts_meta.append(
                        {
                            "provider": provider,
                            "model": model_name,
                            "api_key_slot": slot_name,
                            "status": "failed",
                            "error_category": exc.error_category,
                            "http_status": getattr(exc, "status_code", None),
                        }
                    )
                    continue
                except AIQuotaExceededError as exc:
                    pool.mark_cooldown(key_val, self.quota_cooldown_seconds)
                    last_error = self._enrich_error(
                        exc, provider=provider, model_name=model_name, api_key_slot=slot_name,
                        fallback_used=fallback_used, retry_count=retry_count,
                    )
                    retry_count += 1
                    attempts_meta.append(
                        {
                            "provider": provider,
                            "model": model_name,
                            "api_key_slot": slot_name,
                            "status": "failed",
                            "error_category": exc.error_category,
                            "http_status": getattr(exc, "status_code", None),
                        }
                    )
                    continue
                except AIRateLimitError as exc:
                    pool.mark_cooldown(key_val, exc.retry_after_seconds or 15.0)
                    last_error = self._enrich_error(
                        exc, provider=provider, model_name=model_name, api_key_slot=slot_name,
                        fallback_used=fallback_used, retry_count=retry_count,
                    )
                    retry_count += 1
                    attempts_meta.append(
                        {
                            "provider": provider,
                            "model": model_name,
                            "api_key_slot": slot_name,
                            "status": "failed",
                            "error_category": exc.error_category,
                            "http_status": getattr(exc, "status_code", None),
                        }
                    )
                    continue
                except AITimeoutError as exc:
                    pool.mark_cooldown(key_val, 5.0)
                    last_error = self._enrich_error(
                        exc, provider=provider, model_name=model_name, api_key_slot=slot_name,
                        fallback_used=fallback_used, retry_count=retry_count,
                    )
                    retry_count += 1
                    attempts_meta.append(
                        {
                            "provider": provider,
                            "model": model_name,
                            "api_key_slot": slot_name,
                            "status": "failed",
                            "error_category": exc.error_category,
                            "http_status": getattr(exc, "status_code", None),
                        }
                    )
                    continue
                except AIModelUnavailableError as exc:
                    pool.mark_model_incompatible(key_val, model_name)
                    last_error = self._enrich_error(
                        exc, provider=provider, model_name=model_name, api_key_slot=slot_name,
                        fallback_used=fallback_used, retry_count=retry_count,
                    )
                    retry_count += 1
                    attempts_meta.append(
                        {
                            "provider": provider,
                            "model": model_name,
                            "api_key_slot": slot_name,
                            "status": "failed",
                            "error_category": exc.error_category,
                            "http_status": getattr(exc, "status_code", None),
                        }
                    )
                    continue
                except AIProviderError as exc:
                    last_error = self._enrich_error(
                        exc, provider=provider, model_name=model_name, api_key_slot=slot_name,
                        fallback_used=fallback_used, retry_count=retry_count,
                    )
                    retry_count += 1
                    attempts_meta.append(
                        {
                            "provider": provider,
                            "model": model_name,
                            "api_key_slot": slot_name,
                            "status": "failed",
                            "error_category": exc.error_category,
                            "http_status": getattr(exc, "status_code", None),
                        }
                    )
                    if exc.retryable:
                        pool.mark_cooldown(key_val, 5.0)
                        continue
                    # Non-retryable 400-level error: do not burn remaining keys for this provider;
                    # break so fallback provider (e.g. Groq) can still be attempted.
                    break
                except AITokenLimitError as exc:
                    last_error = self._enrich_error(
                        exc, provider=provider, model_name=model_name, api_key_slot=slot_name,
                        fallback_used=fallback_used, retry_count=retry_count,
                    )
                    retry_count += 1
                    attempts_meta.append(
                        {
                            "provider": provider,
                            "model": model_name,
                            "api_key_slot": slot_name,
                            "status": "failed",
                            "error_category": exc.error_category,
                            "http_status": getattr(exc, "status_code", None),
                        }
                    )
                    # Do not retry remaining keys on the same provider/model for the same request;
                    # allow bounded single fallback to the secondary provider.
                    break
                except AIValidationError as exc:
                    last_error = self._enrich_error(
                        exc, provider=provider, model_name=model_name, api_key_slot=slot_name,
                        fallback_used=fallback_used, retry_count=retry_count,
                    )
                    retry_count += 1
                    attempts_meta.append(
                        {
                            "provider": provider,
                            "model": model_name,
                            "api_key_slot": slot_name,
                            "status": "failed",
                            "error_category": exc.error_category,
                            "http_status": getattr(exc, "status_code", None),
                        }
                    )
                    # Do not burn remaining keys on the same provider; allow fallback provider.
                    break

        if not any_keys_configured:
            err = AIConfigurationError(
                "No Gemini or Groq API keys are configured.",
                user_message="AI planning credentials are not configured on the server.",
            )
            setattr(err, "provider_attempts", attempts_meta)
            raise err
        if last_error is not None:
            setattr(last_error, "provider_attempts", attempts_meta)
            raise last_error
        err = AIRateLimitError(
            "All configured AI provider keys are currently in cooldown.",
            user_message="All AI provider keys are temporarily rate-limited. Please try again shortly.",
        )
        setattr(err, "provider_attempts", attempts_meta)
        raise err
