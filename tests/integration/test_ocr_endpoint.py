"""Integration tests for POST /api/v1/ocr upload validation, extraction, and cleanup."""

from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from practicevision.backend.main import create_app
from practicevision.core.config import AppSettings
from practicevision.vision.ocr_engine import OCRPipeline
from practicevision.vision.reading_order import OCRBlock
from tests.fixtures.ocr_fixtures import StubOCREngine, create_practice_screenshot


def _auth_headers(client: TestClient) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": "ocruser@example.com",
            "username": "ocruser",
            "password": "StrongPassword123!",
        },
    )
    assert resp.status_code == 201
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_ocr_endpoint_extracts_parses_and_cleans_temp_files(tmp_path: Path) -> None:
    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'ocr_api.db').as_posix()}",
        jwt_secret_key="ocr-endpoint-integration-test-secret-32chars",
        rate_limit_backend="memory",
    )
    stub = StubOCREngine(
        [
            OCRBlock(text="Save & Next", confidence=0.95, bbox=(30, 15, 200, 38)),
            OCRBlock(text="Question Palette", confidence=0.95, bbox=(30, 44, 240, 68)),
            OCRBlock(text="Q2. Find 15% of 200.", confidence=0.94, bbox=(30, 95, 300, 120)),
            OCRBlock(text="(A) 25", confidence=0.92, bbox=(30, 140, 120, 165)),
            OCRBlock(text="(B) 30", confidence=0.96, bbox=(30, 175, 120, 200)),
        ]
    )
    app = create_app(
        settings,
        ocr_pipeline=OCRPipeline(engines=[stub]),
        init_schema=True,
    )
    img_path = create_practice_screenshot(tmp_path / "upload_q2.png")

    with TestClient(app) as client:
        # Unauthenticated request rejected
        with img_path.open("rb") as fh:
            unauth = client.post("/api/v1/ocr", files={"file": ("upload_q2.png", fh, "image/png")})
        assert unauth.status_code == 401

        headers = _auth_headers(client)

        # Unsupported extension rejected
        bad = client.post(
            "/api/v1/ocr",
            headers=headers,
            files={"file": ("notes.txt", b"hello world", "text/plain")},
        )
        assert bad.status_code == 400

        # Valid upload succeeds and does not retain screenshot
        before_tmp = set(Path(tempfile.gettempdir()).glob("tmp*.png"))
        with img_path.open("rb") as fh:
            resp = client.post(
                "/api/v1/ocr",
                headers=headers,
                data={"adapter_name": "auto", "engine": "auto"},
                files={"file": ("upload_q2.png", fh, "image/png")},
            )
        after_tmp = set(Path(tempfile.gettempdir()).glob("tmp*.png"))
        assert resp.status_code == 200
        body = resp.json()
        assert body["screenshot_retained"] is False
        assert body["adapter_match"]["adapter_name"] == "hitbullseye_practice"
        assert body["parsed_question"]["question_number"] == "2"
        assert len(body["parsed_question"]["options"]) == 2
        assert after_tmp == before_tmp


def test_ocr_endpoint_returns_503_when_no_engine_available(tmp_path: Path) -> None:
    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'ocr_unavail.db').as_posix()}",
        jwt_secret_key="ocr-unavailable-test-secret-32chars",
        rate_limit_backend="memory",
    )
    app = create_app(
        settings,
        ocr_pipeline=OCRPipeline(engines=[StubOCREngine([], available=False)]),
        init_schema=True,
    )
    img_path = create_practice_screenshot(tmp_path / "q.png")
    with TestClient(app) as client:
        headers = _auth_headers(client)
        with img_path.open("rb") as fh:
            resp = client.post(
                "/api/v1/ocr",
                headers=headers,
                files={"file": ("q.png", fh, "image/png")},
            )
        assert resp.status_code == 503
        assert resp.json()["error"]["code"] == "OCR_ENGINE_ERROR"
