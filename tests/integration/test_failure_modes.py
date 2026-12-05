"""Phase 6 failure-mode integration tests covering all degraded/error scenarios."""

from __future__ import annotations

from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from practicevision.ai.openai_provider import OpenAIProvider
from practicevision.ai.provider import ProviderRegistry
from practicevision.backend.main import create_app
from practicevision.core.config import AppSettings
from practicevision.question_engine.parser import parse_question_text
from practicevision.vision.ocr_engine import OCRPipeline
from practicevision.vision.reading_order import OCRBlock
from tests.fixtures.ocr_fixtures import StubOCREngine, create_practice_screenshot


def _register(client: TestClient) -> dict[str, str]:
    r = client.post(
        "/api/v1/auth/register",
        json={"email": "fm@example.com", "username": "fmuser", "password": "StrongPassword123!"},
    )
    assert r.status_code == 201
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_ai_provider_unavailable_and_low_confidence_ocr_abstention(tmp_path: Path) -> None:
    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'fm1.db').as_posix()}",
        jwt_secret_key="failure-mode-test-signing-secret-32chars",
        rate_limit_backend="memory",
    )
    failing_openai = OpenAIProvider(
        api_key="sk-test",
        max_retries=0,
        transport=httpx.MockTransport(lambda req: httpx.Response(503, json={"error": "down"})),
    )
    app = create_app(
        settings,
        provider_registry=ProviderRegistry([failing_openai], default_provider="openai"),
        init_schema=True,
    )
    with TestClient(app) as client:
        headers = _register(client)

        # 1. Low-confidence OCR abstains cleanly without hitting provider
        low_q = parse_question_text("Q1. Find x.\n(A) 1\n(B) 2", ocr_confidence=0.40)
        assert low_q.needs_human_review is True
        abstain_resp = client.post(
            "/api/v1/practice/explain",
            headers=headers,
            json={"question": low_q.model_dump(mode="json")},
        )
        assert abstain_resp.status_code == 200
        assert abstain_resp.json()["explanation"]["abstained"] is True

        # 2. High-confidence question with unavailable AI provider returns 502
        good_q = parse_question_text("Q1. Find 2 + 2.\n(A) 3\n(B) 4", ocr_confidence=0.95)
        fail_resp = client.post(
            "/api/v1/practice/explain",
            headers=headers,
            json={"question": good_q.model_dump(mode="json"), "provider": "openai"},
        )
        assert fail_resp.status_code == 502
        assert fail_resp.json()["error"]["code"] == "PROVIDER_ERROR"


def test_database_unavailable_returns_503_on_ready(tmp_path: Path) -> None:
    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'db_down.db').as_posix()}",
        jwt_secret_key="db-down-test-signing-secret-32chars",
        rate_limit_backend="memory",
    )
    app = create_app(settings, init_schema=True)
    with TestClient(app) as client:
        # Force engine failure to simulate unreachable database
        app.state.container.engine.dispose()

        def _broken_session():
            raise OSError("Database connection refused")

        app.state.container.session_factory = _broken_session
        resp = client.get("/api/v1/ready")
        assert resp.status_code == 503
        assert "Database readiness check failed" in resp.json()["detail"]


def test_database_query_failure_inside_ready_returns_503(tmp_path: Path) -> None:
    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'db_qfail.db').as_posix()}",
        jwt_secret_key="db-qfail-test-signing-secret-32chars",
        rate_limit_backend="memory",
    )
    app = create_app(settings, init_schema=True)
    with TestClient(app) as client:

        class _BrokenDB:
            def execute(self, *_args, **_kwargs):
                raise RuntimeError("DB query failed")

            def commit(self) -> None:
                pass

            def rollback(self) -> None:
                pass

            def close(self) -> None:
                pass

        app.state.container.session_factory = lambda: _BrokenDB()
        resp = client.get("/api/v1/ready")
        assert resp.status_code == 503
        assert "Database readiness check failed" in resp.json()["detail"]


def test_invalid_auth_and_ocr_unavailable_modes(tmp_path: Path) -> None:
    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'auth_ocr.db').as_posix()}",
        jwt_secret_key="auth-ocr-test-signing-secret-32chars",
        rate_limit_backend="memory",
    )
    app = create_app(
        settings,
        ocr_pipeline=OCRPipeline(
            engines=[
                StubOCREngine(
                    [OCRBlock(text="x", confidence=0.9, bbox=(0, 0, 10, 10))], available=False
                )
            ]
        ),
        init_schema=True,
    )
    img = create_practice_screenshot(tmp_path / "s.png")
    with TestClient(app) as client:
        headers = _register(client)
        bad_login = client.post(
            "/api/v1/auth/login",
            json={"username_or_email": "fmuser", "password": "WrongPassword!"},
        )
        assert bad_login.status_code == 401

        with img.open("rb") as fh:
            ocr_resp = client.post(
                "/api/v1/ocr",
                headers=headers,
                files={"file": ("s.png", fh, "image/png")},
            )
        assert ocr_resp.status_code == 503
