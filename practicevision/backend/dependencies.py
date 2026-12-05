"""FastAPI dependency injection helpers for database, auth, rate limiting, and AI services."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from practicevision.ai.explanation import ExplanationService
from practicevision.ai.factory import build_provider_registry
from practicevision.ai.provider import ProviderRegistry
from practicevision.ai.verification import VerificationService
from practicevision.backend.middleware.request_context import resolve_client_ip
from practicevision.backend.services.activation_service import ActivationService
from practicevision.backend.services.auth_service import AuthService
from practicevision.backend.services.rate_limiter import BaseRateLimiter, build_rate_limiter
from practicevision.core.config import AppSettings
from practicevision.core.exceptions import AuthenticationError, AuthorizationError
from practicevision.database.models import User
from practicevision.database.repositories import ActivationRepository, UserRepository
from practicevision.database.session import create_db_engine, create_session_factory
from practicevision.vision.ocr_engine import (
    BaseOCREngine,
    OCRPipeline,
    PaddleOCREngine,
    TesseractOCREngine,
)

_bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(slots=True)
class AppContainer:
    """Application-scoped dependency container stored on app.state."""

    settings: AppSettings
    engine: Engine
    session_factory: sessionmaker[Session]
    auth_service: AuthService
    activation_service: ActivationService
    rate_limiter: BaseRateLimiter
    provider_registry: ProviderRegistry
    explanation_service: ExplanationService
    verification_service: VerificationService
    ocr_pipeline: OCRPipeline


def build_container(
    settings: AppSettings,
    *,
    provider_registry: ProviderRegistry | None = None,
    ocr_pipeline: OCRPipeline | None = None,
) -> AppContainer:
    """Construct the application dependency container without loading heavy local models."""
    engine = create_db_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout_seconds,
        pool_recycle=settings.db_pool_recycle_seconds,
    )
    session_factory = create_session_factory(engine)
    auth_service = AuthService(settings)
    activation_service = ActivationService(auth_service)
    rate_limiter = build_rate_limiter(settings)
    registry = provider_registry or build_provider_registry(settings)
    explanation_service = ExplanationService(
        registry,
        ocr_confidence_threshold=settings.ocr_confidence_threshold,
        ai_abstention_threshold=settings.ai_confidence_abstention_threshold,
    )
    verification_service = VerificationService(registry)
    if ocr_pipeline is None:
        engines: list[BaseOCREngine] = [PaddleOCREngine()]
        if settings.ocr_enable_tesseract_fallback:
            engines.append(TesseractOCREngine(tesseract_cmd=settings.tesseract_cmd))
        ocr_pipeline = OCRPipeline(
            engines=engines,
            confidence_threshold=settings.ocr_confidence_threshold,
            max_upload_bytes=settings.max_upload_bytes,
        )
    return AppContainer(
        settings=settings,
        engine=engine,
        session_factory=session_factory,
        auth_service=auth_service,
        activation_service=activation_service,
        rate_limiter=rate_limiter,
        provider_registry=registry,
        explanation_service=explanation_service,
        verification_service=verification_service,
        ocr_pipeline=ocr_pipeline,
    )


def get_container(request: Request) -> AppContainer:
    """Retrieve AppContainer from FastAPI app.state."""
    container: AppContainer = request.app.state.container
    return container


def get_db(container: AppContainer = Depends(get_container)) -> Iterator[Session]:
    """Yield a transactional SQLAlchemy session per request."""
    session = container.session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    container: AppContainer = Depends(get_container),
    db: Session = Depends(get_db),
) -> User:
    """Authenticate Bearer JWT token, enforce rate limit, and return active User."""
    if credentials is None or not credentials.credentials:
        client_host = resolve_client_ip(
            request,
            trusted_proxy_headers=container.settings.trusted_proxy_headers,
            trusted_networks=container.settings.trusted_proxy_networks,
        )
        container.rate_limiter.check(f"anon:{client_host}")
        raise AuthenticationError(
            "Authentication credentials were not provided.",
            details={"reason": "missing"},
        )

    claims = container.auth_service.decode_access_token(credentials.credentials)
    container.rate_limiter.check(f"user:{claims.sub}")

    user = UserRepository(db).get_by_id(claims.sub)
    if user is None:
        raise AuthenticationError("Authenticated user account no longer exists.")
    if not user.is_active:
        raise AuthorizationError("User account is disabled.")
    return user


def enforce_public_rate_limit(
    request: Request,
    container: AppContainer = Depends(get_container),
) -> None:
    """Rate-limit unauthenticated auth/health probes by resolved client IP."""
    client_host = resolve_client_ip(
        request,
        trusted_proxy_headers=container.settings.trusted_proxy_headers,
        trusted_networks=container.settings.trusted_proxy_networks,
    )
    container.rate_limiter.check(f"ip:{client_host}")


def require_admin_user(
    request: Request,
    current_user: User = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> User:
    """Ensure the authenticated user carries the 'admin' role and audit denied attempts."""
    if current_user.role.lower() != "admin":
        audit_session = container.session_factory()
        try:
            ActivationRepository(audit_session).record_audit_event(
                event_type="admin_auth_denied",
                actor_user_id=current_user.id,
                target_id=request.url.path,
                result="denied",
                detail={"method": request.method, "path": request.url.path},
            )
            audit_session.commit()
        except Exception:  # pragma: no cover - defensive audit isolation
            audit_session.rollback()
        finally:
            audit_session.close()
        raise AuthorizationError("Administrator privileges required for activation management.")
    return current_user
