"""Administrator-only SaaS console routes for platform overview, users, licenses, and audit."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from practicevision.backend.dependencies import (
    AppContainer,
    get_container,
    get_db,
    require_admin_user,
)
from practicevision.backend.models.schemas import (
    AdminAuditPageResponse,
    AdminDeviceLimitRequest,
    AdminIssueLicenseRequest,
    AdminIssueLicenseResponse,
    AdminLicenseDetailResponse,
    AdminLicensesPageResponse,
    AdminLicenseSummary,
    AdminOverviewResponse,
    AdminRenewLicenseRequest,
    AdminRevokeLicenseRequest,
    AdminUserDetailResponse,
    AdminUsersPageResponse,
    AdminUserSummary,
    DailyActivityPoint,
    ModelUsageBreakdown,
    ProviderUsageBreakdown,
)
from practicevision.backend.routers.admin_activations import (
    _to_audit_summary,
    _to_device_summary,
    _to_license_summary,
)
from practicevision.core.exceptions import NotFoundError, PracticeVisionError
from practicevision.database.models import User
from practicevision.database.repositories import (
    ActivationRepository,
    PracticeRepository,
    UserRepository,
)

router = APIRouter(prefix="/admin", tags=["Admin Console"])


def _build_user_summary(
    user: User,
    act_repo: ActivationRepository,
    usage_by_user: dict[str, dict[str, Any]],
) -> AdminUserSummary:
    assigned = act_repo.list_licenses_for_user(user.username)
    active_devices = sum(len(act_repo.list_active_devices(lic.id)) for lic in assigned)
    if any(lic.status == "active" for lic in assigned):
        lic_status = "active"
    elif assigned:
        lic_status = assigned[0].status
    else:
        lic_status = "unassigned"

    u_stats = usage_by_user.get(user.id, {})
    return AdminUserSummary(
        id=user.id,
        username=user.username,
        email=user.email,
        role=user.role,
        is_active=user.is_active,
        license_status=lic_status,
        active_device_count=active_devices,
        last_active_at=user.last_active_at,
        created_at=user.created_at,
        total_requests=int(u_stats.get("total_requests", 0)),
        total_tokens=int(u_stats.get("total_tokens", 0)),
        estimated_cost_usd=float(u_stats.get("estimated_cost_usd", 0.0)),
    )


@router.get(
    "/overview",
    response_model=AdminOverviewResponse,
    summary="Platform-wide users, activations, OCR/AI activity, and real cost overview",
)
def get_admin_overview(
    days: int = Query(default=14, ge=1, le=90),
    _admin: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
) -> AdminOverviewResponse:
    user_repo = UserRepository(db)
    practice_repo = PracticeRepository(db)
    act_repo = ActivationRepository(db)

    total_users, active_users = user_repo.get_global_counts()
    lic_counts = act_repo.get_overview_counts()
    analytics = practice_repo.get_usage_analytics(user_id=None, days=days)
    recent_users, _ = user_repo.list_paginated(page=1, page_size=10)
    by_user_map: dict[str, dict[str, Any]] = analytics["by_user"]

    return AdminOverviewResponse(
        total_users=total_users,
        active_users=active_users,
        activated_devices=lic_counts["activated_devices"],
        active_licenses=lic_counts["active_licenses"],
        total_licenses=lic_counts["total_licenses"],
        total_ocr_requests=analytics["total_ocr_requests"],
        total_ai_requests=analytics["total_ai_requests"],
        explain_requests=analytics["explain_requests"],
        verify_requests=analytics["verify_requests"],
        total_tokens=analytics["total_tokens"],
        estimated_cost_usd=analytics["estimated_cost_usd"],
        daily_activity=[
            DailyActivityPoint.model_validate(pt) for pt in analytics["daily_activity"]
        ],
        by_provider=[
            ProviderUsageBreakdown.model_validate(item) for item in analytics["by_provider"]
        ],
        by_model=[ModelUsageBreakdown.model_validate(item) for item in analytics["by_model"]],
        user_activity=[_build_user_summary(u, act_repo, by_user_map) for u in recent_users],
    )


@router.get(
    "/users",
    response_model=AdminUsersPageResponse,
    summary="Paginated, searchable administrator user directory",
)
def list_admin_users(
    search: str | None = Query(default=None),
    role: str | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _admin: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
) -> AdminUsersPageResponse:
    user_repo = UserRepository(db)
    act_repo = ActivationRepository(db)
    analytics = PracticeRepository(db).get_usage_analytics(user_id=None, days=30)
    rows, total = user_repo.list_paginated(
        search=search,
        role=role,
        is_active=is_active,
        page=page,
        page_size=page_size,
    )
    return AdminUsersPageResponse(
        items=[_build_user_summary(u, act_repo, analytics["by_user"]) for u in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/users/{user_id}",
    response_model=AdminUserDetailResponse,
    summary="View user profile, assigned licenses, devices, and usage summary",
)
def get_admin_user_detail(
    user_id: str,
    _admin: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
) -> AdminUserDetailResponse:
    user = UserRepository(db).get_by_id(user_id)
    if user is None:
        raise NotFoundError(f"User '{user_id}' not found.")
    act_repo = ActivationRepository(db)
    practice_repo = PracticeRepository(db)
    analytics = practice_repo.get_usage_analytics(user_id=user.id, days=30)
    assigned = act_repo.list_licenses_for_user(user.username)
    sessions = practice_repo.list_user_sessions(user.id, limit=100)
    return AdminUserDetailResponse(
        user=_build_user_summary(user, act_repo, analytics["by_user"]),
        licenses=[_to_license_summary(act_repo, lic) for lic in assigned],
        total_sessions=len(sessions),
    )


@router.post(
    "/users/{user_id}/suspend",
    response_model=AdminUserSummary,
    summary="Suspend a user account (prevents login and API access)",
)
def suspend_user(
    user_id: str,
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
) -> AdminUserSummary:
    if user_id == admin_user.id:
        raise PracticeVisionError(
            "Administrators cannot suspend their own active account.",
            code="CONFLICT",
        )
    user = UserRepository(db).get_by_id(user_id)
    if user is None:
        raise NotFoundError(f"User '{user_id}' not found.")
    user.is_active = False
    act_repo = ActivationRepository(db)
    act_repo.record_audit_event(
        event_type="user_suspended",
        actor_user_id=admin_user.id,
        target_id=user.id,
        result="success",
        detail={"username": user.username},
    )
    analytics = PracticeRepository(db).get_usage_analytics(user_id=user.id, days=30)
    return _build_user_summary(user, act_repo, analytics["by_user"])


@router.post(
    "/users/{user_id}/restore",
    response_model=AdminUserSummary,
    summary="Restore a suspended user account",
)
def restore_user(
    user_id: str,
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
) -> AdminUserSummary:
    user = UserRepository(db).get_by_id(user_id)
    if user is None:
        raise NotFoundError(f"User '{user_id}' not found.")
    user.is_active = True
    act_repo = ActivationRepository(db)
    act_repo.record_audit_event(
        event_type="user_restored",
        actor_user_id=admin_user.id,
        target_id=user.id,
        result="success",
        detail={"username": user.username},
    )
    analytics = PracticeRepository(db).get_usage_analytics(user_id=user.id, days=30)
    return _build_user_summary(user, act_repo, analytics["by_user"])


@router.post(
    "/users/{user_id}/reset-devices",
    response_model=AdminUserSummary,
    summary="Reset active device bindings across licenses assigned to this user",
)
def reset_user_devices(
    user_id: str,
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
) -> AdminUserSummary:
    user = UserRepository(db).get_by_id(user_id)
    if user is None:
        raise NotFoundError(f"User '{user_id}' not found.")
    act_repo = ActivationRepository(db)
    reset_total = 0
    for lic in act_repo.list_licenses_for_user(user.username):
        reset_total += act_repo.reset_license_devices(lic.id)
    act_repo.record_audit_event(
        event_type="device_reset",
        actor_user_id=admin_user.id,
        target_id=user.id,
        result="success",
        detail={"username": user.username, "devices_reset": reset_total},
    )
    analytics = PracticeRepository(db).get_usage_analytics(user_id=user.id, days=30)
    return _build_user_summary(user, act_repo, analytics["by_user"])


@router.get(
    "/licenses",
    response_model=AdminLicensesPageResponse,
    summary="Paginated, filterable administrator activation license catalog",
)
def list_admin_licenses(
    search: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _admin: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
) -> AdminLicensesPageResponse:
    repo = ActivationRepository(db)
    rows, total = repo.list_licenses_paginated(
        search=search,
        status=status_filter,
        page=page,
        page_size=page_size,
    )
    return AdminLicensesPageResponse(
        items=[_to_license_summary(repo, row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/licenses",
    response_model=AdminIssueLicenseResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new activation license (plaintext key shown once)",
)
def create_admin_license(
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
    return AdminIssueLicenseResponse(
        license=_to_license_summary(ActivationRepository(db), row),
        activation_key=raw_key,
    )


@router.get(
    "/licenses/{license_id}",
    response_model=AdminLicenseDetailResponse,
    summary="Inspect a license, its device bindings, and redemption/audit history",
)
def get_admin_license_detail(
    license_id: str,
    _admin: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
) -> AdminLicenseDetailResponse:
    repo = ActivationRepository(db)
    row = repo.get_license(license_id)
    if row is None:
        raise NotFoundError(f"Activation license '{license_id}' not found.")
    return AdminLicenseDetailResponse(
        license=_to_license_summary(repo, row),
        devices=[_to_device_summary(d) for d in repo.list_devices(license_id)],
        audit_events=[_to_audit_summary(e) for e in repo.list_audit_events(license_id=license_id)],
    )


@router.post(
    "/licenses/{license_id}/revoke",
    response_model=AdminLicenseSummary,
    summary="Revoke an activation license",
)
def revoke_admin_license(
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
    "/licenses/{license_id}/renew",
    response_model=AdminLicenseSummary,
    summary="Renew or extend an activation license",
)
def renew_admin_license(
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


@router.post(
    "/licenses/{license_id}/suspend",
    response_model=AdminLicenseSummary,
    summary="Suspend an activation license temporarily",
)
def suspend_admin_license(
    license_id: str,
    body: AdminRevokeLicenseRequest | None = None,
    admin_user: User = Depends(require_admin_user),
    container: AppContainer = Depends(get_container),
    db: Session = Depends(get_db),
) -> AdminLicenseSummary:
    reason = body.reason if body else "Suspended by administrator"
    row = container.activation_service.suspend_license(
        db,
        license_id=license_id,
        actor_user_id=admin_user.id,
        reason=reason,
    )
    return _to_license_summary(ActivationRepository(db), row)


@router.post(
    "/licenses/{license_id}/restore",
    response_model=AdminLicenseSummary,
    summary="Restore a suspended or revoked activation license",
)
def restore_admin_license(
    license_id: str,
    admin_user: User = Depends(require_admin_user),
    container: AppContainer = Depends(get_container),
    db: Session = Depends(get_db),
) -> AdminLicenseSummary:
    row = container.activation_service.restore_license(
        db,
        license_id=license_id,
        actor_user_id=admin_user.id,
    )
    return _to_license_summary(ActivationRepository(db), row)


@router.post(
    "/licenses/{license_id}/expire",
    response_model=AdminLicenseSummary,
    summary="Expire an activation license immediately",
)
def expire_admin_license(
    license_id: str,
    admin_user: User = Depends(require_admin_user),
    container: AppContainer = Depends(get_container),
    db: Session = Depends(get_db),
) -> AdminLicenseSummary:
    row = container.activation_service.expire_license(
        db,
        license_id=license_id,
        actor_user_id=admin_user.id,
    )
    return _to_license_summary(ActivationRepository(db), row)


@router.post(
    "/licenses/{license_id}/reset-devices",
    response_model=AdminLicenseSummary,
    summary="Reset all active device bindings for a license",
)
def reset_admin_license_devices(
    license_id: str,
    admin_user: User = Depends(require_admin_user),
    container: AppContainer = Depends(get_container),
    db: Session = Depends(get_db),
) -> AdminLicenseSummary:
    container.activation_service.reset_license_devices(
        db,
        license_id=license_id,
        actor_user_id=admin_user.id,
    )
    repo = ActivationRepository(db)
    row = repo.get_license(license_id)
    if row is None:  # pragma: no cover
        raise NotFoundError(f"Activation license '{license_id}' not found.")
    return _to_license_summary(repo, row)


@router.patch(
    "/licenses/{license_id}/device-limit",
    response_model=AdminLicenseSummary,
    summary="Update permitted device limit on a license",
)
def update_admin_license_device_limit(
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


@router.get(
    "/audit-logs",
    response_model=AdminAuditPageResponse,
    summary="Paginated administrator and activation security audit log",
)
def list_admin_audit_logs(
    event_type: str | None = Query(default=None),
    result: str | None = Query(default=None),
    license_id: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    _admin: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
) -> AdminAuditPageResponse:
    repo = ActivationRepository(db)
    rows, total = repo.list_audit_events_paginated(
        license_id=license_id,
        event_type=event_type,
        result=result,
        page=page,
        page_size=page_size,
    )
    return AdminAuditPageResponse(
        items=[_to_audit_summary(evt) for evt in rows],
        total=total,
        page=page,
        page_size=page_size,
    )
