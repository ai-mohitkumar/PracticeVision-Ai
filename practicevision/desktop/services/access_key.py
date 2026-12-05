"""Salted PBKDF2-HMAC-SHA256 local startup access key management."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from datetime import UTC, datetime
from pathlib import Path

from practicevision.core.logging import get_logger

logger = get_logger("desktop.services.access_key")

_PBKDF2_ITERATIONS = 200_000
MIN_ACCESS_KEY_LENGTH = 4


class AccessKeyStore:
    """Stores and verifies a user-configured startup access key hash (never plaintext)."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    def is_configured(self) -> bool:
        """Return True if a valid hashed access key record exists on disk."""
        return self._read_record() is not None

    def set_access_key(self, raw_key: str) -> None:
        """Hash and persist a new user-defined startup access key."""
        cleaned = raw_key.strip()
        if len(cleaned) < MIN_ACCESS_KEY_LENGTH:
            raise ValueError(
                f"Access key must be at least {MIN_ACCESS_KEY_LENGTH} characters long."
            )
        salt = secrets.token_bytes(16)
        digest = hashlib.pbkdf2_hmac(
            "sha256",
            cleaned.encode("utf-8"),
            salt,
            _PBKDF2_ITERATIONS,
        )
        payload = {
            "version": 1,
            "algorithm": "pbkdf2_sha256",
            "iterations": _PBKDF2_ITERATIONS,
            "salt_hex": salt.hex(),
            "hash_hex": digest.hex(),
            "updated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def verify(self, candidate: str) -> bool:
        """Verify candidate against stored hash using constant-time comparison."""
        record = self._read_record()
        if record is None:
            return False
        try:
            salt = bytes.fromhex(str(record["salt_hex"]))
            expected_hex = str(record["hash_hex"])
            raw_iter = record.get("iterations", _PBKDF2_ITERATIONS)
            iterations = int(raw_iter) if isinstance(raw_iter, int | str) else _PBKDF2_ITERATIONS
        except (KeyError, TypeError, ValueError):
            return False

        derived = hashlib.pbkdf2_hmac(
            "sha256",
            candidate.strip().encode("utf-8"),
            salt,
            iterations,
        ).hex()
        return hmac.compare_digest(derived, expected_hex)

    def clear(self) -> None:
        """Remove stored access key lock so first-run setup or direct unlock applies."""
        self._path.unlink(missing_ok=True)

    def _read_record(self) -> dict[str, object] | None:
        if not self._path.is_file():
            return None
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Ignoring unreadable access key file %s: %s", self._path, exc)
            return None
        if not isinstance(data, dict):
            return None
        if "salt_hex" not in data or "hash_hex" not in data:
            return None
        return data


def bootstrap_access_key_from_env(store: AccessKeyStore) -> None:
    """Optionally seed an initial access key from PV_ACCESS_KEY when none exists yet."""
    if store.is_configured():
        return
    env_key = os.environ.get("PV_ACCESS_KEY", "").strip()
    if len(env_key) >= MIN_ACCESS_KEY_LENGTH:
        store.set_access_key(env_key)
