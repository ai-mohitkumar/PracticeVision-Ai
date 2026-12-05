"""Background Celery application and scheduled maintenance tasks."""

from __future__ import annotations

from typing import Any

from practicevision.core.config import AppSettings, get_settings
from practicevision.database.repositories import PracticeRepository
from practicevision.database.session import (
    create_db_engine,
    create_session_factory,
    session_scope,
)


def create_celery_app(settings: AppSettings | None = None) -> Any:
    """Create and configure Celery app for retention cleanup and async maintenance."""
    from celery import Celery

    cfg = settings or get_settings()
    celery_app = Celery(
        "practicevision",
        broker=cfg.celery_broker_url,
        backend=cfg.celery_result_backend,
    )
    celery_app.conf.update(
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
        broker_connection_retry_on_startup=True,
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        task_soft_time_limit=120,
        task_time_limit=180,
        beat_schedule={
            "purge-expired-practice-sessions": {
                "task": "practicevision.backend.tasks.purge_expired_sessions",
                "schedule": 3600.0,
            }
        },
    )

    @celery_app.task(
        name="practicevision.backend.tasks.purge_expired_sessions",
        shared=False,
        autoretry_for=(Exception,),
        retry_backoff=True,
        retry_kwargs={"max_retries": 3},
    )
    def purge_expired_sessions() -> int:
        """Idempotently remove expired practice sessions (safe to retry on worker loss)."""
        engine = create_db_engine(
            cfg.database_url,
            pool_size=cfg.db_pool_size,
            max_overflow=cfg.db_max_overflow,
            pool_timeout=cfg.db_pool_timeout_seconds,
            pool_recycle=cfg.db_pool_recycle_seconds,
        )
        try:
            factory = create_session_factory(engine)
            with session_scope(factory) as db:
                return PracticeRepository(db).purge_expired_sessions()
        finally:
            engine.dispose()

    return celery_app


celery_app = create_celery_app()
