"""Phase 19 tests for readiness semantics, hybrid OCR fallback, and reproducibility manifest."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from practicevision.backend.main import create_app
from practicevision.backend.services.rate_limiter import RedisSlidingWindowRateLimiter
from practicevision.core.config import AppSettings
from practicevision.core.exceptions import OCREngineError
from practicevision.desktop.services.backend_client import BackendAPIClient
from practicevision.desktop.services.ocr_workflow import OCRWorkflowService
from practicevision.vision.confidence import ConfidenceReport
from practicevision.vision.ocr_engine import OCRPipeline, OCRPipelineResult
from practicevision.vision.reading_order import OCRBlock

_BUILD_SCRIPT_PATH = Path(__file__).resolve().parents[2] / "packaging" / "build_windows.py"
_SPEC = importlib.util.spec_from_file_location("pv_build_windows_p19", _BUILD_SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_BUILD_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_BUILD_MOD)


class _UnreachableRedisClient:
    def ping(self) -> bool:
        raise ConnectionError("Redis unreachable")


class _EmptyOCRPipeline(OCRPipeline):
    def available_engines(self) -> list[str]:
        return []


class _BackendTestOCRPipeline(OCRPipeline):
    def available_engines(self) -> list[str]:
        return ["stub_server_ocr"]

    def run_on_image(self, image_path: Path | str, **_kwargs) -> OCRPipelineResult:
        _ = image_path
        text = "Q1. What is 5 + 5?\n(A) 9\n(B) 10"
        return OCRPipelineResult(
            engine_name="stub_server_ocr",
            full_text=text,
            blocks=[OCRBlock(text=text, confidence=0.97, bbox=(10, 10, 200, 90))],
            confidence=ConfidenceReport(
                mean_confidence=0.97,
                min_confidence=0.97,
                block_count=1,
                low_confidence_count=0,
            ),
            image_width=240,
            image_height=120,
        )


def test_readiness_semantics_for_auto_fallback_and_prod_503(tmp_path: Path) -> None:
    # Development 'auto' with down Redis -> ready=200 but backend_name accurately shows memory-fallback
    dev_cfg = AppSettings(
        app_env="development",
        database_url=f"sqlite:///{(tmp_path / 'dev_ready.db').as_posix()}",
        rate_limit_backend="auto",
    )
    dev_app = create_app(dev_cfg, init_schema=True)
    dev_app.state.container.rate_limiter = RedisSlidingWindowRateLimiter(
        redis_url="redis://localhost:6379/0",
        require_redis=False,
        redis_client=_UnreachableRedisClient(),
    )
    with TestClient(dev_app) as client:
        resp = client.get("/api/v1/ready")
        assert resp.status_code == 200
        body = resp.json()
        assert body["redis"] == "degraded-fallback"
        assert body["rate_limiter_backend"] == "memory-fallback"

    # Production with down Redis ('auto' or 'redis') -> MUST return 503 Service Unavailable
    prod_cfg = AppSettings(
        app_env="production",
        jwt_secret_key="q" * 48,
        database_url=f"sqlite:///{(tmp_path / 'prod_ready.db').as_posix()}",
        rate_limit_backend="auto",
    )
    prod_app = create_app(prod_cfg, init_schema=True)
    prod_app.state.container.rate_limiter = RedisSlidingWindowRateLimiter(
        redis_url="redis://localhost:6379/0",
        require_redis=False,
        redis_client=_UnreachableRedisClient(),
    )
    with TestClient(prod_app) as client:
        resp = client.get("/api/v1/ready")
        assert resp.status_code == 503


def test_ocr_hybrid_fallback_and_actionable_diagnostics(tmp_path: Path) -> None:
    img_path = tmp_path / "sample_q.png"
    img = Image.new("RGB", (240, 120), (255, 255, 255))
    ImageDraw.Draw(img).text((10, 20), "Q1. 5 + 5 = ?", fill=(0, 0, 0))
    img.save(img_path)

    # 1. Unauthenticated workstation without local OCR engines gets clear guidance
    offline_cfg = AppSettings(app_env="test", ocr_enable_backend_fallback=True)
    offline_wf = OCRWorkflowService(offline_cfg, ocr_pipeline=_EmptyOCRPipeline())
    assert "backend-ocr-fallback" in offline_wf.describe_ocr_strategy()
    with pytest.raises(OCREngineError, match="Install Tesseract OCR"):
        offline_wf.process_screenshot(img_path)

    # 2. Authenticated workstation delegates cleanly to backend /api/v1/ocr
    api_cfg = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'ocr_fb.db').as_posix()}",
        jwt_secret_key="phase19-ocr-fallback-secret-key-32chars",
        rate_limit_backend="memory",
        ocr_enable_backend_fallback=True,
    )
    app = create_app(api_cfg, ocr_pipeline=_BackendTestOCRPipeline(), init_schema=True)
    with TestClient(app) as client:
        reg = client.post(
            "/api/v1/auth/register",
            json={"email": "ocr@example.com", "username": "ocr_user", "password": "Password123!"},
        )
        assert reg.status_code == 201
        token = reg.json()["access_token"]

        def _forward(request: httpx.Request) -> httpx.Response:
            resp = client.request(
                request.method,
                request.url.raw_path.decode("ascii"),
                headers=dict(request.headers),
                content=request.read(),
            )
            return httpx.Response(
                resp.status_code,
                headers=dict(resp.headers),
                content=resp.content,
            )

        desktop_client = BackendAPIClient(
            "http://testserver/api/v1",
            transport=httpx.MockTransport(_forward),
        )
        desktop_client.set_access_token(token, username="ocr_user")

        wf = OCRWorkflowService(
            api_cfg,
            ocr_pipeline=_EmptyOCRPipeline(),
            backend_client=desktop_client,
        )
        out = wf.process_screenshot(img_path)
        assert out.ocr_result.engine_name == "stub_server_ocr"
        assert "5 + 5" in out.parsed_question.stem


def test_release_manifest_includes_reproducibility_fields(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist"
    (dist_dir / "PracticeVisionAI").mkdir(parents=True)
    (dist_dir / "PracticeVisionAI" / "PracticeVisionAI.exe").write_bytes(b"MZ-test")

    manifest_path = _BUILD_MOD.write_release_manifest(dist_dir, build_target="desktop")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert "source_commit" in data
    assert data["build_environment"]["python_version"]
    assert data["build_environment"]["build_target"] == "desktop"
    assert data["ocr_distribution_strategy"] == (
        "hybrid-external-tesseract-plus-authenticated-backend-ocr"
    )
    assert data["authenticode_signed"] is False
