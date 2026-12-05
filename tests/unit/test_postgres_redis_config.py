"""Tests for PostgreSQL engine pooling, Redis rate limiter recovery, and Celery tasks."""

from __future__ import annotations

import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from practicevision.backend.main import create_app
from practicevision.backend.services.rate_limiter import (
    RedisSlidingWindowRateLimiter,
    build_rate_limiter,
)
from practicevision.backend.tasks import celery_app as module_celery_app
from practicevision.backend.tasks import create_celery_app
from practicevision.core.config import AppSettings
from practicevision.core.exceptions import RateLimitError
from practicevision.database.session import create_db_engine


class _FakeRedisPipeline:
    def __init__(self, store: dict[str, dict[str, float]], fail_flag: dict[str, bool]) -> None:
        self._store = store
        self._fail_flag = fail_flag
        self._ops: list[tuple[str, tuple[Any, ...]]] = []

    def zremrangebyscore(self, key: str, min_score: float, max_score: float) -> _FakeRedisPipeline:
        self._ops.append(("zremrangebyscore", (key, min_score, max_score)))
        return self

    def zcard(self, key: str) -> _FakeRedisPipeline:
        self._ops.append(("zcard", (key,)))
        return self

    def zadd(self, key: str, mapping: dict[str, float]) -> _FakeRedisPipeline:
        self._ops.append(("zadd", (key, mapping)))
        return self

    def expire(self, key: str, ttl: int) -> _FakeRedisPipeline:
        self._ops.append(("expire", (key, ttl)))
        return self

    def execute(self) -> list[Any]:
        if self._fail_flag["down"]:
            raise ConnectionError("Redis connection lost")
        results: list[Any] = []
        for op, args in self._ops:
            if op == "zremrangebyscore":
                key, lo, hi = args
                zset = self._store.setdefault(key, {})
                removed = [m for m, s in zset.items() if lo <= s <= hi]
                for m in removed:
                    del zset[m]
                results.append(len(removed))
            elif op == "zcard":
                results.append(len(self._store.get(args[0], {})))
            elif op == "zadd":
                key, mapping = args
                self._store.setdefault(key, {}).update(mapping)
                results.append(len(mapping))
            elif op == "expire":
                results.append(True)
        return results


class _FakeRedisClient:
    def __init__(self) -> None:
        self.store: dict[str, dict[str, float]] = {}
        self.fail_flag = {"down": False}

    def ping(self) -> bool:
        if self.fail_flag["down"]:
            raise ConnectionError("Redis down")
        return True

    def pipeline(self, transaction: bool = True) -> _FakeRedisPipeline:
        return _FakeRedisPipeline(self.store, self.fail_flag)

    def zrem(self, key: str, member: str) -> int:
        return 1 if self.store.get(key, {}).pop(member, None) is not None else 0


def test_postgresql_engine_pool_configuration() -> None:
    pg_engine = create_db_engine(
        "postgresql+psycopg://user:pass@localhost:5432/practicevision",
        pool_size=7,
        max_overflow=14,
        pool_timeout=15,
        pool_recycle=900,
    )
    assert pg_engine.dialect.name == "postgresql"
    assert pg_engine.pool.size() == 7  # type: ignore[attr-defined]
    pg_engine.dispose()


def test_redis_rate_limiter_enforces_limits_falls_back_and_recovers() -> None:
    fake = _FakeRedisClient()
    limiter = RedisSlidingWindowRateLimiter(
        redis_url="redis://localhost:6379/0",
        max_requests=2,
        window_seconds=60,
        recovery_cooldown_seconds=0.05,
        redis_client=fake,
    )
    assert limiter.health_status() == "ok"

    limiter.check("user:1")
    limiter.check("user:1")
    with pytest.raises(RateLimitError):
        limiter.check("user:1")

    # Simulate Redis outage -> graceful fallback to local memory limiter
    fake.fail_flag["down"] = True
    assert limiter.health_status() == "degraded-fallback"
    limiter.check("user:2")
    assert limiter.backend_name == "memory-fallback"

    # Simulate Redis recovery after cooldown
    fake.fail_flag["down"] = False
    time.sleep(0.06)
    assert limiter.ping() is True
    assert limiter.backend_name == "redis"
    assert limiter.health_status() == "ok"


def test_ready_endpoint_fails_when_redis_required_and_unreachable(tmp_path) -> None:
    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'ready.db').as_posix()}",
        redis_url="redis://127.0.0.1:63999/0",
        rate_limit_backend="redis",
    )
    app = create_app(settings, init_schema=True)
    with TestClient(app) as client:
        resp = client.get("/api/v1/ready")
        assert resp.status_code == 503


def test_celery_app_and_rate_limiter_factory(tmp_path) -> None:
    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'celery.db').as_posix()}",
        rate_limit_backend="memory",
    )
    limiter = build_rate_limiter(settings)
    assert limiter.backend_name == "memory"

    celery_app = create_celery_app(settings)
    task = celery_app.tasks["practicevision.backend.tasks.purge_expired_sessions"]
    assert celery_app.conf.task_acks_late is True
    assert celery_app.conf.task_reject_on_worker_lost is True
    assert celery_app.conf.task_soft_time_limit == 120
    assert task.max_retries == 3
    assert "practicevision.backend.tasks.purge_expired_sessions" in module_celery_app.tasks
