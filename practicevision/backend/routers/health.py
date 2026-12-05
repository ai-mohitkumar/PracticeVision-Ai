"""Liveness and readiness endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text

from practicevision import __version__
from practicevision.backend.dependencies import AppContainer, get_container
from practicevision.backend.models.schemas import HealthResponse, ReadinessResponse
from practicevision.core.logging import get_logger

logger = get_logger("backend.health")
router = APIRouter(tags=["Health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Service liveness check",
)
def health(container: AppContainer = Depends(get_container)) -> HealthResponse:
    return HealthResponse(
        status="ok",
        app_name=container.settings.app_name,
        version=__version__,
        configured_providers=container.provider_registry.configured_providers(),
    )


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    summary="Service readiness check verifying database connectivity",
)
def ready(
    container: AppContainer = Depends(get_container),
) -> ReadinessResponse:
    db = None
    try:
        db = container.session_factory()
        db.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database readiness check failed.",
        ) from exc
    finally:
        if db is not None:
            try:
                db.close()
            except Exception as close_exc:
                logger.warning("Ignoring readiness DB session close error: %s", close_exc)

    redis_status = container.rate_limiter.health_status()
    redis_required = container.settings.rate_limit_backend == "redis" or (
        container.settings.app_env in ("staging", "production")
        and container.settings.rate_limit_backend != "memory"
    )
    if redis_required and redis_status != "ok":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Redis readiness check failed.",
        )

    return ReadinessResponse(
        status="ready",
        database="ok",
        redis=redis_status,
        rate_limiter_backend=container.rate_limiter.backend_name,
        configured_providers=container.provider_registry.configured_providers(),
    )
