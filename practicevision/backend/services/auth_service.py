"""Password hashing (bcrypt) and JWT authentication service."""

from __future__ import annotations

import secrets
import threading
import time
from datetime import UTC, datetime, timedelta

import bcrypt
import jwt
from pydantic import BaseModel

from practicevision.core.config import AppSettings
from practicevision.core.exceptions import (
    AuthenticationError,
    ConfigurationError,
    PracticeVisionError,
)
from practicevision.core.logging import get_logger

logger = get_logger("backend.auth_service")

_EPHEMERAL_DEV_SECRETS: dict[int, str] = {}
_ALLOWED_JWT_ALGORITHMS: frozenset[str] = frozenset({"HS256", "HS384", "HS512"})
_JWT_ISSUER = "practicevision-ai"
_JWT_AUDIENCE = "practicevision-api"


def resolve_jwt_secret(settings: AppSettings) -> str:
    """Resolve JWT signing key safely from settings or ephemeral dev key."""
    if settings.jwt_algorithm not in _ALLOWED_JWT_ALGORITHMS:
        raise ConfigurationError(
            f"Unsupported JWT algorithm '{settings.jwt_algorithm}'. "
            f"Allowed: {sorted(_ALLOWED_JWT_ALGORITHMS)}"
        )

    secret = settings.jwt_secret_key.strip()
    if secret and not secret.startswith("replace-with") and not secret.startswith("REPLACE_WITH"):
        if settings.app_env in ("production", "staging") and len(secret) < 32:
            raise ConfigurationError(
                "JWT_SECRET_KEY must be at least 32 characters in staging/production."
            )
        return secret

    if settings.app_env in ("production", "staging"):
        raise ConfigurationError(
            "JWT_SECRET_KEY must be explicitly configured in staging/production environments."
        )

    # Generate a process-local random secret for dev/test when unset instead of hardcoding a literal
    cache_key = id(settings)
    if cache_key not in _EPHEMERAL_DEV_SECRETS:
        _EPHEMERAL_DEV_SECRETS[cache_key] = secrets.token_urlsafe(48)
    return _EPHEMERAL_DEV_SECRETS[cache_key]


class TokenClaims(BaseModel):
    """Validated JWT claims for an authenticated PracticeVision user."""

    sub: str
    username: str
    role: str
    exp: int
    token_type: str = "access"  # noqa: S105
    jti: str | None = None


class AuthService:
    """Handles bcrypt password hashing and HS256 JWT token issuance/verification."""

    def __init__(self, settings: AppSettings, *, redis_client: object | None = None) -> None:
        self._settings = settings
        self._secret = resolve_jwt_secret(settings)
        self._jti_lock = threading.Lock()
        self._consumed_jtis: dict[str, int] = {}
        self._redis_client: object | None = redis_client

    @staticmethod
    def hash_password(password: str) -> str:
        """Hash a plaintext password using bcrypt."""
        salt = bcrypt.gensalt(rounds=12)
        return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")

    @staticmethod
    def verify_password(password: str, password_hash: str) -> bool:
        """Verify a plaintext password against a stored bcrypt hash."""
        try:
            return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
        except ValueError:
            return False

    def _create_token(
        self,
        *,
        user_id: str,
        username: str,
        role: str,
        token_type: str,
        expires_minutes: int,
    ) -> tuple[str, int]:
        expires_seconds = expires_minutes * 60
        now = datetime.now(UTC)
        payload = {
            "sub": user_id,
            "username": username,
            "role": role,
            "token_type": token_type,
            "jti": secrets.token_hex(8),
            "iss": _JWT_ISSUER,
            "aud": _JWT_AUDIENCE,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=expires_minutes)).timestamp()),
        }
        token = jwt.encode(payload, self._secret, algorithm=self._settings.jwt_algorithm)
        return token, expires_seconds

    def create_access_token(self, *, user_id: str, username: str, role: str) -> tuple[str, int]:
        """Issue a signed JWT access token and return (token, expires_in_seconds)."""
        return self._create_token(
            user_id=user_id,
            username=username,
            role=role,
            token_type="access",  # noqa: S106
            expires_minutes=self._settings.jwt_access_token_expire_minutes,
        )

    def create_refresh_token(self, *, user_id: str, username: str, role: str) -> tuple[str, int]:
        """Issue a longer-lived JWT refresh token and return (token, expires_in_seconds)."""
        refresh_minutes = max(self._settings.jwt_access_token_expire_minutes * 24, 60 * 24 * 7)
        return self._create_token(
            user_id=user_id,
            username=username,
            role=role,
            token_type="refresh",  # noqa: S106
            expires_minutes=refresh_minutes,
        )

    def _decode_token(self, token: str, *, expected_type: str) -> TokenClaims:
        try:
            payload = jwt.decode(
                token,
                self._secret,
                algorithms=[self._settings.jwt_algorithm],
                audience=_JWT_AUDIENCE,
                issuer=_JWT_ISSUER,
                options={"require": ["sub", "exp", "iat", "iss", "aud"]},
            )
            claims = TokenClaims.model_validate(payload)
            if claims.token_type != expected_type:
                raise AuthenticationError(
                    "Invalid authentication token.",
                    details={"reason": "invalid"},
                )
            return claims
        except AuthenticationError:
            raise
        except jwt.ExpiredSignatureError as exc:
            label = "Refresh token" if expected_type == "refresh" else "Access token"
            raise AuthenticationError(
                f"{label} has expired.",
                details={"reason": "expired"},
            ) from exc
        except (jwt.PyJWTError, ValueError) as exc:
            raise AuthenticationError(
                "Invalid authentication token.",
                details={"reason": "invalid"},
            ) from exc

    def decode_access_token(self, token: str) -> TokenClaims:
        """Validate and decode a JWT access token."""
        return self._decode_token(token, expected_type="access")

    def decode_refresh_token(self, token: str) -> TokenClaims:
        """Validate and decode a JWT refresh token."""
        return self._decode_token(token, expected_type="refresh")

    def create_activation_tokens(
        self,
        *,
        license_id: str,
        key_prefix: str,
        device_id: str,
    ) -> tuple[str, int, str]:
        """Issue signed HS256 activation access and refresh tokens bound to a device."""
        access_tok, access_ttl = self._create_token(
            user_id=license_id,
            username=device_id,
            role=key_prefix,
            token_type="activation_access",  # noqa: S106
            expires_minutes=self._settings.jwt_access_token_expire_minutes,
        )
        refresh_minutes = max(self._settings.jwt_access_token_expire_minutes * 24, 60 * 24 * 7)
        refresh_tok, _ = self._create_token(
            user_id=license_id,
            username=device_id,
            role=key_prefix,
            token_type="activation_refresh",  # noqa: S106
            expires_minutes=refresh_minutes,
        )
        return access_tok, access_ttl, refresh_tok

    def decode_activation_token(
        self,
        token: str,
        *,
        expected_type: str = "activation_access",  # noqa: S107
    ) -> TokenClaims:
        """Validate and decode a device-bound activation session token."""
        return self._decode_token(token, expected_type=expected_type)

    def consume_refresh_jti(self, jti: str | None, exp: int) -> None:
        """Enforce single-use refresh tokens atomically against Redis or local memory."""
        if not jti:
            raise AuthenticationError(
                "Refresh token is missing required replay identifier.",
                details={"reason": "invalid"},
            )
        ttl = max(60, int(exp - time.time()))
        use_redis = self._settings.rate_limit_backend == "redis" or self._redis_client is not None
        if use_redis:
            try:
                if self._redis_client is None:
                    import redis

                    self._redis_client = redis.Redis.from_url(
                        self._settings.redis_url,
                        decode_responses=True,
                        socket_connect_timeout=1.0,
                        socket_timeout=1.0,
                    )
                client = self._redis_client
                acquired = client.set(f"pv:refresh_jti:{jti}", "1", ex=ttl, nx=True)  # type: ignore[attr-defined]
                if not acquired:
                    raise AuthenticationError(
                        "Refresh token has already been used.",
                        details={"reason": "replayed"},
                    )
                return
            except AuthenticationError:
                raise
            except Exception as exc:
                fail_closed = self._settings.redis_fail_closed_replay and (
                    self._settings.rate_limit_backend == "redis"
                    or self._settings.app_env in ("staging", "production")
                )
                logger.error(
                    "Redis refresh-replay check unavailable (%s); fail_closed=%s.",
                    type(exc).__name__,
                    fail_closed,
                )
                if fail_closed:
                    raise PracticeVisionError(
                        "Distributed replay protection store is temporarily unavailable.",
                        code="SERVICE_UNAVAILABLE",
                        details={"reason": "replay_store_unavailable"},
                    ) from exc

        now = int(time.time())
        with self._jti_lock:
            expired_keys = [k for k, v in self._consumed_jtis.items() if v <= now]
            for k in expired_keys:
                del self._consumed_jtis[k]
            if jti in self._consumed_jtis:
                raise AuthenticationError(
                    "Refresh token has already been used.",
                    details={"reason": "replayed"},
                )
            self._consumed_jtis[jti] = now + ttl
