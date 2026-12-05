"""Token and cost usage reporting routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from practicevision.backend.dependencies import get_current_user, get_db
from practicevision.backend.models.schemas import (
    DailyActivityPoint,
    ModelUsageBreakdown,
    ProviderUsageBreakdown,
    UsageAnalyticsResponse,
    UsageSummaryResponse,
)
from practicevision.database.models import User
from practicevision.database.repositories import PracticeRepository

router = APIRouter(tags=["Usage"])


@router.get(
    "/usage",
    response_model=UsageSummaryResponse,
    summary="Retrieve authenticated user's AI token and cost usage summary",
)
def get_usage(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UsageSummaryResponse:
    summary = PracticeRepository(db).get_usage_summary(current_user.id)
    return UsageSummaryResponse(
        user_id=current_user.id,
        total_requests=summary["total_requests"],
        input_tokens=summary["input_tokens"],
        output_tokens=summary["output_tokens"],
        total_tokens=summary["total_tokens"],
        estimated_cost_usd=summary["estimated_cost_usd"],
        by_provider=[
            ProviderUsageBreakdown.model_validate(item) for item in summary["by_provider"]
        ],
        by_model=[ModelUsageBreakdown.model_validate(item) for item in summary.get("by_model", [])],
    )


@router.get(
    "/usage/analytics",
    response_model=UsageAnalyticsResponse,
    summary="Retrieve user-scoped OCR, AI, token, and daily chart time-series analytics",
)
def get_usage_analytics(
    days: int = Query(default=14, ge=1, le=90),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UsageAnalyticsResponse:
    analytics = PracticeRepository(db).get_usage_analytics(user_id=current_user.id, days=days)
    return UsageAnalyticsResponse(
        user_id=current_user.id,
        total_ocr_requests=analytics["total_ocr_requests"],
        total_ai_requests=analytics["total_ai_requests"],
        explain_requests=analytics["explain_requests"],
        verify_requests=analytics["verify_requests"],
        total_requests=analytics["total_requests"],
        input_tokens=analytics["input_tokens"],
        output_tokens=analytics["output_tokens"],
        total_tokens=analytics["total_tokens"],
        estimated_cost_usd=analytics["estimated_cost_usd"],
        by_provider=[
            ProviderUsageBreakdown.model_validate(item) for item in analytics["by_provider"]
        ],
        by_model=[ModelUsageBreakdown.model_validate(item) for item in analytics["by_model"]],
        daily_activity=[
            DailyActivityPoint.model_validate(pt) for pt in analytics["daily_activity"]
        ],
    )
