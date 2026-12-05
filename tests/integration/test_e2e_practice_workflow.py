"""Phase 14 full end-to-end authorized practice workflow test (online + offline)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from PySide6.QtWidgets import QMessageBox

from practicevision.ai.openai_provider import OpenAIProvider
from practicevision.ai.provider import ProviderRegistry
from practicevision.backend.main import create_app
from practicevision.core.config import AppSettings
from practicevision.desktop.main_window import MainWindow
from practicevision.desktop.services.backend_client import BackendAPIClient
from practicevision.desktop.services.ocr_workflow import OCRWorkflowService
from practicevision.desktop.viewmodels.practice_vm import PracticeViewModel
from practicevision.desktop.views.api_status_view import APIStatusView
from practicevision.desktop.views.history_view import SessionHistoryView
from practicevision.desktop.views.import_ocr_view import ImportOCRView
from practicevision.desktop.views.question_review_view import QuestionReviewView
from practicevision.vision.ocr_engine import OCRPipeline
from practicevision.vision.reading_order import OCRBlock
from tests.fixtures.ocr_fixtures import StubOCREngine, create_practice_screenshot


class _BridgeTransport(httpx.BaseTransport):
    def __init__(self, tc: TestClient) -> None:
        self._tc = tc

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("ascii")
        r = self._tc.request(
            method=request.method,
            url=path,
            headers=dict(request.headers),
            content=request.content,
        )
        return httpx.Response(status_code=r.status_code, headers=dict(r.headers), content=r.content)


def test_e2e_10_step_practice_workflow(qtbot, tmp_path: Path) -> None:
    explain_json = json.dumps(
        {
            "relevant_concepts": ["Speed = Distance / Time"],
            "explanation": "120 km divided by 2 hours equals 60 km/h.",
            "solution_steps": ["120 / 2 = 60 km/h"],
            "final_answer": "C",
            "confidence": 0.96,
            "uncertainty_notes": [],
            "abstained": False,
            "abstention_reason": None,
        }
    )
    verify_json = json.dumps(
        {
            "is_verified": True,
            "confidence": 0.98,
            "detected_errors": [],
            "verification_notes": ["Option C matches 60 km/h."],
            "suggested_correction": None,
        }
    )

    def _ai_handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        content = (
            verify_json
            if "independent answer verifier" in body["messages"][0]["content"]
            else explain_json
        )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 25, "total_tokens": 75},
            },
        )

    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'e2e.db').as_posix()}",
        local_sessions_path=tmp_path / "local_sessions.json",
        jwt_secret_key="e2e-test-signing-secret-with-32-plus-chars",
        backend_api_url="http://testserver/api/v1",
    )
    registry = ProviderRegistry(
        [OpenAIProvider(api_key="sk-mock", transport=httpx.MockTransport(_ai_handler))],
        default_provider="openai",
    )
    app = create_app(settings, provider_registry=registry, init_schema=True)

    with TestClient(app) as tc:
        bridge = _BridgeTransport(tc)
        backend_client = BackendAPIClient(settings.backend_api_url, transport=bridge)
        stub_ocr = StubOCREngine(
            [
                OCRBlock(text="Hitbullseye Mock Test", confidence=0.95, bbox=(20, 15, 300, 40)),
                OCRBlock(
                    text="Q1. A train travels 120 km in 2 hrs. Find speed.",
                    confidence=0.91,
                    bbox=(20, 80, 500, 110),
                ),
                OCRBlock(text="(A) 40 km/h", confidence=0.93, bbox=(20, 130, 160, 155)),
                OCRBlock(text="(B) 50 km/h", confidence=0.93, bbox=(20, 165, 160, 190)),
                OCRBlock(text="(C) 60 km/h", confidence=0.93, bbox=(20, 200, 160, 225)),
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

        # 1. Import screenshot
        screenshot = create_practice_screenshot(tmp_path / "e2e.png")
        window.navigate_to("import_ocr")
        import_view = window._stack.currentWidget()
        assert isinstance(import_view, ImportOCRView)
        vm.load_screenshot(str(screenshot))

        # 2 & 3. Detect layout & run OCR
        with qtbot.waitSignal(vm.ocr_completed, timeout=5000):
            vm.run_ocr()
        assert vm.current_ocr is not None
        assert vm.current_ocr.adapter_match.adapter_name == "hitbullseye_practice"

        # 4 & 5. Review & correct OCR text, then parse
        edited = import_view._ocr_editor.toPlainText().replace("2 hrs", "2 hours")
        import_view._ocr_editor.setPlainText(edited)
        import_view._apply_and_open_review()
        review_view = window._stack.currentWidget()
        assert isinstance(review_view, QuestionReviewView)
        assert "2 hours" in review_view._stem_lbl.text()

        # 6 & 7. Authenticate and request backend explanation
        with qtbot.waitSignal(vm.auth_changed, timeout=5000):
            vm.register_backend("e2e@example.com", "e2e_user", "StrongPassword123!")

        window.navigate_to("explanation")
        with qtbot.waitSignal(vm.explanation_completed, timeout=5000):
            vm.request_explanation("openai")
        assert vm.current_explanation is not None
        assert vm.current_explanation.final_answer == "C"

        # 8. Independent verification
        with qtbot.waitSignal(vm.verification_completed, timeout=5000) as sig:
            vm.request_verification("openai")
        assert sig.args[0].is_verified is True

        # 9 & 10. Save session and retrieve history (desktop + backend)
        vm.save_current_session()
        window.navigate_to("history")
        history_view = window._stack.currentWidget()
        assert isinstance(history_view, SessionHistoryView)
        assert history_view._table.rowCount() == 1

        backend_sessions = backend_client.list_sessions()
        assert len(backend_sessions) == 1
        assert backend_sessions[0]["screenshot_stored"] is False

        # 11. Fetch and display backend AI usage information in API Status view
        window.navigate_to("api_status")
        status_view = window._stack.currentWidget()
        assert isinstance(status_view, APIStatusView)
        with qtbot.waitSignal(vm.usage_updated, timeout=5000):
            vm.refresh_usage()
        assert "Requests: 2" in status_view._usage_lbl.text()
        assert "Total Tokens: 150" in status_view._usage_lbl.text()
        assert "Estimated Cost: $" in status_view._usage_lbl.text()


def test_e2e_offline_and_provider_failure_handling(qtbot, monkeypatch, tmp_path: Path) -> None:
    shown_dialogs: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda _parent, title, msg: shown_dialogs.append((title, msg))),
    )

    def _offline_handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Backend unreachable", request=req)

    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'offline.db').as_posix()}",
        local_sessions_path=tmp_path / "offline_sessions.json",
        jwt_secret_key="e2e-test-signing-secret-with-32-plus-chars",
        backend_api_url="http://offline.local/api/v1",
    )
    offline_client = BackendAPIClient(
        settings.backend_api_url,
        transport=httpx.MockTransport(_offline_handler),
    )
    stub_ocr = StubOCREngine(
        [
            OCRBlock(text="Q1. What is 5 + 7?", confidence=0.92, bbox=(20, 40, 300, 70)),
            OCRBlock(text="(A) 11", confidence=0.92, bbox=(20, 90, 120, 115)),
            OCRBlock(text="(B) 12", confidence=0.92, bbox=(20, 130, 120, 155)),
        ]
    )
    service = OCRWorkflowService(
        settings,
        ocr_pipeline=OCRPipeline(engines=[stub_ocr]),
        backend_client=offline_client,
    )
    vm = PracticeViewModel(service)
    window = MainWindow(vm)
    qtbot.addWidget(window)

    with qtbot.waitSignal(vm.api_status_changed, timeout=5000) as status_sig:
        vm.check_api_health()
    assert status_sig.args[0] is False

    # Unauthenticated usage lookup warns cleanly once without blocking or crashing
    with qtbot.waitSignal(vm.error_occurred, timeout=5000) as usage_err:
        vm.refresh_usage()
    assert "Sign In Required" in usage_err.args[0]
    assert len(shown_dialogs) == 1

    # OCR and offline explanation fall back cleanly to local-prototype abstention notice
    screenshot = create_practice_screenshot(tmp_path / "offline.png")
    vm.load_screenshot(str(screenshot))
    with qtbot.waitSignal(vm.ocr_completed, timeout=5000):
        vm.run_ocr()
    with qtbot.waitSignal(vm.explanation_completed, timeout=5000) as offline_exp:
        vm.request_explanation("gemini")
    assert offline_exp.args[0].abstained is True
    assert offline_exp.args[0].provider_name == "local-prototype"
    assert "offline" in (offline_exp.args[0].abstention_reason or "").lower()

    # Authenticated provider 503 failure surfaces clean error dialog without crashing
    def _failing_503_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": "Gemini temporarily unavailable"})

    failing_client = BackendAPIClient(
        settings.backend_api_url,
        transport=httpx.MockTransport(_failing_503_handler),
    )
    failing_client.set_access_token("fake-jwt-token", "offline_tester")
    failing_service = OCRWorkflowService(
        settings,
        ocr_pipeline=OCRPipeline(engines=[stub_ocr]),
        backend_client=failing_client,
    )
    failing_vm = PracticeViewModel(failing_service)
    failing_vm._current_question = vm.current_question
    with qtbot.waitSignal(failing_vm.error_occurred, timeout=5000) as prov_err:
        failing_vm.request_explanation("gemini")
    assert prov_err.args[0] == "Processing Error"
    assert "Gemini temporarily unavailable" in prov_err.args[1]
