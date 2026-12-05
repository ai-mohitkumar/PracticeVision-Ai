"""Security audit verification tests for redaction, uploads, JWT, headers, and prod mode."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from practicevision.backend.main import create_app
from practicevision.backend.services.auth_service import AuthService, resolve_jwt_secret
from practicevision.core.config import AppSettings
from practicevision.core.exceptions import (
    AuthenticationError,
    ConfigurationError,
    ImageValidationError,
)
from practicevision.core.logging import redact_sensitive_text
from practicevision.vision.preprocessing import validate_image_path


def test_redaction_covers_openai_gemini_hf_and_db_passwords() -> None:
    raw = (
        "nvidia=nvapi-DummyNvidiaKeyValue1234567890123 "
        "openai=sk-proj1234567890abcdef "
        "gemini=AIzaSyDummyGeminiKeyValue1234567890123 "
        "hf=hf_AbCdEfGhIjKlMnOpQrStUvWxYz "
        "db=postgresql+psycopg://pvuser:SuperSecretDbPass@postgres:5432/practicevision"
    )
    scrubbed = redact_sensitive_text(raw)
    assert "nvapi-DummyNvidiaKeyValue1234567890123" not in scrubbed
    assert "sk-proj1234567890abcdef" not in scrubbed
    assert "AIzaSyDummyGeminiKeyValue1234567890123" not in scrubbed
    assert "hf_AbCdEfGhIjKlMnOpQrStUvWxYz" not in scrubbed
    assert "SuperSecretDbPass" not in scrubbed


def test_jwt_hardening_algorithm_length_and_claims() -> None:
    with pytest.raises(ConfigurationError, match="Unsupported JWT algorithm"):
        resolve_jwt_secret(AppSettings(app_env="development", jwt_algorithm="none"))

    with pytest.raises(ConfigurationError, match="at least 32 characters"):
        resolve_jwt_secret(AppSettings(app_env="production", jwt_secret_key="too-short"))

    cfg = AppSettings(
        app_env="production",
        jwt_secret_key="x" * 40,
    )
    auth = AuthService(cfg)
    token, _ = auth.create_access_token(user_id="u1", username="alice", role="user")
    claims = auth.decode_access_token(token)
    assert claims.sub == "u1"

    # Reject token minted without expected issuer/audience
    import jwt

    forged = jwt.encode(
        {"sub": "u1", "username": "alice", "role": "user", "exp": 9999999999},
        cfg.jwt_secret_key,
        algorithm="HS256",
    )
    with pytest.raises(AuthenticationError):
        auth.decode_access_token(forged)


def test_decompression_bomb_pixel_limit_rejected(tmp_path: Path, monkeypatch) -> None:
    img_path = tmp_path / "normal.png"
    Image.new("RGB", (200, 200), (255, 255, 255)).save(img_path)

    import practicevision.vision.preprocessing as prep_mod

    monkeypatch.setattr(prep_mod, "MAX_IMAGE_PIXELS", 10_000)
    with pytest.raises(ImageValidationError, match="pixel count"):
        validate_image_path(img_path)


def test_security_headers_and_production_docs_disabled(tmp_path: Path) -> None:
    settings = AppSettings(
        app_env="production",
        database_url=f"sqlite:///{(tmp_path / 'prod_sec.db').as_posix()}",
        jwt_secret_key="a-very-strong-production-secret-key-32plus",
        rate_limit_backend="memory",
    )
    app = create_app(settings, init_schema=True)
    with TestClient(app) as client:
        health = client.get("/api/v1/health")
        assert health.status_code == 200
        assert health.headers["X-Content-Type-Options"] == "nosniff"
        assert health.headers["X-Frame-Options"] == "DENY"
        assert health.headers["Referrer-Policy"] == "no-referrer"
        assert health.headers["Cache-Control"] == "no-store"

        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404
