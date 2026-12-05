"""Synchronous HTTP client used inside Qt background workers to call the FastAPI backend."""

from __future__ import annotations

import base64
import json
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from practicevision.ai.explanation import PracticeExplanation
from practicevision.ai.verification import VerificationResult
from practicevision.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    PracticeVisionError,
    ProviderError,
    RateLimitError,
)
from practicevision.desktop.services.session_store import (
    ActivationSessionStore,
    DesktopSessionStore,
    PersistedActivationSession,
    PersistedAuthSession,
)
from practicevision.question_engine.schemas import ParsedQuestion


class BackendConnectionError(PracticeVisionError):
    """Raised when the backend server cannot be reached."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="BACKEND_UNAVAILABLE")


class BackendTimeoutError(PracticeVisionError):
    """Raised when a backend API request exceeds the configured network timeout."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="BACKEND_TIMEOUT")


def _extract_jwt_claims(token: str) -> dict[str, Any]:
    """Decode JWT payload claims without verifying signature (for client UI/expiry hints)."""
    parts = token.split(".")
    if len(parts) != 3:
        return {}
    payload_b64 = parts[1]
    padded = payload_b64 + "=" * (-len(payload_b64) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        claims = json.loads(raw.decode("utf-8"))
        return claims if isinstance(claims, dict) else {}
    except (ValueError, TypeError, UnicodeDecodeError):
        return {}


def _extract_jwt_exp(token: str) -> float | None:
    """Decode the `exp` claim from a JWT payload without mutating secrets."""
    exp = _extract_jwt_claims(token).get("exp")
    return float(exp) if isinstance(exp, (int, float)) else None


class BackendAPIClient:
    """Thin API client for PracticeVision FastAPI v1 endpoints."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout_seconds: float = 30.0,
        transport: httpx.BaseTransport | None = None,
        session_store: DesktopSessionStore | None = None,
        activation_store: ActivationSessionStore | None = None,
        remember_session: bool = False,
        max_retries: int = 2,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._transport = transport
        self._session_store = session_store
        self._activation_store = activation_store
        self._remember_session = remember_session
        self._max_retries = max(0, max_retries)
        self._lock = threading.RLock()
        self._access_token: str | None = None
        self._refresh_token: str | None = None
        self._token_expires_at: float | None = None
        self._username: str | None = None
        self._user_role: str | None = None
        if self._remember_session and self._session_store is not None:
            self.restore_persisted_session()

    @property
    def base_url(self) -> str:
        return self._base_url

    def set_base_url(self, base_url: str) -> None:
        self._base_url = base_url.rstrip("/")

    @property
    def remember_session(self) -> bool:
        with self._lock:
            return self._remember_session

    def set_remember_session(self, enabled: bool) -> None:
        """Enable or disable DPAPI persistence of authenticated tokens on this device."""
        with self._lock:
            self._remember_session = enabled
            if self._session_store is None:
                return
            if not enabled:
                self._session_store.clear()
                return
            if self._access_token:
                self._session_store.save(
                    PersistedAuthSession(
                        username=self._username or "",
                        access_token=self._access_token,
                        refresh_token=self._refresh_token,
                        expires_at=self._token_expires_at,
                    )
                )

    def restore_persisted_session(self) -> bool:
        """Restore encrypted DPAPI tokens from disk if available."""
        if self._session_store is None:
            return False
        restored = self._session_store.load()
        if restored is None:
            return False
        with self._lock:
            self._access_token = restored.access_token
            self._refresh_token = restored.refresh_token
            self._token_expires_at = restored.expires_at
            self._username = restored.username or None
        if self.is_token_expired() and not self.has_refresh_token:
            self.clear_credentials()
            return False
        return self.is_authenticated

    def set_access_token(
        self,
        token: str,
        username: str | None = None,
        *,
        expires_in_seconds: int | None = None,
        refresh_token: str | None = None,
    ) -> None:
        """Store backend JWT credentials in memory and record token expiration metadata."""
        cleaned = token.strip()
        if not cleaned:
            self.clear_credentials()
            return
        claims = _extract_jwt_claims(cleaned)
        jwt_exp = claims.get("exp")
        if isinstance(jwt_exp, (int, float)):
            expires_at: float | None = float(jwt_exp)
        elif expires_in_seconds is not None and expires_in_seconds > 0:
            expires_at = time.time() + float(expires_in_seconds)
        else:
            expires_at = None
        raw_role = claims.get("role")
        jwt_role = str(raw_role).strip().lower() if isinstance(raw_role, str) and raw_role else None

        with self._lock:
            self._access_token = cleaned
            self._token_expires_at = expires_at
            self._user_role = jwt_role or self._user_role
            if refresh_token is not None:
                self._refresh_token = refresh_token.strip() or None
            if username is not None:
                self._username = username
            if self._remember_session and self._session_store is not None:
                self._session_store.save(
                    PersistedAuthSession(
                        username=self._username or "",
                        access_token=self._access_token,
                        refresh_token=self._refresh_token,
                        expires_at=self._token_expires_at,
                    )
                )

    def clear_credentials(self) -> None:
        """Securely wipe in-memory and any persisted DPAPI access/refresh tokens."""
        with self._lock:
            self._access_token = None
            self._refresh_token = None
            self._token_expires_at = None
            self._username = None
            self._user_role = None
            if self._session_store is not None:
                self._session_store.clear()

    def is_token_expired(self, *, leeway_seconds: float = 5.0) -> bool:
        """Return True if an active access token is past its expiration time."""
        with self._lock:
            if not self._access_token:
                return False
            if self._token_expires_at is None:
                return False
            return time.time() >= (self._token_expires_at - leeway_seconds)

    @property
    def has_refresh_token(self) -> bool:
        with self._lock:
            return bool(self._refresh_token)

    @property
    def is_authenticated(self) -> bool:
        with self._lock:
            if not self._access_token:
                return bool(self._refresh_token)
            if self.is_token_expired():
                return bool(self._refresh_token)
            return True

    @property
    def username(self) -> str | None:
        with self._lock:
            return self._username

    @property
    def user_role(self) -> str | None:
        with self._lock:
            return self._user_role

    @property
    def is_admin(self) -> bool:
        with self._lock:
            return (self._user_role or "").lower() == "admin"

    def logout(self) -> None:
        self.clear_credentials()

    def _headers(self, *, is_multipart: bool = False) -> dict[str, str]:
        headers: dict[str, str] = {} if is_multipart else {"Content-Type": "application/json"}
        with self._lock:
            token = self._access_token
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def _store_token_payload(self, data: dict[str, Any]) -> str:
        token = str(data.get("access_token") or "").strip()
        if not token:
            raise AuthenticationError(
                "Authentication response did not contain an access token.",
                details={"reason": "invalid"},
            )
        raw_user = data.get("user")
        user_obj: dict[str, Any] = raw_user if isinstance(raw_user, dict) else {}
        username = str(user_obj.get("username") or self._username or "")
        refresh = data.get("refresh_token")
        expires_in = data.get("expires_in_seconds")
        self.set_access_token(
            token,
            username=username or None,
            expires_in_seconds=int(expires_in) if isinstance(expires_in, (int, float)) else None,
            refresh_token=str(refresh) if refresh else None,
        )
        return username

    def refresh_access_token(self) -> str:
        """Use the in-memory refresh token to obtain a fresh JWT access token."""
        with self._lock:
            refresh_tok = self._refresh_token
        if not refresh_tok:
            self.clear_credentials()
            raise AuthenticationError(
                "Access token has expired and no refresh token is available. Please sign in again.",
                details={"reason": "expired"},
            )
        try:
            data = self._request(
                "POST",
                "/auth/refresh",
                json_body={"refresh_token": refresh_tok},
                require_auth=False,
                _retry_on_401=False,
            )
        except AuthenticationError:
            self.clear_credentials()
            raise
        return self._store_token_payload(data)

    def _ensure_valid_access_token(self) -> None:
        with self._lock:
            has_token = bool(self._access_token)
            expired = self.is_token_expired()
            can_refresh = bool(self._refresh_token)

        if not has_token and not can_refresh:
            raise AuthenticationError(
                "Sign in to the PracticeVision backend to view cumulative API usage.",
                details={"reason": "missing"},
            )
        if (not has_token or expired) and can_refresh:
            self.refresh_access_token()
        elif expired:
            self.clear_credentials()
            raise AuthenticationError(
                "Access token has expired. Please sign in again.",
                details={"reason": "expired"},
            )

    @staticmethod
    def _extract_error_info(resp: httpx.Response) -> tuple[str, dict[str, Any]]:
        default_msg = f"Backend returned HTTP {resp.status_code}"
        try:
            body = resp.json()
        except (ValueError, TypeError):
            return default_msg, {}
        if not isinstance(body, dict):
            return default_msg, {}
        err_data = body.get("error")
        if isinstance(err_data, dict):
            msg = str(err_data.get("message") or default_msg)
            details = err_data.get("details")
            return msg, dict(details) if isinstance(details, dict) else {}
        detail = body.get("detail")
        if detail:
            return str(detail), {}
        return default_msg, {}

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        files_payload: dict[str, tuple[str, bytes, str]] | None = None,
        form_data: dict[str, str] | None = None,
        timeout: float | None = None,
        require_auth: bool = False,
        _retry_on_401: bool = True,
    ) -> Any:
        if require_auth:
            self._ensure_valid_access_token()

        url = f"{self._base_url}{path}"
        resp: httpx.Response | None = None
        last_exc: Exception | None = None
        attempts = self._max_retries + 1
        for attempt in range(attempts):
            try:
                with httpx.Client(
                    timeout=timeout or self._timeout,
                    transport=self._transport,
                ) as client:
                    resp = client.request(
                        method,
                        url,
                        headers=self._headers(is_multipart=files_payload is not None),
                        json=json_body if files_payload is None else None,
                        files=files_payload,
                        data=form_data,
                    )
                if resp.status_code in (502, 503, 504) and attempt + 1 < attempts:
                    time.sleep(0.2 * (2**attempt))
                    continue
                break
            except httpx.TimeoutException as exc:
                last_exc = BackendTimeoutError(f"Request timed out calling {url}: {exc}")
                if attempt + 1 < attempts:
                    time.sleep(0.2 * (2**attempt))
                    continue
                raise last_exc from exc
            except httpx.HTTPError as exc:
                last_exc = BackendConnectionError(f"Backend unreachable at {url}: {exc}")
                if attempt + 1 < attempts:
                    time.sleep(0.2 * (2**attempt))
                    continue
                raise last_exc from exc

        if resp is None:  # pragma: no cover - loop always sets resp or raises
            raise BackendConnectionError(f"Backend unreachable at {url}: {last_exc}")

        if resp.status_code == 401:
            msg, details = self._extract_error_info(resp)
            if require_auth and _retry_on_401 and self.has_refresh_token:
                self.refresh_access_token()
                return self._request_json(
                    method,
                    path,
                    json_body=json_body,
                    files_payload=files_payload,
                    form_data=form_data,
                    timeout=timeout,
                    require_auth=False,
                    _retry_on_401=False,
                )
            reason = str(details.get("reason") or "").lower()
            if not reason:
                lower = msg.lower()
                if "expired" in lower:
                    reason = "expired"
                elif "not provided" in lower or "missing" in lower:
                    reason = "missing"
                else:
                    reason = "invalid"
            if require_auth or path == "/auth/refresh":
                self.clear_credentials()
            raise AuthenticationError(
                msg or "Authentication required or session expired.",
                details={"reason": reason, "status_code": 401},
            )

        if resp.status_code == 403:
            msg, details = self._extract_error_info(resp)
            raise AuthorizationError(
                msg or "Permission denied.",
                details={**details, "status_code": 403},
            )

        if resp.status_code == 429:
            msg, details = self._extract_error_info(resp)
            retry_hdr = resp.headers.get("Retry-After", "60")
            try:
                retry_after = max(1, int(retry_hdr))
            except ValueError:
                retry_after = 60
            raise RateLimitError(
                msg or "Rate limit exceeded. Please wait before retrying.",
                retry_after_seconds=retry_after,
                details={**details, "status_code": 429},
            )

        if resp.status_code >= 400:
            msg, _ = self._extract_error_info(resp)
            if resp.status_code in (502, 504):
                raise ProviderError(msg)
            raise PracticeVisionError(msg, code=f"HTTP_{resp.status_code}")

        return resp.json()

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        timeout: float | None = None,
        require_auth: bool = False,
        _retry_on_401: bool = True,
    ) -> dict[str, Any]:
        data = self._request_json(
            method,
            path,
            json_body=json_body,
            timeout=timeout,
            require_auth=require_auth,
            _retry_on_401=_retry_on_401,
        )
        return dict(data)

    def list_sessions(self) -> list[dict[str, Any]]:
        """Retrieve authenticated user's backend practice sessions."""
        data = self._request_json("GET", "/sessions", require_auth=True)
        return list(data) if isinstance(data, list) else []

    def get_usage(self) -> dict[str, Any]:
        """Retrieve authenticated user's cumulative AI token and cost usage summary."""
        return self._request("GET", "/usage", require_auth=True)

    def check_health(self) -> tuple[bool, str]:
        """Probe /health and return (ok, status_message)."""
        try:
            data = self._request("GET", "/health", timeout=3.0)
            providers = ", ".join(data.get("configured_providers", [])) or "none configured"
            return True, f"Connected ({data.get('status', 'ok')}) | Providers: {providers}"
        except PracticeVisionError as exc:
            return False, f"Offline (local prototype mode): {exc.message}"

    def register(self, *, email: str, username: str, password: str) -> str:
        """Register a PracticeVision account and store the returned JWT tokens in memory."""
        data = self._request(
            "POST",
            "/auth/register",
            json_body={"email": email, "username": username, "password": password},
        )
        return self._store_token_payload(data)

    def login(self, *, username_or_email: str, password: str) -> str:
        """Authenticate against PracticeVision backend and store JWT tokens in memory."""
        data = self._request(
            "POST",
            "/auth/login",
            json_body={"username_or_email": username_or_email, "password": password},
        )
        return self._store_token_payload(data)

    def extract_ocr(
        self,
        image_path: Path | str,
        *,
        adapter_name: str = "auto",
        engine: str = "auto",
    ) -> dict[str, Any]:
        """Delegate screenshot OCR to the authenticated PracticeVision /ocr endpoint."""
        src = Path(image_path)
        suffix = src.suffix.lower() or ".png"
        mime_map = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".bmp": "image/bmp",
            ".webp": "image/webp",
        }
        content_type = mime_map.get(suffix, "image/png")
        data = self._request_json(
            "POST",
            "/ocr",
            files_payload={"file": (src.name, src.read_bytes(), content_type)},
            form_data={"adapter_name": adapter_name, "engine": engine},
            require_auth=True,
        )
        return dict(data)

    def explain_question(
        self,
        question: ParsedQuestion,
        *,
        provider: str | None = None,
        model: str | None = None,
        force: bool = False,
    ) -> tuple[str, PracticeExplanation]:
        """Request AI explanation from /practice/explain; returns (explanation_id, model)."""
        payload: dict[str, Any] = {
            "question": question.model_dump(mode="json"),
            "provider": provider,
            "model": model,
            "force": force,
        }
        data = self._request("POST", "/practice/explain", json_body=payload, require_auth=True)
        explanation = PracticeExplanation.model_validate(data["explanation"])
        return str(data["explanation_id"]), explanation

    def verify_explanation(
        self,
        *,
        question: ParsedQuestion,
        explanation: PracticeExplanation,
        explanation_id: str | None = None,
        provider: str | None = None,
    ) -> VerificationResult:
        """Request independent verification from /practice/verify."""
        payload: dict[str, Any] = {
            "question": question.model_dump(mode="json"),
            "proposed_answer": explanation.final_answer,
            "explanation_text": explanation.explanation,
            "solution_steps": explanation.solution_steps,
            "explanation_id": explanation_id,
            "provider": provider,
        }
        data = self._request("POST", "/practice/verify", json_body=payload, require_auth=True)
        return VerificationResult.model_validate(data["verification"])

    def load_activation_session(self) -> PersistedActivationSession | None:
        """Load DPAPI-encrypted activation session if present on this device."""
        if self._activation_store is None:
            return None
        return self._activation_store.load()

    def clear_activation_session(self) -> None:
        """Remove local DPAPI-encrypted activation session."""
        if self._activation_store is not None:
            self._activation_store.clear()

    def _persist_activation_response(
        self,
        data: dict[str, Any],
        *,
        existing_refresh: str | None = None,
    ) -> PersistedActivationSession:
        session = PersistedActivationSession(
            license_id=str(data["license_id"]),
            key_prefix=str(data["key_prefix"]),
            label=str(data.get("label") or "PracticeVision License"),
            status=str(data.get("status") or "active"),
            device_id=str(data["device_id"]),
            device_label=str(data.get("device_label") or "Windows Workstation"),
            active_device_count=int(data.get("active_device_count") or 1),
            max_devices=int(data.get("max_devices") or 1),
            expires_at=str(data["expires_at"]) if data.get("expires_at") else None,
            activation_token=str(data["activation_token"]),
            refresh_token=(
                str(data["refresh_token"]) if data.get("refresh_token") else existing_refresh
            ),
            validated_at=time.time(),
        )
        if self._activation_store is not None:
            self._activation_store.save(session)
        return session

    def activate_license(
        self,
        *,
        activation_key: str,
        device_id: str,
        device_label: str,
    ) -> PersistedActivationSession:
        """Activate this device against the backend activation API and persist DPAPI state."""
        data = self._request(
            "POST",
            "/activation/activate",
            json_body={
                "activation_key": activation_key.strip(),
                "device_id": device_id,
                "device_label": device_label,
            },
        )
        return self._persist_activation_response(data)

    def validate_activation_session(
        self,
        *,
        device_id: str,
    ) -> PersistedActivationSession:
        """Validate stored activation token against live backend; refresh on expiration."""
        saved = self.load_activation_session()
        if saved is None:
            raise AuthenticationError(
                "No local activation session found. Enter an activation key.",
                details={"reason": "missing"},
            )
        try:
            data = self._request(
                "POST",
                "/activation/validate",
                json_body={
                    "activation_token": saved.activation_token,
                    "device_id": device_id,
                },
            )
            return self._persist_activation_response(data, existing_refresh=saved.refresh_token)
        except AuthenticationError as exc:
            reason = str(exc.details.get("reason") or "").lower()
            if reason == "expired" and saved.refresh_token:
                refreshed = self._request(
                    "POST",
                    "/activation/refresh",
                    json_body={
                        "refresh_token": saved.refresh_token,
                        "device_id": device_id,
                    },
                )
                return self._persist_activation_response(
                    refreshed,
                    existing_refresh=saved.refresh_token,
                )
            self.clear_activation_session()
            raise
        except AuthorizationError:
            self.clear_activation_session()
            raise

    def deactivate_license(self, *, device_id: str) -> dict[str, Any]:
        """Deactivate this device on the backend and wipe local DPAPI activation state."""
        saved = self.load_activation_session()
        if saved is None:
            return {"deactivated": False, "message": "No local activation session present."}
        try:
            return self._request(
                "POST",
                "/activation/deactivate",
                json_body={
                    "activation_token": saved.activation_token,
                    "device_id": device_id,
                },
            )
        finally:
            self.clear_activation_session()
