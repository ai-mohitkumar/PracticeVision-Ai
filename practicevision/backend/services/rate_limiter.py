"""In-memory and Redis-backed sliding-window rate limiters with connection recovery."""

from __future__ import annotations

import threading
import time
import uuid
from abc import ABC, abstractmethod
from collections import defaultdict, deque
from typing import Any

from practicevision.core.config import AppSettings
from practicevision.core.exceptions import RateLimitError
from practicevision.core.logging import get_logger

logger = get_logger("backend.rate_limiter")


class BaseRateLimiter(ABC):
    """Abstract rate limiter interface."""

    @property
    @abstractmethod
    def backend_name(self) -> str:
        """Identifier of the active limiter backend."""

    @abstractmethod
    def check(self, key: str) -> None:
        """Record a request for key or raise RateLimitError."""

    @abstractmethod
    def health_status(self) -> str:
        """Report current rate limiter backend health ('ok', 'degraded-fallback', 'memory')."""


class SlidingWindowRateLimiter(BaseRateLimiter):
    """Thread-safe in-memory sliding-window rate limiter keyed by client/user."""

    def __init__(self, *, max_requests: int = 60, window_seconds: int = 60) -> None:
        self._max_requests = max(1, max_requests)
        self._window_seconds = max(1, window_seconds)
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    @property
    def backend_name(self) -> str:
        return "memory"

    @property
    def max_requests(self) -> int:
        return self._max_requests

    def health_status(self) -> str:
        return "memory"

    def check(self, key: str) -> None:
        """Record a request for key or raise RateLimitError if quota is exhausted."""
        now = time.monotonic()
        cutoff = now - self._window_seconds
        with self._lock:
            bucket = self._buckets[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self._max_requests:
                oldest = bucket[0]
                retry_after = max(1, int(self._window_seconds - (now - oldest)))
                raise RateLimitError(
                    f"Rate limit of {self._max_requests} requests per "
                    f"{self._window_seconds}s exceeded.",
                    retry_after_seconds=retry_after,
                    details={"limit": self._max_requests, "window_seconds": self._window_seconds},
                )
            bucket.append(now)

    def reset(self) -> None:
        """Clear all tracked rate-limit buckets."""
        with self._lock:
            self._buckets.clear()


class RedisSlidingWindowRateLimiter(BaseRateLimiter):
    """Distributed Redis sliding-window limiter with automatic recovery and local fallback."""

    def __init__(
        self,
        *,
        redis_url: str,
        max_requests: int = 60,
        window_seconds: int = 60,
        recovery_cooldown_seconds: float = 15.0,
        require_redis: bool = False,
        redis_client: Any | None = None,
    ) -> None:
        self._redis_url = redis_url
        self._max_requests = max(1, max_requests)
        self._window_seconds = max(1, window_seconds)
        self._recovery_cooldown = recovery_cooldown_seconds
        self._require_redis = require_redis
        self._fallback = SlidingWindowRateLimiter(
            max_requests=self._max_requests,
            window_seconds=self._window_seconds,
        )
        self._client = redis_client
        self._degraded_until: float = 0.0
        self._lock = threading.Lock()

    def _get_client(self) -> Any:
        if self._client is None:
            import redis

            self._client = redis.Redis.from_url(
                self._redis_url,
                decode_responses=True,
                socket_connect_timeout=1.0,
                socket_timeout=1.0,
                retry_on_timeout=True,
            )
        return self._client

    @property
    def backend_name(self) -> str:
        if time.monotonic() < self._degraded_until:
            return "memory-fallback"
        return "redis"

    def ping(self) -> bool:
        """Test live Redis connectivity and clear degraded state on success."""
        try:
            client = self._get_client()
            ok = bool(client.ping())
            if ok:
                with self._lock:
                    self._degraded_until = 0.0
            return ok
        except Exception:
            return False

    def health_status(self) -> str:
        if self.ping():
            return "ok"
        with self._lock:
            self._degraded_until = time.monotonic() + self._recovery_cooldown
        return "unavailable" if self._require_redis else "degraded-fallback"

    def check(self, key: str) -> None:
        """Enforce rate limit via Redis sorted set, recovering automatically after outages."""
        now_mono = time.monotonic()
        with self._lock:
            in_cooldown = now_mono < self._degraded_until

        if in_cooldown:
            if self._require_redis:
                raise RateLimitError(
                    "Distributed rate-limit store is temporarily unavailable.",
                    retry_after_seconds=5,
                )
            self._fallback.check(key)
            return

        now_ms = int(time.time() * 1000)
        window_ms = self._window_seconds * 1000
        cutoff_ms = now_ms - window_ms
        redis_key = f"pv:ratelimit:{key}"
        member = f"{now_ms}:{uuid.uuid4().hex[:8]}"

        try:
            client = self._get_client()
            pipe = client.pipeline(transaction=True)
            pipe.zremrangebyscore(redis_key, 0, cutoff_ms)
            pipe.zcard(redis_key)
            pipe.zadd(redis_key, {member: now_ms})
            pipe.expire(redis_key, self._window_seconds + 5)
            _, existing_count, _, _ = pipe.execute()

            if int(existing_count) >= self._max_requests:
                # Undo optimistic insert so rejected hits don't consume extra quota
                client.zrem(redis_key, member)
                raise RateLimitError(
                    f"Rate limit of {self._max_requests} requests per "
                    f"{self._window_seconds}s exceeded.",
                    retry_after_seconds=self._window_seconds,
                    details={"limit": self._max_requests, "window_seconds": self._window_seconds},
                )
        except RateLimitError:
            raise
        except Exception as exc:
            with self._lock:
                self._degraded_until = time.monotonic() + self._recovery_cooldown
            logger.warning(
                "Redis rate limiter unavailable (%s); using local fallback for %.0fs.",
                type(exc).__name__,
                self._recovery_cooldown,
            )
            if self._require_redis:
                raise RateLimitError(
                    "Distributed rate-limit store is unavailable.",
                    retry_after_seconds=5,
                ) from exc
            self._fallback.check(key)


def build_rate_limiter(settings: AppSettings) -> BaseRateLimiter:
    """Construct the appropriate rate limiter from AppSettings."""
    if settings.rate_limit_backend == "memory":
        return SlidingWindowRateLimiter(
            max_requests=settings.rate_limit_requests_per_minute,
            window_seconds=60,
        )

    require_redis = settings.rate_limit_backend == "redis"
    try:
        import redis  # noqa: F401
    except ImportError:
        if require_redis:
            raise
        logger.warning("redis package not installed; using in-memory rate limiter.")
        return SlidingWindowRateLimiter(
            max_requests=settings.rate_limit_requests_per_minute,
            window_seconds=60,
        )

    return RedisSlidingWindowRateLimiter(
        redis_url=settings.redis_url,
        max_requests=settings.rate_limit_requests_per_minute,
        window_seconds=60,
        require_redis=require_redis,
    )
