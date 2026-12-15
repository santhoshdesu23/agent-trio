"""Thread-safe sliding-window rate limiter for authentication attempts."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from threading import Lock


class LoginRateLimiter:
    """In-memory sliding-window rate limiter for single-instance protection.

    Multi-worker deployments should back this with Redis when REDIS_URL is configured.
    """

    def __init__(self) -> None:
        self._attempts: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def _prune(self, key: str, now: float, window_seconds: int) -> deque[float]:
        bucket = self._attempts[key]
        cutoff = now - window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        return bucket

    def is_limited(
        self,
        key: str,
        *,
        max_attempts: int,
        window_seconds: int,
    ) -> tuple[bool, int]:
        """Check whether key is currently rate-limited and return retry-after seconds."""
        now = time.monotonic()
        with self._lock:
            bucket = self._prune(key, now, window_seconds)
            if len(bucket) >= max_attempts:
                retry_after = max(1, int(window_seconds - (now - bucket[0])) + 1)
                return True, retry_after
            return False, 0

    def record_failure(
        self,
        key: str,
        *,
        window_seconds: int,
    ) -> None:
        """Record a failed login attempt for key."""
        now = time.monotonic()
        with self._lock:
            bucket = self._prune(key, now, window_seconds)
            bucket.append(now)

    def clear(self, key: str) -> None:
        """Clear recorded failures after successful authentication."""
        with self._lock:
            self._attempts.pop(key, None)

    def reset_all(self) -> None:
        """Clear all rate-limit state (intended for isolated test suites)."""
        with self._lock:
            self._attempts.clear()


login_rate_limiter = LoginRateLimiter()
assistant_rate_limiter = LoginRateLimiter()
