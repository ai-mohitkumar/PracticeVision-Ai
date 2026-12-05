"""Server-side activation license issuance, verification, device binding, and audit log."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from practicevision.backend.services.auth_service import AuthService
from practicevision.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    NotFoundError,
    PracticeVisionError,
)
from practicevision.core.logging import get_logger
from practicevision.database.models import ActivationDevice, ActivationLicense
from practicevision.database.repositories import ActivationRepository

logger = get_logger("backend.activation")

_PBKDF2_ITERATIONS = 200_000
_ACTIVATION_WRITE_LOCK = threading.RLock()


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _hash_activation_key(raw_key: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256",
        raw_key.strip().upper().encode("utf-8"),
        salt,
        _PBKDF2_ITERATIONS,
    ).hex()


def _extract_prefix(raw_key: str) -> str:
    cleaned = raw_key.strip().upper()
    return cleaned[:8] if len(cleaned) >= 8 else cleaned


def _generate_activation_key() -> tuple[str, str]:
    """Generate a high-entropy key (PV-XXXXXX-XXXXXX-XXXXXX) and safe prefix."""
    p1 = secrets.token_hex(3).upper()
    p2 = secrets.token_hex(3).upper()
    p3 = secrets.token_hex(3).upper()
    full_key = f"PV-{p1}-{p2}-{p3}"
    return full_key, _extract_prefix(full_key)


class ActivationService:
    """Coordinates license issuance, PBKDF2 secret verification, and device bindings."""

    def __init__(self, auth_service: AuthService) -> None:
        self._auth = auth_service

    def issue_license(
        self,
        db: Session,
        *,
        label: str,
        max_devices: int,
        expires_in_days: int | None,
        issued_by_user_id: str | None,
        assigned_username: str | None = None,
        status: str = "active",
        notes: str | None = None,
        expires_at: datetime | None = None,
    ) -> tuple[ActivationLicense, str]:
        """Issue a new activation license; returns (record, plaintext_key_once)."""
        raw_key, key_prefix = _generate_activation_key()
        salt = secrets.token_bytes(16)
        key_hash = _hash_activation_key(raw_key, salt)
        computed_expiry = (
            _as_utc(expires_at)
            if expires_at is not None
            else (
                _utcnow() + timedelta(days=expires_in_days) if expires_in_days is not None else None
            )
        )
        normalized_status = status.strip().lower()
        if normalized_status not in ("active", "suspended"):
            normalized_status = "active"
        repo = ActivationRepository(db)
        license_row = repo.create_license(
            key_prefix=key_prefix,
            key_hash=key_hash,
            key_salt=salt.hex(),
            label=label.strip() or "Standard Activation",
            max_devices=max_devices,
            issued_by_user_id=issued_by_user_id,
            assigned_username=assigned_username.strip() if assigned_username else None,
            expires_at=computed_expiry,
            status=normalized_status,
            notes=notes.strip() if notes else None,
        )
        repo.record_audit_event(
            event_type="issued",
            license_id=license_row.id,
            actor_user_id=issued_by_user_id,
            target_id=license_row.assigned_username or license_row.id,
            result="success",
            detail={
                "key_prefix": key_prefix,
                "label": license_row.label,
                "status": normalized_status,
                "max_devices": max_devices,
                "expires_at": computed_expiry.isoformat() if computed_expiry else None,
            },
        )
        logger.info(
            "Issued activation license id=%s prefix=%s max_devices=%d",
            license_row.id,
            key_prefix,
            max_devices,
        )
        return license_row, raw_key

    def _find_matching_license(
        self,
        repo: ActivationRepository,
        activation_key: str,
        *,
        for_update: bool = False,
    ) -> ActivationLicense | None:
        normalized = activation_key.strip().upper()
        if len(normalized) < 8:
            return None
        prefix = _extract_prefix(normalized)
        candidates = repo.find_by_prefix(prefix, for_update=for_update)
        matched: ActivationLicense | None = None
        for candidate in candidates:
            salt = bytes.fromhex(candidate.key_salt)
            derived = _hash_activation_key(normalized, salt)
            if hmac.compare_digest(derived, candidate.key_hash):
                matched = candidate
        return matched

    @staticmethod
    def _ensure_license_usable(
        repo: ActivationRepository,
        license_row: ActivationLicense,
        *,
        device_id: str | None = None,
    ) -> None:
        if license_row.status == "revoked":
            repo.record_audit_event(
                event_type="validation_failed",
                license_id=license_row.id,
                device_id=device_id,
                target_id=license_row.id,
                result="failed",
                detail={"reason": "revoked"},
            )
            raise AuthorizationError(
                "This activation key has been revoked by an administrator.",
                details={"reason": "revoked"},
            )

        if license_row.status == "suspended":
            repo.record_audit_event(
                event_type="validation_failed",
                license_id=license_row.id,
                device_id=device_id,
                target_id=license_row.id,
                result="failed",
                detail={"reason": "suspended"},
            )
            raise AuthorizationError(
                "This activation license is suspended by an administrator.",
                details={"reason": "suspended"},
            )

        expires_utc = _as_utc(license_row.expires_at)
        if license_row.status == "expired" or (
            expires_utc is not None and expires_utc <= _utcnow()
        ):
            license_row.status = "expired"
            repo.record_audit_event(
                event_type="validation_failed",
                license_id=license_row.id,
                device_id=device_id,
                target_id=license_row.id,
                result="failed",
                detail={"reason": "expired"},
            )
            raise AuthorizationError(
                "This activation license has expired. Contact your administrator to renew it.",
                details={"reason": "expired"},
            )

    def activate_device(
        self,
        db: Session,
        *,
        activation_key: str,
        device_id: str,
        device_label: str,
    ) -> dict[str, object]:
        """Validate an activation key, bind the device if slots allow, and issue tokens."""
        with _ACTIVATION_WRITE_LOCK:
            repo = ActivationRepository(db)
            license_row = self._find_matching_license(repo, activation_key, for_update=True)
            if license_row is None:
                repo.record_audit_event(
                    event_type="validation_failed",
                    device_id=device_id,
                    detail={"reason": "invalid_key", "key_prefix": _extract_prefix(activation_key)},
                )
                raise AuthenticationError(
                    "Invalid activation key.",
                    details={"reason": "invalid"},
                )

            self._ensure_license_usable(repo, license_row, device_id=device_id)

            existing_binding = repo.get_device_binding(license_row.id, device_id)
            if existing_binding is not None and existing_binding.status == "revoked":
                repo.record_audit_event(
                    event_type="validation_failed",
                    license_id=license_row.id,
                    device_id=device_id,
                    detail={"reason": "device_revoked"},
                )
                raise AuthorizationError(
                    "This device binding has been revoked by an administrator.",
                    details={"reason": "device_revoked"},
                )

            active_devices = repo.list_active_devices(license_row.id)
            already_active = any(d.device_id == device_id for d in active_devices)
            if not already_active and len(active_devices) >= license_row.max_devices:
                repo.record_audit_event(
                    event_type="validation_failed",
                    license_id=license_row.id,
                    device_id=device_id,
                    detail={
                        "reason": "device_limit_reached",
                        "max_devices": license_row.max_devices,
                    },
                )
                raise PracticeVisionError(
                    f"Activation device limit ({license_row.max_devices}) reached for this key.",
                    code="DEVICE_LIMIT_REACHED",
                    details={"max_devices": license_row.max_devices},
                )

            binding = repo.upsert_device_binding(
                license_id=license_row.id,
                device_id=device_id,
                device_label=device_label.strip() or "Windows Workstation",
            )
            license_row.last_validated_at = _utcnow()
            db.flush()
            updated_devices = repo.list_active_devices(license_row.id)
            access_tok, ttl_sec, refresh_tok = self._auth.create_activation_tokens(
                license_id=license_row.id,
                key_prefix=license_row.key_prefix,
                device_id=device_id,
            )
            repo.record_audit_event(
                event_type="activated",
                license_id=license_row.id,
                device_id=device_id,
                detail={
                    "device_label": binding.device_label,
                    "active_devices": len(updated_devices),
                    "max_devices": license_row.max_devices,
                },
            )
            return self._build_activation_payload(
                license_row=license_row,
                device=binding,
                active_device_count=len(updated_devices),
                activation_token=access_tok,
                refresh_token=refresh_tok,
                expires_in_seconds=ttl_sec,
            )

    def validate_session(
        self,
        db: Session,
        *,
        activation_token: str,
        device_id: str,
    ) -> dict[str, object]:
        """Re-validate an existing activation token against DB license and device state."""
        claims = self._auth.decode_activation_token(
            activation_token,
            expected_type="activation_access",
        )
        if claims.username != device_id:
            raise AuthorizationError(
                "Activation session does not match this device.",
                details={"reason": "device_mismatch"},
            )

        repo = ActivationRepository(db)
        license_row = repo.get_license(claims.sub)
        if license_row is None:
            raise AuthenticationError(
                "Activation license record no longer exists.",
                details={"reason": "invalid"},
            )
        self._ensure_license_usable(repo, license_row, device_id=device_id)

        binding = repo.get_device_binding(license_row.id, device_id)
        if binding is None or binding.status != "active":
            repo.record_audit_event(
                event_type="validation_failed",
                license_id=license_row.id,
                device_id=device_id,
                detail={"reason": "device_not_active"},
            )
            raise AuthorizationError(
                "This device activation was deactivated or revoked.",
                details={"reason": "revoked"},
            )

        now = _utcnow()
        binding.last_seen_at = now
        license_row.last_validated_at = now
        active_devices = repo.list_active_devices(license_row.id)
        repo.record_audit_event(
            event_type="validated",
            license_id=license_row.id,
            device_id=device_id,
            detail={"active_devices": len(active_devices)},
        )
        return self._build_activation_payload(
            license_row=license_row,
            device=binding,
            active_device_count=len(active_devices),
            activation_token=activation_token,
            refresh_token=None,
            expires_in_seconds=max(0, int(claims.exp - _utcnow().timestamp())),
        )

    def refresh_session(
        self,
        db: Session,
        *,
        refresh_token: str,
        device_id: str,
    ) -> dict[str, object]:
        """Refresh a device-bound activation session token if license and device stay active."""
        claims = self._auth.decode_activation_token(
            refresh_token,
            expected_type="activation_refresh",
        )
        if claims.username != device_id:
            raise AuthorizationError(
                "Refresh session does not match this device.",
                details={"reason": "device_mismatch"},
            )
        self._auth.consume_refresh_jti(claims.jti, claims.exp)

        repo = ActivationRepository(db)
        license_row = repo.get_license(claims.sub)
        if license_row is None:
            raise AuthenticationError(
                "Activation license record no longer exists.",
                details={"reason": "invalid"},
            )
        self._ensure_license_usable(repo, license_row, device_id=device_id)

        binding = repo.get_device_binding(license_row.id, device_id)
        if binding is None or binding.status != "active":
            raise AuthorizationError(
                "This device activation was deactivated or revoked.",
                details={"reason": "revoked"},
            )

        now = _utcnow()
        binding.last_seen_at = now
        license_row.last_validated_at = now
        active_devices = repo.list_active_devices(license_row.id)
        access_tok, ttl_sec, next_refresh = self._auth.create_activation_tokens(
            license_id=license_row.id,
            key_prefix=license_row.key_prefix,
            device_id=device_id,
        )
        return self._build_activation_payload(
            license_row=license_row,
            device=binding,
            active_device_count=len(active_devices),
            activation_token=access_tok,
            refresh_token=next_refresh,
            expires_in_seconds=ttl_sec,
        )

    def deactivate_device(
        self,
        db: Session,
        *,
        activation_token: str,
        device_id: str,
    ) -> dict[str, object]:
        """Allow an activated client device to sign out and unbind its device slot."""
        claims = self._auth.decode_activation_token(
            activation_token,
            expected_type="activation_access",
        )
        if claims.username != device_id:
            raise AuthorizationError(
                "Activation session does not match this device.",
                details={"reason": "device_mismatch"},
            )
        repo = ActivationRepository(db)
        license_row = repo.get_license(claims.sub)
        if license_row is None:
            raise NotFoundError("Activation license not found.")
        revoked = repo.revoke_device(license_row.id, device_id)
        repo.record_audit_event(
            event_type="device_deactivated",
            license_id=license_row.id,
            device_id=device_id,
            detail={"deactivated": revoked},
        )
        return {
            "deactivated": revoked,
            "license_id": license_row.id,
            "device_id": device_id,
            "message": "Device activation removed cleanly.",
        }

    def revoke_license(
        self,
        db: Session,
        *,
        license_id: str,
        actor_user_id: str,
        reason: str = "",
    ) -> ActivationLicense:
        repo = ActivationRepository(db)
        license_row = repo.get_license(license_id)
        if license_row is None:
            raise NotFoundError(f"Activation license '{license_id}' not found.")
        license_row.status = "revoked"
        license_row.revoked_at = _utcnow()
        repo.record_audit_event(
            event_type="revoked",
            license_id=license_row.id,
            actor_user_id=actor_user_id,
            detail={"reason": reason or "Admin revocation"},
        )
        return license_row

    def renew_license(
        self,
        db: Session,
        *,
        license_id: str,
        actor_user_id: str,
        expires_in_days: int | None,
        max_devices: int | None = None,
    ) -> ActivationLicense:
        repo = ActivationRepository(db)
        license_row = repo.get_license(license_id)
        if license_row is None:
            raise NotFoundError(f"Activation license '{license_id}' not found.")
        license_row.status = "active"
        license_row.revoked_at = None
        if expires_in_days is not None:
            license_row.expires_at = _utcnow() + timedelta(days=expires_in_days)
        if max_devices is not None:
            license_row.max_devices = max_devices
        repo.record_audit_event(
            event_type="renewed",
            license_id=license_row.id,
            actor_user_id=actor_user_id,
            detail={
                "expires_at": license_row.expires_at.isoformat()
                if license_row.expires_at
                else None,
                "max_devices": license_row.max_devices,
            },
        )
        return license_row

    def update_device_limit(
        self,
        db: Session,
        *,
        license_id: str,
        actor_user_id: str,
        max_devices: int,
    ) -> ActivationLicense:
        repo = ActivationRepository(db)
        license_row = repo.get_license(license_id)
        if license_row is None:
            raise NotFoundError(f"Activation license '{license_id}' not found.")
        license_row.max_devices = max_devices
        repo.record_audit_event(
            event_type="limit_updated",
            license_id=license_row.id,
            actor_user_id=actor_user_id,
            detail={"max_devices": max_devices},
        )
        return license_row

    def admin_revoke_device(
        self,
        db: Session,
        *,
        license_id: str,
        device_id: str,
        actor_user_id: str,
    ) -> bool:
        repo = ActivationRepository(db)
        license_row = repo.get_license(license_id)
        if license_row is None:
            raise NotFoundError(f"Activation license '{license_id}' not found.")
        if not repo.revoke_device(license_id, device_id):
            raise NotFoundError(f"Device '{device_id}' not bound to license '{license_id}'.")
        repo.record_audit_event(
            event_type="device_revoked",
            license_id=license_id,
            actor_user_id=actor_user_id,
            device_id=device_id,
            target_id=device_id,
            result="success",
            detail={"revoked_by": actor_user_id},
        )
        return True

    def suspend_license(
        self,
        db: Session,
        *,
        license_id: str,
        actor_user_id: str,
        reason: str = "",
    ) -> ActivationLicense:
        repo = ActivationRepository(db)
        license_row = repo.get_license(license_id)
        if license_row is None:
            raise NotFoundError(f"Activation license '{license_id}' not found.")
        license_row.status = "suspended"
        repo.record_audit_event(
            event_type="suspended",
            license_id=license_row.id,
            actor_user_id=actor_user_id,
            target_id=license_row.id,
            result="success",
            detail={"reason": reason or "Suspended by administrator"},
        )
        return license_row

    def restore_license(
        self,
        db: Session,
        *,
        license_id: str,
        actor_user_id: str,
    ) -> ActivationLicense:
        repo = ActivationRepository(db)
        license_row = repo.get_license(license_id)
        if license_row is None:
            raise NotFoundError(f"Activation license '{license_id}' not found.")
        license_row.status = "active"
        license_row.revoked_at = None
        repo.record_audit_event(
            event_type="restored",
            license_id=license_row.id,
            actor_user_id=actor_user_id,
            target_id=license_row.id,
            result="success",
            detail={"restored_by": actor_user_id},
        )
        return license_row

    def expire_license(
        self,
        db: Session,
        *,
        license_id: str,
        actor_user_id: str,
    ) -> ActivationLicense:
        repo = ActivationRepository(db)
        license_row = repo.get_license(license_id)
        if license_row is None:
            raise NotFoundError(f"Activation license '{license_id}' not found.")
        license_row.status = "expired"
        license_row.expires_at = _utcnow()
        repo.record_audit_event(
            event_type="expired",
            license_id=license_row.id,
            actor_user_id=actor_user_id,
            target_id=license_row.id,
            result="success",
            detail={"expired_by": actor_user_id},
        )
        return license_row

    def reset_license_devices(
        self,
        db: Session,
        *,
        license_id: str,
        actor_user_id: str,
    ) -> int:
        repo = ActivationRepository(db)
        license_row = repo.get_license(license_id)
        if license_row is None:
            raise NotFoundError(f"Activation license '{license_id}' not found.")
        count = repo.reset_license_devices(license_id)
        repo.record_audit_event(
            event_type="device_reset",
            license_id=license_id,
            actor_user_id=actor_user_id,
            target_id=license_id,
            result="success",
            detail={"reset_count": count},
        )
        return count

    @staticmethod
    def _build_activation_payload(
        *,
        license_row: ActivationLicense,
        device: ActivationDevice,
        active_device_count: int,
        activation_token: str,
        refresh_token: str | None,
        expires_in_seconds: int,
    ) -> dict[str, object]:
        return {
            "activated": True,
            "license_id": license_row.id,
            "key_prefix": license_row.key_prefix,
            "label": license_row.label,
            "status": license_row.status,
            "device_id": device.device_id,
            "device_label": device.device_label,
            "active_device_count": active_device_count,
            "max_devices": license_row.max_devices,
            "expires_at": license_row.expires_at,
            "activation_token": activation_token,
            "refresh_token": refresh_token,
            "expires_in_seconds": expires_in_seconds,
        }
