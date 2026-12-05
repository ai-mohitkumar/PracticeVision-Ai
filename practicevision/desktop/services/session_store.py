"""DPAPI-encrypted local auth session store for the Windows desktop client.

Only stores genuine backend-issued JWT access/refresh tokens after explicit
login or registration, protected with Windows CryptProtectData (current user
scope). Plaintext fallback is never written to disk.
"""

from __future__ import annotations

import ctypes
import json
import sys
from ctypes import wintypes
from pathlib import Path

from pydantic import BaseModel

from practicevision.core.logging import get_logger

logger = get_logger("desktop.services.session_store")

_CRYPTPROTECT_UI_FORBIDDEN = 0x1


class PersistedAuthSession(BaseModel):
    """Encrypted-at-rest representation of an authenticated backend session."""

    username: str
    access_token: str
    refresh_token: str | None = None
    expires_at: float | None = None


class PersistedActivationSession(BaseModel):
    """Encrypted-at-rest device activation state (never stores plaintext activation keys)."""

    license_id: str
    key_prefix: str
    label: str
    status: str
    device_id: str
    device_label: str
    active_device_count: int
    max_devices: int
    expires_at: str | None = None
    activation_token: str
    refresh_token: str | None = None
    validated_at: float | None = None


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _dpapi_available() -> bool:
    return sys.platform == "win32" and hasattr(ctypes, "windll")


def _dpapi_protect(raw: bytes) -> bytes:
    if not _dpapi_available():
        raise RuntimeError("Windows DPAPI is unavailable on this platform.")
    crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    buf = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
    in_blob = _DataBlob(len(raw), buf)
    out_blob = _DataBlob()
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "PracticeVisionAI Desktop Session",
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("CryptProtectData failed to encrypt desktop session.")
    try:
        return bytes(ctypes.string_at(out_blob.pbData, out_blob.cbData))
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(encrypted: bytes) -> bytes:
    if not _dpapi_available():
        raise RuntimeError("Windows DPAPI is unavailable on this platform.")
    crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    buf = (ctypes.c_ubyte * len(encrypted)).from_buffer_copy(encrypted)
    in_blob = _DataBlob(len(encrypted), buf)
    out_blob = _DataBlob()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("CryptUnprotectData failed to decrypt desktop session.")
    try:
        return bytes(ctypes.string_at(out_blob.pbData, out_blob.cbData))
    finally:
        kernel32.LocalFree(out_blob.pbData)


class _DpapiModelStore[TModel: BaseModel]:
    """Shared DPAPI-protected JSON store for desktop session/activation models."""

    def __init__(self, path: Path, model_cls: type[TModel]) -> None:
        self._path = path
        self._model_cls = model_cls

    @property
    def path(self) -> Path:
        return self._path

    def save(self, record: TModel) -> bool:
        """Encrypt and persist record; returns False if DPAPI is unavailable."""
        if not _dpapi_available():
            logger.info("Skipping DPAPI persistence: unavailable on %s", sys.platform)
            return False
        payload = json.dumps(record.model_dump(mode="json")).encode("utf-8")
        try:
            encrypted = _dpapi_protect(payload)
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_bytes(encrypted)
            return True
        except OSError as exc:
            logger.warning("Failed to persist DPAPI store %s: %s", self._path, exc)
            return False

    def load(self) -> TModel | None:
        """Load and decrypt record, clearing corrupted files safely."""
        if not _dpapi_available() or not self._path.exists():
            return None
        try:
            encrypted = self._path.read_bytes()
            raw = _dpapi_unprotect(encrypted)
            return self._model_cls.model_validate_json(raw.decode("utf-8"))
        except (OSError, ValueError, RuntimeError) as exc:
            logger.warning("Clearing unreadable persisted DPAPI file %s: %s", self._path, exc)
            self.clear()
            return None

    def clear(self) -> None:
        """Remove any persisted encrypted file from disk."""
        try:
            if self._path.exists():
                self._path.unlink()
        except OSError as exc:
            logger.warning("Failed to delete persisted file %s: %s", self._path, exc)


class DesktopSessionStore(_DpapiModelStore[PersistedAuthSession]):
    """Stores and loads DPAPI-encrypted backend JWT session state."""

    def __init__(self, path: Path) -> None:
        super().__init__(path, PersistedAuthSession)


class ActivationSessionStore(_DpapiModelStore[PersistedActivationSession]):
    """Stores and loads DPAPI-encrypted device activation tokens."""

    def __init__(self, path: Path) -> None:
        super().__init__(path, PersistedActivationSession)
