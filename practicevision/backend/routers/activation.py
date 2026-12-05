"""Client device activation, validation, refresh, and deactivation endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from practicevision.backend.dependencies import (
    AppContainer,
    enforce_public_rate_limit,
    get_container,
    get_current_user,
    get_db,
)
from practicevision.backend.middleware.request_context import resolve_client_ip
from practicevision.backend.models.schemas import (
    ActivateClientRequest,
    ActivationSessionResponse,
    AdminLicenseSummary,
    DeactivateResponse,
    RefreshActivationRequest,
    ValidateActivationRequest,
)
from practicevision.database.models import User
from practicevision.database.repositories import ActivationRepository

router = APIRouter(prefix="/activation", tags=["Activation"])


def _rate_limit_activation(request: Request, container: AppContainer, suffix: str = "") -> None:
    client_host = resolve_client_ip(
        request,
        trusted_proxy_headers=container.settings.trusted_proxy_headers,
        trusted_networks=container.settings.trusted_proxy_networks,
    )
    container.rate_limiter.check(f"act:{client_host}:{suffix}")


@router.post(
    "/activate",
    response_model=ActivationSessionResponse,
    summary="Activate desktop client with an activation key bound to device_id",
)
def activate_client(
    body: ActivateClientRequest,
    request: Request,
    _: None = Depends(enforce_public_rate_limit),
    container: AppContainer = Depends(get_container),
    db: Session = Depends(get_db),
) -> ActivationSessionResponse:
    _rate_limit_activation(request, container, body.device_id[:12])
    payload = container.activation_service.activate_device(
        db,
        activation_key=body.activation_key,
        device_id=body.device_id,
        device_label=body.device_label,
    )
    return ActivationSessionResponse.model_validate(payload)


@router.post(
    "/redeem",
    response_model=ActivationSessionResponse,
    summary="Redeem an activation key and bind the current device (alias for /activate)",
)
def redeem_activation(
    body: ActivateClientRequest,
    request: Request,
    _: None = Depends(enforce_public_rate_limit),
    container: AppContainer = Depends(get_container),
    db: Session = Depends(get_db),
) -> ActivationSessionResponse:
    _rate_limit_activation(request, container, body.device_id[:12])
    payload = container.activation_service.activate_device(
        db,
        activation_key=body.activation_key,
        device_id=body.device_id,
        device_label=body.device_label,
    )
    return ActivationSessionResponse.model_validate(payload)


@router.get(
    "/my-licenses",
    response_model=list[AdminLicenseSummary],
    summary="List non-secret activation licenses assigned to the authenticated user",
)
def list_my_licenses(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[AdminLicenseSummary]:
    repo = ActivationRepository(db)
    rows = repo.list_licenses_for_user(current_user.username)
    return [
        AdminLicenseSummary(
            id=row.id,
            key_prefix=row.key_prefix,
            label=row.label,
            status=row.status,
            max_devices=row.max_devices,
            active_device_count=len(repo.list_active_devices(row.id)),
            assigned_username=row.assigned_username,
            notes=row.notes,
            last_validated_at=row.last_validated_at,
            expires_at=row.expires_at,
            revoked_at=row.revoked_at,
            created_at=row.created_at,
        )
        for row in rows
    ]


@router.post(
    "/validate",
    response_model=ActivationSessionResponse,
    summary="Verify a stored activation token against live license & device state",
)
def validate_activation(
    body: ValidateActivationRequest,
    request: Request,
    _: None = Depends(enforce_public_rate_limit),
    container: AppContainer = Depends(get_container),
    db: Session = Depends(get_db),
) -> ActivationSessionResponse:
    _rate_limit_activation(request, container, body.device_id[:12])
    payload = container.activation_service.validate_session(
        db,
        activation_token=body.activation_token,
        device_id=body.device_id,
    )
    return ActivationSessionResponse.model_validate(payload)


@router.post(
    "/refresh",
    response_model=ActivationSessionResponse,
    summary="Exchange an activation refresh token for a fresh activation session token",
)
def refresh_activation(
    body: RefreshActivationRequest,
    request: Request,
    _: None = Depends(enforce_public_rate_limit),
    container: AppContainer = Depends(get_container),
    db: Session = Depends(get_db),
) -> ActivationSessionResponse:
    _rate_limit_activation(request, container, body.device_id[:12])
    payload = container.activation_service.refresh_session(
        db,
        refresh_token=body.refresh_token,
        device_id=body.device_id,
    )
    return ActivationSessionResponse.model_validate(payload)


@router.post(
    "/deactivate",
    response_model=DeactivateResponse,
    summary="Deactivate and unbind the current device activation slot",
)
def deactivate_activation(
    body: ValidateActivationRequest,
    request: Request,
    _: None = Depends(enforce_public_rate_limit),
    container: AppContainer = Depends(get_container),
    db: Session = Depends(get_db),
) -> DeactivateResponse:
    _rate_limit_activation(request, container, body.device_id[:12])
    payload = container.activation_service.deactivate_device(
        db,
        activation_token=body.activation_token,
        device_id=body.device_id,
    )
    return DeactivateResponse.model_validate(payload)
