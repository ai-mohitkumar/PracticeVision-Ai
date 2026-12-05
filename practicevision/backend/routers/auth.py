"""Authentication routes (register and JWT login)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from practicevision.backend.dependencies import (
    AppContainer,
    enforce_public_rate_limit,
    get_container,
    get_current_user,
    get_db,
)
from practicevision.backend.models.schemas import (
    LoginRequest,
    RefreshTokenRequest,
    RegisterRequest,
    TokenResponse,
    UserPublic,
)
from practicevision.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    PracticeVisionError,
)
from practicevision.database.models import User
from practicevision.database.repositories import ActivationRepository, UserRepository

router = APIRouter(prefix="/auth", tags=["Authentication"])
_DUMMY_BCRYPT_HASH = "$2b$12$C6UzMDM.H6dfI/f/IKxGhu6U3N0f8N3S4U6yS6kQvK7R2dJ3yU5K."  # noqa: S105


def _to_public(user: User) -> UserPublic:
    return UserPublic(
        id=user.id,
        email=user.email,
        username=user.username,
        role=user.role,
        is_active=user.is_active,
        created_at=user.created_at,
    )


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new PracticeVision user account",
)
def register(
    body: RegisterRequest,
    _: None = Depends(enforce_public_rate_limit),
    container: AppContainer = Depends(get_container),
    db: Session = Depends(get_db),
) -> TokenResponse:
    repo = UserRepository(db)
    if repo.get_by_email(body.email) is not None:
        raise PracticeVisionError(
            "An account with this email already exists.",
            code="CONFLICT",
        )
    if repo.get_by_username(body.username) is not None:
        raise PracticeVisionError(
            "This username is already taken.",
            code="CONFLICT",
        )

    pw_hash = container.auth_service.hash_password(body.password)
    user = repo.create(
        email=body.email,
        username=body.username,
        password_hash=pw_hash,
        role="user",
    )
    token, expires_in = container.auth_service.create_access_token(
        user_id=user.id,
        username=user.username,
        role=user.role,
    )
    refresh_token, _refresh_ttl = container.auth_service.create_refresh_token(
        user_id=user.id,
        username=user.username,
        role=user.role,
    )
    return TokenResponse(
        access_token=token,
        refresh_token=refresh_token,
        expires_in_seconds=expires_in,
        user=_to_public(user),
    )


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Authenticate with PracticeVision credentials and obtain a JWT",
)
def login(
    body: LoginRequest,
    _: None = Depends(enforce_public_rate_limit),
    container: AppContainer = Depends(get_container),
    db: Session = Depends(get_db),
) -> TokenResponse:
    repo = UserRepository(db)
    identifier = body.username_or_email.strip()
    user = repo.get_by_email(identifier) if "@" in identifier else repo.get_by_username(identifier)
    if user is None:
        # Mitigate username-enumeration timing oracle
        container.auth_service.verify_password(body.password, _DUMMY_BCRYPT_HASH)
        raise AuthenticationError("Invalid username/email or password.")
    if not container.auth_service.verify_password(body.password, user.password_hash):
        raise AuthenticationError("Invalid username/email or password.")
    if not user.is_active:
        raise AuthorizationError("User account is disabled.")

    repo.touch_last_active(user.id)
    if user.role.lower() == "admin":
        ActivationRepository(db).record_audit_event(
            event_type="admin_login",
            actor_user_id=user.id,
            target_id=user.id,
            result="success",
            detail={"username": user.username},
        )

    token, expires_in = container.auth_service.create_access_token(
        user_id=user.id,
        username=user.username,
        role=user.role,
    )
    refresh_token, _refresh_ttl = container.auth_service.create_refresh_token(
        user_id=user.id,
        username=user.username,
        role=user.role,
    )
    return TokenResponse(
        access_token=token,
        refresh_token=refresh_token,
        expires_in_seconds=expires_in,
        user=_to_public(user),
    )


@router.post(
    "/refresh",
    response_model=TokenResponse,
    summary="Exchange a valid refresh token for a new access token",
)
def refresh_tokens(
    body: RefreshTokenRequest,
    _: None = Depends(enforce_public_rate_limit),
    container: AppContainer = Depends(get_container),
    db: Session = Depends(get_db),
) -> TokenResponse:
    claims = container.auth_service.decode_refresh_token(body.refresh_token)
    container.auth_service.consume_refresh_jti(claims.jti, claims.exp)
    user_repo = UserRepository(db)
    user = user_repo.get_by_id(claims.sub)
    if user is None:
        raise AuthenticationError(
            "Authenticated user account no longer exists.",
            details={"reason": "invalid"},
        )
    if not user.is_active:
        raise AuthorizationError("User account is disabled.")

    user_repo.touch_last_active(user.id)

    token, expires_in = container.auth_service.create_access_token(
        user_id=user.id,
        username=user.username,
        role=user.role,
    )
    refresh_token, _refresh_ttl = container.auth_service.create_refresh_token(
        user_id=user.id,
        username=user.username,
        role=user.role,
    )
    return TokenResponse(
        access_token=token,
        refresh_token=refresh_token,
        expires_in_seconds=expires_in,
        user=_to_public(user),
    )


@router.get(
    "/me",
    response_model=UserPublic,
    summary="Return the currently authenticated PracticeVision user",
)
def me(current_user: User = Depends(get_current_user)) -> UserPublic:
    return _to_public(current_user)
