"""Pydantic request and response schemas for the PracticeVision v1 API."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from practicevision.adapters.base import AdapterMatch
from practicevision.ai.explanation import PracticeExplanation
from practicevision.ai.verification import VerificationResult
from practicevision.question_engine.schemas import ParsedQuestion
from practicevision.vision.ocr_engine import OCRPipelineResult


class ErrorDetail(BaseModel):
    """Uniform structured error payload."""

    code: str
    message: str
    request_id: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorResponse(BaseModel):
    """Top-level consistent API error wrapper."""

    error: ErrorDetail


class RegisterRequest(BaseModel):
    """User registration request (for PracticeVision account only)."""

    email: str = Field(min_length=5, max_length=255)
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    """Username/email + password login request."""

    username_or_email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=128)


class UserPublic(BaseModel):
    """Public user profile (never exposes password_hash)."""

    id: str
    email: str
    username: str
    role: str
    is_active: bool
    created_at: datetime


class TokenResponse(BaseModel):
    """JWT access and refresh token response."""

    access_token: str
    refresh_token: str | None = None
    token_type: str = "bearer"  # noqa: S105
    expires_in_seconds: int
    user: UserPublic


class RefreshTokenRequest(BaseModel):
    """Request to exchange a valid refresh token for a fresh access token."""

    refresh_token: str = Field(min_length=10, max_length=4096)


class ParseQuestionRequest(BaseModel):
    """Request to parse OCR or manually corrected question text."""

    text: str = Field(min_length=1, max_length=32000)
    raw_ocr_text: str | None = Field(default=None, max_length=32000)
    ocr_confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    adapter_name: str = Field(default="generic_practice", max_length=64)


class ExplainPracticeRequest(BaseModel):
    """Request to generate an AI explanation for a parsed practice question."""

    question: ParsedQuestion
    provider: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=128)
    session_id: str | None = Field(default=None, max_length=36)
    session_title: str = Field(default="Practice Session", max_length=255)
    force: bool = False


class ExplainPracticeResponse(BaseModel):
    """Response containing persisted IDs and structured explanation."""

    session_id: str
    question_id: str
    explanation_id: str
    explanation: PracticeExplanation


class VerifyPracticeRequest(BaseModel):
    """Request to independently verify a proposed solution against a question."""

    question: ParsedQuestion
    proposed_answer: str | None = Field(default=None, max_length=2000)
    explanation_text: str = Field(min_length=1, max_length=16000)
    solution_steps: list[str] = Field(default_factory=list, max_length=30)
    explanation_id: str | None = Field(default=None, max_length=36)
    provider: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=128)


class VerifyPracticeResponse(BaseModel):
    """Verification response."""

    explanation_id: str | None = None
    verification: VerificationResult


class HealthResponse(BaseModel):
    """Liveness response (never leaks secrets)."""

    status: str
    app_name: str
    version: str
    configured_providers: list[str]


class ReadinessResponse(BaseModel):
    """Readiness response verifying database and rate-limiter connectivity."""

    status: str
    database: str
    redis: str
    rate_limiter_backend: str
    configured_providers: list[str]


class ProviderUsageBreakdown(BaseModel):
    """Per-provider aggregated token and cost usage."""

    provider_name: str
    request_count: int
    total_tokens: int
    estimated_cost_usd: float


class ModelUsageBreakdown(BaseModel):
    """Per-provider and model aggregated token and cost usage."""

    provider_name: str
    model_name: str
    request_count: int
    total_tokens: int
    estimated_cost_usd: float


class UsageSummaryResponse(BaseModel):
    """User-scoped AI token and cost usage summary."""

    user_id: str
    total_requests: int
    input_tokens: int
    output_tokens: int
    total_tokens: int
    estimated_cost_usd: float
    by_provider: list[ProviderUsageBreakdown]
    by_model: list[ModelUsageBreakdown] = Field(default_factory=list)


class SessionSummary(BaseModel):
    """Persisted practice session metadata (no screenshots stored)."""

    id: str
    title: str
    adapter_name: str
    screenshot_stored: bool
    expires_at: datetime | None
    created_at: datetime


class DeleteResponse(BaseModel):
    """Result of deleting user records."""

    deleted_count: int
    message: str


class OCRUploadResponse(BaseModel):
    """Structured response from POST /api/v1/ocr (never retains screenshots)."""

    ocr_result: OCRPipelineResult
    adapter_match: AdapterMatch
    parsed_question: ParsedQuestion
    screenshot_retained: bool = False


class ActivateClientRequest(BaseModel):
    """Desktop client activation request binding key to a privacy-preserving device ID."""

    activation_key: str = Field(min_length=8, max_length=128)
    device_id: str = Field(min_length=16, max_length=128)
    device_label: str = Field(default="Windows Workstation", min_length=1, max_length=128)


class ValidateActivationRequest(BaseModel):
    """Re-validate an active DPAPI-restored activation session."""

    activation_token: str = Field(min_length=10, max_length=4096)
    device_id: str = Field(min_length=16, max_length=128)


class RefreshActivationRequest(BaseModel):
    """Refresh an expired activation session token."""

    refresh_token: str = Field(min_length=10, max_length=4096)
    device_id: str = Field(min_length=16, max_length=128)


class ActivationSessionResponse(BaseModel):
    """Activation validation/session metadata returned to the client."""

    activated: bool
    license_id: str
    key_prefix: str
    label: str
    status: str
    device_id: str
    device_label: str
    active_device_count: int
    max_devices: int
    expires_at: datetime | None = None
    activation_token: str
    refresh_token: str | None = None
    expires_in_seconds: int


class DeactivateResponse(BaseModel):
    """Device deactivation response."""

    deactivated: bool
    license_id: str
    device_id: str
    message: str


class AdminIssueLicenseRequest(BaseModel):
    """Administrator request to create an activation license."""

    label: str = Field(default="PracticeVision License", min_length=1, max_length=128)
    max_devices: int = Field(default=2, ge=1, le=500)
    expires_in_days: int | None = Field(default=90, ge=1, le=3650)
    expires_at: datetime | None = None
    status: Literal["active", "suspended"] = "active"
    notes: str | None = Field(default=None, max_length=1000)
    assigned_username: str | None = Field(default=None, max_length=100)


class AdminLicenseSummary(BaseModel):
    """Safe non-secret summary of an activation license."""

    id: str
    key_prefix: str
    label: str
    status: str
    max_devices: int
    active_device_count: int
    assigned_username: str | None = None
    notes: str | None = None
    last_validated_at: datetime | None = None
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    created_at: datetime


class AdminIssueLicenseResponse(BaseModel):
    """Returned once on creation with the plaintext activation key."""

    license: AdminLicenseSummary
    activation_key: str


class AdminDeviceSummary(BaseModel):
    """Safe non-secret summary of a device bound to a license."""

    id: str
    device_id: str
    device_label: str
    status: str
    last_seen_at: datetime
    created_at: datetime


class AdminAuditEventSummary(BaseModel):
    """Non-secret audit record for activation issuance/validation/revocation."""

    id: str
    license_id: str | None = None
    actor_user_id: str | None = None
    device_id: str | None = None
    target_id: str | None = None
    event_type: str
    result: str = "success"
    detail: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class AdminLicenseDetailResponse(BaseModel):
    """Detailed admin view for one license including devices and recent audit events."""

    license: AdminLicenseSummary
    devices: list[AdminDeviceSummary]
    audit_events: list[AdminAuditEventSummary]


class AdminRenewLicenseRequest(BaseModel):
    """Renew or expire-adjust an activation license."""

    expires_in_days: int | None = Field(default=90, ge=1, le=3650)
    max_devices: int | None = Field(default=None, ge=1, le=500)


class AdminRevokeLicenseRequest(BaseModel):
    """Optional revocation reason for audit logs."""

    reason: str = Field(default="Revoked by administrator", max_length=255)


class AdminDeviceLimitRequest(BaseModel):
    """Update max concurrent active devices permitted on a license."""

    max_devices: int = Field(ge=1, le=500)


class DailyActivityPoint(BaseModel):
    """Single day usage aggregation point."""

    date: str
    ocr_requests: int
    explain_requests: int
    verify_requests: int
    ai_requests: int
    total_requests: int
    total_tokens: int


class UsageAnalyticsResponse(BaseModel):
    """Detailed user-scoped usage analytics and time series."""

    user_id: str
    total_ocr_requests: int
    total_ai_requests: int
    explain_requests: int
    verify_requests: int
    total_requests: int
    input_tokens: int
    output_tokens: int
    total_tokens: int
    estimated_cost_usd: float
    by_provider: list[ProviderUsageBreakdown]
    by_model: list[ModelUsageBreakdown]
    daily_activity: list[DailyActivityPoint]


class AdminUserSummary(BaseModel):
    """Administrator user directory row with license & usage status."""

    id: str
    username: str
    email: str
    role: str
    is_active: bool
    license_status: str
    active_device_count: int
    last_active_at: datetime | None = None
    created_at: datetime
    total_requests: int
    total_tokens: int
    estimated_cost_usd: float


class AdminUsersPageResponse(BaseModel):
    """Paginated administrator user listing."""

    items: list[AdminUserSummary]
    total: int
    page: int
    page_size: int


class AdminUserDetailResponse(BaseModel):
    """Full profile view of a user for administrators."""

    user: AdminUserSummary
    licenses: list[AdminLicenseSummary]
    total_sessions: int


class AdminLicensesPageResponse(BaseModel):
    """Paginated administrator license listing."""

    items: list[AdminLicenseSummary]
    total: int
    page: int
    page_size: int


class AdminAuditPageResponse(BaseModel):
    """Paginated administrator audit event listing."""

    items: list[AdminAuditEventSummary]
    total: int
    page: int
    page_size: int


class AdminOverviewResponse(BaseModel):
    """Platform-wide administrator overview and real usage metrics."""

    total_users: int
    active_users: int
    activated_devices: int
    active_licenses: int
    total_licenses: int
    total_ocr_requests: int
    total_ai_requests: int
    explain_requests: int
    verify_requests: int
    total_tokens: int
    estimated_cost_usd: float
    daily_activity: list[DailyActivityPoint]
    by_provider: list[ProviderUsageBreakdown]
    by_model: list[ModelUsageBreakdown]
    user_activity: list[AdminUserSummary]
