"""Practice explanation and independent verification endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from practicevision.backend.dependencies import (
    AppContainer,
    get_container,
    get_current_user,
    get_db,
)
from practicevision.backend.models.schemas import (
    ExplainPracticeRequest,
    ExplainPracticeResponse,
    VerifyPracticeRequest,
    VerifyPracticeResponse,
)
from practicevision.core.exceptions import (
    AuthorizationError,
    NotFoundError,
    PracticeVisionError,
)
from practicevision.core.logging import get_logger
from practicevision.database.models import User
from practicevision.database.repositories import PracticeRepository, UserRepository

logger = get_logger("backend.practice")
router = APIRouter(prefix="/practice", tags=["Practice AI"])


def _enforce_user_ai_quota(
    repo: PracticeRepository,
    container: AppContainer,
    user: User,
) -> None:
    """Enforce configured per-user daily AI request and monthly estimated cost quotas."""
    daily_limit = container.settings.user_daily_ai_request_limit
    monthly_budget = container.settings.user_monthly_budget_usd
    if daily_limit <= 0 and monthly_budget <= 0:
        return
    daily_requests, monthly_cost = repo.get_user_quota_usage(user.id)
    if daily_limit > 0 and daily_requests >= daily_limit:
        logger.warning(
            "ALERT_USER_DAILY_QUOTA user_id=%s daily_requests=%d limit=%d",
            user.id,
            daily_requests,
            daily_limit,
        )
        raise PracticeVisionError(
            f"Daily AI request quota ({daily_limit}) reached for this account.",
            code="QUOTA_EXCEEDED",
            details={"daily_requests": daily_requests, "limit": daily_limit},
        )
    if monthly_budget > 0 and monthly_cost >= monthly_budget:
        logger.warning(
            "ALERT_USER_BUDGET_QUOTA user_id=%s monthly_estimated_usd=%.4f budget_usd=%.4f",
            user.id,
            monthly_cost,
            monthly_budget,
        )
        raise PracticeVisionError(
            "Monthly estimated AI budget limit reached for this account.",
            code="QUOTA_EXCEEDED",
            details={"estimated_cost_usd": monthly_cost, "budget_usd": monthly_budget},
        )


def _check_daily_cost_alert(repo: PracticeRepository, container: AppContainer) -> None:
    threshold = container.settings.daily_cost_alert_usd
    if threshold <= 0:
        return
    daily_cost = repo.get_platform_daily_estimated_cost()
    if daily_cost >= threshold:
        logger.warning(
            "ALERT_BUDGET_THRESHOLD daily_estimated_cost_usd=%.4f threshold_usd=%.4f "
            "(estimated cost; verify against provider billing console)",
            daily_cost,
            threshold,
        )


@router.post(
    "/explain",
    response_model=ExplainPracticeResponse,
    summary="Generate and persist a structured explanation for a practice question",
)
async def explain_practice(
    body: ExplainPracticeRequest,
    current_user: User = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
    db: Session = Depends(get_db),
) -> ExplainPracticeResponse:
    repo = PracticeRepository(db)
    _enforce_user_ai_quota(repo, container, current_user)

    if body.session_id is not None:
        session_row = repo.get_session(body.session_id)
        if session_row is None:
            raise NotFoundError(f"Practice session '{body.session_id}' not found.")
        if session_row.user_id != current_user.id:
            raise AuthorizationError("You do not have access to this practice session.")
    else:
        session_row = repo.create_session(
            user_id=current_user.id,
            title=body.session_title,
            adapter_name=body.question.adapter_name,
            retention_days=container.settings.record_retention_days,
        )

    question_row = repo.create_question(
        session_id=session_row.id,
        user_id=current_user.id,
        parsed=body.question,
    )

    explanation = await container.explanation_service.explain(
        body.question,
        provider_name=body.provider,
        model=body.model,
        force=body.force,
    )

    explanation_row = repo.create_explanation(
        question_id=question_row.id,
        user_id=current_user.id,
        explanation=explanation,
    )

    if explanation.usage is not None:
        repo.record_usage(
            user_id=current_user.id,
            usage=explanation.usage,
            operation="explain",
            explanation_id=explanation_row.id,
        )
        _check_daily_cost_alert(repo, container)
    UserRepository(db).touch_last_active(current_user.id)

    return ExplainPracticeResponse(
        session_id=session_row.id,
        question_id=question_row.id,
        explanation_id=explanation_row.id,
        explanation=explanation,
    )


@router.post(
    "/verify",
    response_model=VerifyPracticeResponse,
    summary="Independently verify a practice solution and record usage",
)
async def verify_practice(
    body: VerifyPracticeRequest,
    current_user: User = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
    db: Session = Depends(get_db),
) -> VerifyPracticeResponse:
    repo = PracticeRepository(db)
    _enforce_user_ai_quota(repo, container, current_user)
    if body.explanation_id is not None:
        exp_row = repo.get_explanation(body.explanation_id)
        if exp_row is None:
            raise NotFoundError(f"Explanation '{body.explanation_id}' not found.")
        if exp_row.user_id != current_user.id:
            raise AuthorizationError("You do not have access to this explanation.")

    verification = await container.verification_service.verify(
        question=body.question,
        proposed_answer=body.proposed_answer,
        explanation_text=body.explanation_text,
        solution_steps=body.solution_steps,
        provider_name=body.provider,
        model=body.model,
    )

    if body.explanation_id is not None:
        repo.update_explanation_verification(
            explanation_id=body.explanation_id,
            verification=verification,
        )

    if verification.usage is not None:
        repo.record_usage(
            user_id=current_user.id,
            usage=verification.usage,
            operation="verify",
            explanation_id=body.explanation_id,
        )
        _check_daily_cost_alert(repo, container)
    UserRepository(db).touch_last_active(current_user.id)

    return VerifyPracticeResponse(
        explanation_id=body.explanation_id,
        verification=verification,
    )
