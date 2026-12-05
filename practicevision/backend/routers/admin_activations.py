"""Administrator-only endpoints for creating, managing, and auditing activation licenses."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from practicevision.backend.dependencies import (
    AppContainer,
    get_container,
    get_db,
    require_admin_user,
)
from practicevision.backend.models.schemas import (
    AdminAuditEventSummary,
    AdminDeviceLimitRequest,
    AdminDeviceSummary,
    AdminIssueLicenseRequest,
    AdminIssueLicenseResponse,
    AdminLicenseDetailResponse,
    AdminLicenseSummary,
    AdminRenewLicenseRequest,
    AdminRevokeLicenseRequest,
)
from practicevision.core.exceptions import NotFoundError
from practicevision.database.models import (
    ActivationAuditEvent,
    ActivationDevice,
    ActivationLicense,
    User,
)
from practicevision.database.repositories import ActivationRepository

router = APIRouter(prefix="/admin/activations", tags=["Admin Activations"])


def _to_license_summary(repo: ActivationRepository, row: ActivationLicense) -> AdminLicenseSummary:
    active_count = len(repo.list_active_devices(row.id))
    return AdminLicenseSummary(
        id=row.id,
        key_prefix=row.key_prefix,
        label=row.label,
        status=row.status,
        max_devices=row.max_devices,
        active_device_count=active_count,
        assigned_username=row.assigned_username,
        notes=row.notes,
        last_validated_at=row.last_validated_at,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
        created_at=row.created_at,
    )


def _to_device_summary(dev: ActivationDevice) -> AdminDeviceSummary:
    return AdminDeviceSummary(
        id=dev.id,
        device_id=dev.device_id,
        device_label=dev.device_label,
        status=dev.status,
        last_seen_at=dev.last_seen_at,
        created_at=dev.created_at,
    )


def _to_audit_summary(evt: ActivationAuditEvent) -> AdminAuditEventSummary:
    return AdminAuditEventSummary(
        id=evt.id,
        license_id=evt.license_id,
        actor_user_id=evt.actor_user_id,
        device_id=evt.device_id,
        target_id=evt.target_id,
        event_type=evt.event_type,
        result=evt.result,
        detail=dict(evt.detail_json),
        created_at=evt.created_at,
    )


@router.post(
    "",
    response_model=AdminIssueLicenseResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Issue a new activation license (plaintext key shown once)",
)
def issue_activation_license(
    body: AdminIssueLicenseRequest,
    admin_user: User = Depends(require_admin_user),
    container: AppContainer = Depends(get_container),
    db: Session = Depends(get_db),
) -> AdminIssueLicenseResponse:
    row, raw_key = container.activation_service.issue_license(
        db,
        label=body.label,
        max_devices=body.max_devices,
        expires_in_days=body.expires_in_days,
        issued_by_user_id=admin_user.id,
        assigned_username=body.assigned_username,
        status=body.status,
        notes=body.notes,
        expires_at=body.expires_at,
    )
    repo = ActivationRepository(db)
    return AdminIssueLicenseResponse(
        license=_to_license_summary(repo, row),
        activation_key=raw_key,
    )


@router.get(
    "",
    response_model=list[AdminLicenseSummary],
    summary="List activation licenses (non-secret metadata only)",
)
def list_activation_licenses(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=500),
    _admin: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
) -> list[AdminLicenseSummary]:
    repo = ActivationRepository(db)
    rows = repo.list_licenses(status=status_filter, limit=limit)
    return [_to_license_summary(repo, row) for row in rows]


@router.get(
    "/audit-events",
    response_model=list[AdminAuditEventSummary],
    summary="List activation audit events across all licenses",
)
def list_activation_audit_events(
    license_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    _admin: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
) -> list[AdminAuditEventSummary]:
    repo = ActivationRepository(db)
    events = repo.list_audit_events(license_id=license_id, limit=limit)
    return [_to_audit_summary(evt) for evt in events]


@router.get(
    "/{license_id}",
    response_model=AdminLicenseDetailResponse,
    summary="Get license status, bound devices, and recent audit events",
)
def get_activation_license_detail(
    license_id: str,
    _admin: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
) -> AdminLicenseDetailResponse:
    repo = ActivationRepository(db)
    row = repo.get_license(license_id)
    if row is None:
        raise NotFoundError(f"Activation license '{license_id}' not found.")
    devices = repo.list_devices(license_id)
    events = repo.list_audit_events(license_id=license_id, limit=50)
    return AdminLicenseDetailResponse(
        license=_to_license_summary(repo, row),
        devices=[_to_device_summary(d) for d in devices],
        audit_events=[_to_audit_summary(e) for e in events],
    )


@router.post(
    "/{license_id}/revoke",
    response_model=AdminLicenseSummary,
    summary="Revoke an activation license immediately",
)
def revoke_activation_license(
    license_id: str,
    body: AdminRevokeLicenseRequest | None = None,
    admin_user: User = Depends(require_admin_user),
    container: AppContainer = Depends(get_container),
    db: Session = Depends(get_db),
) -> AdminLicenseSummary:
    reason = body.reason if body else "Revoked by administrator"
    row = container.activation_service.revoke_license(
        db,
        license_id=license_id,
        actor_user_id=admin_user.id,
        reason=reason,
    )
    return _to_license_summary(ActivationRepository(db), row)


@router.post(
    "/{license_id}/renew",
    response_model=AdminLicenseSummary,
    summary="Renew or extend an activation license expiration and optional device limit",
)
def renew_activation_license(
    license_id: str,
    body: AdminRenewLicenseRequest,
    admin_user: User = Depends(require_admin_user),
    container: AppContainer = Depends(get_container),
    db: Session = Depends(get_db),
) -> AdminLicenseSummary:
    row = container.activation_service.renew_license(
        db,
        license_id=license_id,
        actor_user_id=admin_user.id,
        expires_in_days=body.expires_in_days,
        max_devices=body.max_devices,
    )
    return _to_license_summary(ActivationRepository(db), row)


@router.patch(
    "/{license_id}/device-limit",
    response_model=AdminLicenseSummary,
    summary="Update permitted max_devices for an activation license",
)
def update_activation_device_limit(
    license_id: str,
    body: AdminDeviceLimitRequest,
    admin_user: User = Depends(require_admin_user),
    container: AppContainer = Depends(get_container),
    db: Session = Depends(get_db),
) -> AdminLicenseSummary:
    row = container.activation_service.update_device_limit(
        db,
        license_id=license_id,
        actor_user_id=admin_user.id,
        max_devices=body.max_devices,
    )
    return _to_license_summary(ActivationRepository(db), row)


@router.post(
    "/{license_id}/devices/{device_id}/revoke",
    response_model=AdminLicenseDetailResponse,
    summary="Revoke a specific device binding on an activation license",
)
def revoke_activation_device(
    license_id: str,
    device_id: str,
    admin_user: User = Depends(require_admin_user),
    container: AppContainer = Depends(get_container),
    db: Session = Depends(get_db),
) -> AdminLicenseDetailResponse:
    container.activation_service.admin_revoke_device(
        db,
        license_id=license_id,
        device_id=device_id,
        actor_user_id=admin_user.id,
    )
    repo = ActivationRepository(db)
    row = repo.get_license(license_id)
    if row is None:  # pragma: no cover
        raise NotFoundError(f"Activation license '{license_id}' not found.")
    return AdminLicenseDetailResponse(
        license=_to_license_summary(repo, row),
        devices=[_to_device_summary(d) for d in repo.list_devices(license_id)],
        audit_events=[_to_audit_summary(e) for e in repo.list_audit_events(license_id=license_id)],
    )
