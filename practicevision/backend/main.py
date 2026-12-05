"""FastAPI application factory, exception handlers, CORS, and v1 router wiring."""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from practicevision import __version__
from practicevision.ai.provider import ProviderRegistry
from practicevision.backend.dependencies import build_container
from practicevision.backend.middleware.request_context import RequestContextMiddleware
from practicevision.backend.routers import (
    activation,
    admin_activations,
    admin_console,
    auth,
    health,
    ocr,
    practice,
    questions,
    sessions,
    usage,
    web,
)
from practicevision.core.config import AppSettings, get_settings
from practicevision.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ImageValidationError,
    NotFoundError,
    OCREngineError,
    PayloadTooLargeError,
    PracticeVisionError,
    ProviderError,
    QuestionParseError,
    RateLimitError,
)
from practicevision.core.logging import configure_logging, get_logger
from practicevision.database.models import Base
from practicevision.vision.ocr_engine import OCRPipeline

logger = get_logger("backend.main")


def _error_response(
    *,
    status_code: int,
    code: str,
    message: str,
    request: Request,
    details: dict[str, object] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    req_id = getattr(request.state, "request_id", None)
    return JSONResponse(
        status_code=status_code,
        headers=headers,
        content={
            "error": {
                "code": code,
                "message": message,
                "request_id": req_id,
                "details": details or {},
            }
        },
    )


def create_app(
    settings: AppSettings | None = None,
    *,
    provider_registry: ProviderRegistry | None = None,
    ocr_pipeline: OCRPipeline | None = None,
    init_schema: bool = False,
) -> FastAPI:
    """Create and configure the PracticeVision FastAPI backend application."""
    cfg = settings or get_settings()
    configure_logging(cfg.log_level, json_format=cfg.log_json, redact=cfg.redact_logs)
    container = build_container(
        cfg,
        provider_registry=provider_registry,
        ocr_pipeline=ocr_pipeline,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if init_schema:
            Base.metadata.create_all(bind=container.engine)
        logger.info("PracticeVision backend started (env=%s)", cfg.app_env)
        yield
        container.engine.dispose()

    fastapi_kwargs: dict[str, Any] = {
        "title": "PracticeVision AI API",
        "version": __version__,
        "description": (
            "Authorized practice assessment parsing, AI explanation, "
            "independent verification, and usage tracking API."
        ),
        "docs_url": None if cfg.app_env == "production" else "/docs",
        "redoc_url": None if cfg.app_env == "production" else "/redoc",
        "openapi_url": None if cfg.app_env == "production" else "/openapi.json",
        "lifespan": lifespan,
    }
    if "telemetry" in inspect.signature(FastAPI.__init__).parameters:
        fastapi_kwargs["telemetry"] = {"tracing": False, "metrics": False, "logs": False}

    application = FastAPI(**fastapi_kwargs)
    application.state.container = container

    # CORS configured strictly for explicit trusted origins
    application.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
    )
    application.add_middleware(
        RequestContextMiddleware,
        max_payload_bytes=cfg.max_json_payload_bytes,
        max_upload_bytes=cfg.max_upload_bytes,
        trusted_proxy_headers=cfg.trusted_proxy_headers,
        trusted_networks=cfg.trusted_proxy_networks,
    )

    @application.exception_handler(AuthenticationError)
    async def _auth_handler(request: Request, exc: AuthenticationError) -> JSONResponse:
        return _error_response(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code=exc.code,
            message=exc.message,
            request=request,
            details=exc.details,
            headers={"WWW-Authenticate": "Bearer"},
        )

    @application.exception_handler(AuthorizationError)
    async def _authz_handler(request: Request, exc: AuthorizationError) -> JSONResponse:
        return _error_response(
            status_code=status.HTTP_403_FORBIDDEN,
            code=exc.code,
            message=exc.message,
            request=request,
            details=exc.details,
        )

    @application.exception_handler(NotFoundError)
    async def _not_found_handler(request: Request, exc: NotFoundError) -> JSONResponse:
        return _error_response(
            status_code=status.HTTP_404_NOT_FOUND,
            code=exc.code,
            message=exc.message,
            request=request,
        )

    @application.exception_handler(RateLimitError)
    async def _rate_limit_handler(request: Request, exc: RateLimitError) -> JSONResponse:
        return _error_response(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            code=exc.code,
            message=exc.message,
            request=request,
            details=exc.details,
            headers={"Retry-After": str(exc.retry_after_seconds)},
        )

    @application.exception_handler(PayloadTooLargeError)
    async def _payload_handler(request: Request, exc: PayloadTooLargeError) -> JSONResponse:
        return _error_response(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            code=exc.code,
            message=exc.message,
            request=request,
        )

    @application.exception_handler(ImageValidationError)
    async def _image_validation_handler(
        request: Request,
        exc: ImageValidationError,
    ) -> JSONResponse:
        return _error_response(
            status_code=status.HTTP_400_BAD_REQUEST,
            code=exc.code,
            message=exc.message,
            request=request,
            details=exc.details,
        )

    @application.exception_handler(OCREngineError)
    async def _ocr_engine_handler(request: Request, exc: OCREngineError) -> JSONResponse:
        return _error_response(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code=exc.code,
            message=exc.message,
            request=request,
            details=exc.details,
        )

    @application.exception_handler(QuestionParseError)
    async def _parse_handler(request: Request, exc: QuestionParseError) -> JSONResponse:
        return _error_response(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code=exc.code,
            message=exc.message,
            request=request,
            details=exc.details,
        )

    @application.exception_handler(ProviderError)
    async def _provider_handler(request: Request, exc: ProviderError) -> JSONResponse:
        code_num = (
            status.HTTP_504_GATEWAY_TIMEOUT
            if "timed out" in exc.message.lower()
            else status.HTTP_502_BAD_GATEWAY
        )
        return _error_response(
            status_code=code_num,
            code=exc.code,
            message=exc.message,
            request=request,
        )

    @application.exception_handler(PracticeVisionError)
    async def _domain_handler(request: Request, exc: PracticeVisionError) -> JSONResponse:
        status_code_map = {
            "CONFLICT": status.HTTP_409_CONFLICT,
            "QUOTA_EXCEEDED": status.HTTP_429_TOO_MANY_REQUESTS,
            "SERVICE_UNAVAILABLE": status.HTTP_503_SERVICE_UNAVAILABLE,
        }
        status_code = status_code_map.get(exc.code, status.HTTP_400_BAD_REQUEST)
        return _error_response(
            status_code=status_code,
            code=exc.code,
            message=exc.message,
            request=request,
            details=exc.details,
        )

    @application.exception_handler(RequestValidationError)
    async def _validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        return _error_response(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="VALIDATION_ERROR",
            message="Request validation failed.",
            request=request,
            details={"errors": exc.errors()},
        )

    @application.exception_handler(Exception)
    async def _unhandled_handler(request: Request, _exc: Exception) -> JSONResponse:
        logger.exception("Unhandled backend exception")
        return _error_response(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            code="INTERNAL_SERVER_ERROR",
            message="An internal server error occurred.",
            request=request,
        )

    application.include_router(web.router)
    api_v1_prefix = "/api/v1"
    application.include_router(health.router, prefix=api_v1_prefix)
    application.include_router(auth.router, prefix=api_v1_prefix)
    application.include_router(ocr.router, prefix=api_v1_prefix)
    application.include_router(questions.router, prefix=api_v1_prefix)
    application.include_router(practice.router, prefix=api_v1_prefix)
    application.include_router(usage.router, prefix=api_v1_prefix)
    application.include_router(sessions.router, prefix=api_v1_prefix)
    application.include_router(activation.router, prefix=api_v1_prefix)
    application.include_router(admin_activations.router, prefix=api_v1_prefix)
    application.include_router(admin_console.router, prefix=api_v1_prefix)

    return application


app = create_app()
