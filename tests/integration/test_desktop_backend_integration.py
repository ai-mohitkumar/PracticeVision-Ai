"""Desktop-to-backend integration tests preserving local offline prototype fallback."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from practicevision.ai.openai_provider import OpenAIProvider
from practicevision.ai.provider import ProviderRegistry
from practicevision.backend.main import create_app
from practicevision.core.config import AppSettings
from practicevision.desktop.main_window import MainWindow
from practicevision.desktop.services.backend_client import BackendAPIClient
from practicevision.desktop.services.ocr_workflow import OCRWorkflowService
from practicevision.desktop.viewmodels.practice_vm import PracticeViewModel
from practicevision.desktop.views.explanation_view import ExplanationView
from practicevision.vision.ocr_engine import OCRPipeline
from practicevision.vision.reading_order import OCRBlock
from tests.fixtures.ocr_fixtures import StubOCREngine, create_practice_screenshot


class _TestClientTransport(httpx.BaseTransport):
    """Bridges synchronous httpx.Client calls from desktop worker directly to FastAPI TestClient."""

    def __init__(self, test_client: TestClient) -> None:
        self._client = test_client

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("ascii")
        resp = self._client.request(
            method=request.method,
            url=path,
            headers=dict(request.headers),
            content=request.content,
        )
        return httpx.Response(
            status_code=resp.status_code,
            headers=dict(resp.headers),
            content=resp.content,
        )


def test_desktop_explanation_workflow_online_and_offline(qtbot, tmp_path: Path) -> None:
    ai_json = json.dumps(
        {
            "relevant_concepts": ["Average Speed"],
            "explanation": "120 km / 2 hours = 60 km/h.",
            "solution_steps": ["Compute 120 / 2."],
            "final_answer": "C",
            "confidence": 0.93,
            "uncertainty_notes": [],
            "abstained": False,
            "abstention_reason": None,
        }
    )
    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'desktop_int.db').as_posix()}",
        local_sessions_path=tmp_path / "sessions.json",
        jwt_secret_key="desktop-integration-test-secret-32chars",
        backend_api_url="http://testserver/api/v1",
    )
    registry = ProviderRegistry(
        [
            OpenAIProvider(
                api_key="sk-mock",
                transport=httpx.MockTransport(
                    lambda req: httpx.Response(
                        200,
                        json={
                            "choices": [{"message": {"content": ai_json}}],
                            "usage": {
                                "prompt_tokens": 40,
                                "completion_tokens": 20,
                                "total_tokens": 60,
                            },
                        },
                    )
                ),
            )
        ],
        default_provider="openai",
    )
    app = create_app(settings, provider_registry=registry, init_schema=True)

    with TestClient(app) as tc:
        backend_client = BackendAPIClient(
            settings.backend_api_url,
            transport=_TestClientTransport(tc),
        )
        stub_ocr = StubOCREngine(
            [
                OCRBlock(
                    text="Q1. A train travels 120 km in 2 hours. Find its speed.",
                    confidence=0.95,
                    bbox=(20, 20, 400, 50),
                ),
                OCRBlock(text="(A) 40 km/h", confidence=0.95, bbox=(20, 70, 140, 95)),
                OCRBlock(text="(B) 50 km/h", confidence=0.95, bbox=(20, 100, 140, 125)),
                OCRBlock(text="(C) 60 km/h", confidence=0.95, bbox=(20, 130, 140, 155)),
            ]
        )
        service = OCRWorkflowService(
            settings,
            ocr_pipeline=OCRPipeline(engines=[stub_ocr]),
            backend_client=backend_client,
        )
        vm = PracticeViewModel(service)
        window = MainWindow(vm)
        qtbot.addWidget(window)

        screenshot = create_practice_screenshot(tmp_path / "q1.png")
        vm.load_screenshot(str(screenshot))
        with qtbot.waitSignal(vm.ocr_completed, timeout=5000):
            vm.run_ocr()

        # Register account via Qt ViewModel background worker
        with qtbot.waitSignal(vm.auth_changed, timeout=5000):
            vm.register_backend("learner@example.com", "learner1", "StrongPassword123!")
        assert backend_client.is_authenticated is True

        # Request explanation via Qt ViewModel -> FastAPI backend
        window.navigate_to("explanation")
        exp_view = window._stack.currentWidget()
        assert isinstance(exp_view, ExplanationView)

        with qtbot.waitSignal(vm.explanation_completed, timeout=5000):
            vm.request_explanation("openai")

        assert vm.current_explanation is not None
        assert vm.current_explanation.final_answer == "C"
        assert "Backend Connected" in exp_view._mode_badge.text()
        assert "60 km/h" in exp_view._explanation_lbl.text()

    # Now verify graceful local prototype fallback when backend is unreachable
    offline_client = BackendAPIClient(
        "http://127.0.0.1:59999/api/v1",
        transport=httpx.MockTransport(
            lambda req: (_ for _ in ()).throw(httpx.ConnectError("Connection refused"))
        ),
    )
    offline_service = OCRWorkflowService(settings, backend_client=offline_client)
    offline_vm = PracticeViewModel(offline_service)
    offline_vm.apply_corrected_text("Q1. Find 2 + 2.\n(A) 3\n(B) 4")
    with qtbot.waitSignal(offline_vm.explanation_completed, timeout=5000):
        offline_vm.request_explanation("auto")

    assert offline_vm.current_explanation is not None
    assert offline_vm.current_explanation.abstained is True
    assert offline_vm.current_explanation.provider_name == "local-prototype"
