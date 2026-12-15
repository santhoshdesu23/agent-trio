"""Thread-safe shared API key pools with per-key cooldowns and round-robin rotation."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from threading import Lock
from typing import Any, Callable, Mapping


DEFAULT_GEMINI_SLOT_MODELS: dict[str, str] = {
    "GEMINI_API_KEY": "gemini-2.5-flash",
    "GEMINI_API_KEY_1": "gemini-3.5-flash-lite",
    "GEMINI_API_KEY_2": "gemini-3.5-flash-lite",
    "GEMINI_API_KEY_3": "gemini-3.5-flash-lite",
}


@dataclass
class KeyState:
    key: str
    slot_name: str
    cooldown_until: float = 0.0
    permanently_disabled: bool = False
    incompatible_models: set[str] = field(default_factory=set)
    assigned_model: str | None = None


class ProviderKeyPool:
    """Manages a pool of API keys for a single AI provider (Gemini or Groq)."""

    def __init__(
        self,
        provider_name: str,
        entries: list[tuple[str, str]],
        *,
        clock_fn: Callable[[], float] | None = None,
        slot_models: Mapping[str, str] | None = None,
    ) -> None:
        self.provider_name = provider_name
        self._clock = clock_fn or time.monotonic
        self._lock = Lock()
        self._cursor = 0
        model_map = dict(slot_models or {})
        self._states: list[KeyState] = [
            KeyState(
                key=k,
                slot_name=slot,
                assigned_model=(model_map.get(slot) or "").strip() or None,
            )
            for slot, k in entries
            if k
        ]

    @property
    def total_keys(self) -> int:
        return len(self._states)

    def has_any_keys(self) -> bool:
        return len(self._states) > 0

    def acquire_key_with_model(
        self, *, model: str | None = None
    ) -> tuple[str, str, str | None] | None:
        """Return the next usable (slot_name, api_key, assigned_model) in round-robin order."""
        now = self._clock()
        normalized_model = (model or "").strip()
        with self._lock:
            n = len(self._states)
            if n == 0:
                return None
            for offset in range(n):
                idx = (self._cursor + offset) % n
                st = self._states[idx]
                effective_model = st.assigned_model or normalized_model
                if (
                    not st.permanently_disabled
                    and now >= st.cooldown_until
                    and (not effective_model or effective_model not in st.incompatible_models)
                ):
                    self._cursor = (idx + 1) % n
                    return st.slot_name, st.key, st.assigned_model
            return None

    def acquire_key(self, *, model: str | None = None) -> tuple[str, str] | None:
        """Return the next usable (slot_name, api_key) in round-robin order, or None."""
        acquired = self.acquire_key_with_model(model=model)
        if acquired is None:
            return None
        return acquired[0], acquired[1]

    def assign_model(self, api_key: str, model: str) -> None:
        normalized_model = (model or "").strip()
        if not normalized_model:
            return
        with self._lock:
            for st in self._states:
                if st.key == api_key:
                    st.assigned_model = normalized_model
                    break

    def get_assigned_model(self, api_key: str) -> str | None:
        with self._lock:
            for st in self._states:
                if st.key == api_key:
                    return st.assigned_model
        return None

    def mark_model_incompatible(self, api_key: str, model: str) -> None:
        normalized_model = (model or "").strip()
        if not normalized_model:
            return
        with self._lock:
            for st in self._states:
                if st.key == api_key:
                    st.incompatible_models.add(normalized_model)
                    break

    def mark_cooldown(self, api_key: str, cooldown_seconds: float = 15.0) -> None:
        now = self._clock()
        wait = max(1.0, min(86400.0, float(cooldown_seconds)))
        with self._lock:
            for st in self._states:
                if st.key == api_key:
                    st.cooldown_until = max(st.cooldown_until, now + wait)
                    break

    def mark_permanent_failure(self, api_key: str) -> None:
        with self._lock:
            for st in self._states:
                if st.key == api_key:
                    st.permanently_disabled = True
                    break

    def status_snapshot(self) -> dict[str, int]:
        now = self._clock()
        with self._lock:
            usable = sum(
                1 for s in self._states if not s.permanently_disabled and now >= s.cooldown_until
            )
            cooling = sum(
                1 for s in self._states if not s.permanently_disabled and now < s.cooldown_until
            )
            disabled = sum(1 for s in self._states if s.permanently_disabled)
        return {"total": len(self._states), "usable": usable, "cooling": cooling, "disabled": disabled}


def _collect_unique_keys(
    cfg: Mapping[str, Any],
    env_names: tuple[str, ...],
    *,
    max_keys: int = 3,
) -> list[tuple[str, str]]:
    seen: set[str] = set()
    entries: list[tuple[str, str]] = []
    for name in env_names:
        val = str(cfg.get(name) or "").strip()
        if val and val not in seen:
            seen.add(val)
            entries.append((name, val))
            if len(entries) >= max_keys:
                break
    return entries


def build_key_pools_from_config(
    cfg: Mapping[str, Any],
    *,
    clock_fn: Callable[[], float] | None = None,
) -> dict[str, ProviderKeyPool]:
    """Build shared Gemini (up to 4 keys with per-slot models) and Groq (up to 3 keys) pools."""
    gemini_entries = _collect_unique_keys(
        cfg,
        ("GEMINI_API_KEY", "GEMINI_API_KEY_1", "GEMINI_API_KEY_2", "GEMINI_API_KEY_3"),
        max_keys=4,
    )
    base_gemini_model = (
        str(cfg.get("GEMINI_MODEL") or DEFAULT_GEMINI_SLOT_MODELS["GEMINI_API_KEY"]).strip()
        or DEFAULT_GEMINI_SLOT_MODELS["GEMINI_API_KEY"]
    )
    gemini_slot_models = dict(DEFAULT_GEMINI_SLOT_MODELS)
    gemini_slot_models["GEMINI_API_KEY"] = base_gemini_model

    groq_entries = _collect_unique_keys(
        cfg,
        ("GROQ_API_KEY", "GROQ_API_KEY_1", "GROQ_API_KEY_2", "GROQ_API_KEY_3"),
        max_keys=3,
    )
    return {
        "gemini": ProviderKeyPool(
            "gemini",
            gemini_entries,
            clock_fn=clock_fn,
            slot_models=gemini_slot_models,
        ),
        "groq": ProviderKeyPool("groq", groq_entries, clock_fn=clock_fn),
    }
