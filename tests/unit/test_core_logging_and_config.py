"""Unit tests for core settings, logging redaction, and typed exceptions."""

from __future__ import annotations

import logging

from practicevision.backend.services.auth_service import resolve_jwt_secret
from practicevision.core.config import AppSettings
from practicevision.core.exceptions import (
    ConfigurationError,
    ImageValidationError,
    PracticeVisionError,
)
from practicevision.core.logging import RedactingFilter, redact_sensitive_text


def test_settings_privacy_defaults() -> None:
    cfg = AppSettings(app_env="test")
    assert cfg.store_screenshots_by_default is False
    assert cfg.redact_logs is True
    assert cfg.max_upload_bytes == cfg.max_upload_size_mb * 1024 * 1024


def test_redacting_filter_scrubs_secrets() -> None:
    sample = "Calling provider with api_key=sk-abc1234567890xyz and Bearer eyJhbGciOiJIUzI1NiJ9"
    redacted = redact_sensitive_text(sample)
    assert "sk-abc1234567890xyz" not in redacted
    assert "eyJhbGciOiJIUzI1NiJ9" not in redacted

    filt = RedactingFilter()
    record = logging.LogRecord(
        name="practicevision.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="token=%s",
        args=("sk-supersecret123456",),
        exc_info=None,
    )
    assert filt.filter(record) is True
    assert "sk-supersecret123456" not in record.getMessage()


def test_typed_exception_hierarchy() -> None:
    err = ImageValidationError("bad file", details={"suffix": ".txt"})
    assert isinstance(err, PracticeVisionError)
    assert err.code == "IMAGE_VALIDATION_ERROR"
    assert err.details["suffix"] == ".txt"


def test_production_requires_explicit_jwt_secret() -> None:
    import pytest

    prod_cfg = AppSettings(app_env="production", jwt_secret_key="")
    with pytest.raises(ConfigurationError):
        resolve_jwt_secret(prod_cfg)

    dev_cfg = AppSettings(app_env="development", jwt_secret_key="")
    secret = resolve_jwt_secret(dev_cfg)
    assert len(secret) >= 32
