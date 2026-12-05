"""Phase 15 unit tests: device ID, DPAPI activation, FSM pause/resume, overlay, editor insertion."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from practicevision.ai.explanation import (
    CodingStructuredResponse,
    ExplanationService,
    McqStructuredResponse,
    PracticeExplanation,
)
from practicevision.ai.provider import AIProvider, ProviderRegistry, ProviderResponse, ProviderUsage
from practicevision.core.config import AppSettings
from practicevision.core.exceptions import AuthorizationError, PracticeVisionError, ProviderError
from practicevision.desktop.main_window import MainWindow
from practicevision.desktop.services.backend_client import (
    BackendAPIClient,
    BackendConnectionError,
)
from practicevision.desktop.services.device_identity import get_device_identity
from practicevision.desktop.services.editor_insertion import EditorInsertionService
from practicevision.desktop.services.ocr_workflow import OCRWorkflowService
from practicevision.desktop.services.session_store import (
    ActivationSessionStore,
    PersistedActivationSession,
)
from practicevision.desktop.viewmodels.practice_vm import AssistantState, PracticeViewModel
from practicevision.desktop.widgets.access_key_dialog import ActivationDialog
from practicevision.desktop.widgets.overlay_window import AnswerOverlayWindow
from practicevision.question_engine.schemas import ParsedQuestion, QuestionOption, QuestionType


class _CodingMockProvider(AIProvider):
    name = "coding_mock"

    def __init__(self, payload: dict[str, object]) -> None:
        super().__init__(default_model="mock-coder", timeout_seconds=5.0, max_retries=0)
        self._payload = payload

    def is_configured(self) -> bool:
        return True

    async def _invoke(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        model: str,
        timeout_seconds: float,
    ) -> ProviderResponse:
        return ProviderResponse(
            raw_text=json.dumps(self._payload),
            parsed_json=self._payload,
            usage=ProviderUsage(provider_name=self.name, model_name=model, total_tokens=42),
        )


def test_device_identity_and_dpapi_activation_store(tmp_path: Path, monkeypatch) -> None:
    dev_id, dev_label = get_device_identity()
    assert len(dev_id) == 64
    assert all(ch in "0123456789abcdef" for ch in dev_id)
    assert dev_label

    store = ActivationSessionStore(tmp_path / "activation_session.dpapi")
    sample = PersistedActivationSession(
        license_id="lic-1",
        key_prefix="PV-ABCDEF",
        label="Test License",
        status="active",
        device_id=dev_id,
        device_label=dev_label,
        active_device_count=1,
        max_devices=2,
        activation_token="tok-abc",
        refresh_token="ref-xyz",
    )

    if sys.platform == "win32":
        assert store.save(sample) is True
        raw_bytes = store.path.read_bytes()
        assert b"tok-abc" not in raw_bytes
        loaded = store.load()
        assert loaded is not None
        assert loaded.license_id == "lic-1"
        assert loaded.activation_token == "tok-abc"

        # Corrupted DPAPI blob clears safely
        store.path.write_bytes(b"corrupted-not-dpapi")
        assert store.load() is None
        assert not store.path.exists()

    # Simulated DPAPI unavailability returns False / None gracefully
    monkeypatch.setattr(
        "practicevision.desktop.services.session_store._dpapi_available", lambda: False
    )
    assert store.save(sample) is False
    assert store.load() is None


def test_backend_client_activation_retries_revocation_and_offline(tmp_path: Path) -> None:
    store = ActivationSessionStore(tmp_path / "act.dpapi")
    calls: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/api/v1/activation/activate":
            if len(calls) == 1:
                return httpx.Response(503, json={"detail": "Temporary outage"})
            return httpx.Response(
                200,
                json={
                    "activated": True,
                    "license_id": "lic-1",
                    "key_prefix": "PV-123456",
                    "label": "Lab",
                    "status": "active",
                    "device_id": "d" * 64,
                    "device_label": "Windows Workstation",
                    "active_device_count": 1,
                    "max_devices": 2,
                    "expires_at": None,
                    "activation_token": "act-token-1",
                    "refresh_token": "act-refresh-1",
                    "expires_in_seconds": 1800,
                },
            )
        if request.url.path == "/api/v1/activation/validate":
            return httpx.Response(
                403,
                json={
                    "error": {
                        "code": "AUTHORIZATION_ERROR",
                        "message": "This activation key has been revoked by an administrator.",
                        "details": {"reason": "revoked"},
                    }
                },
            )
        if request.url.path == "/api/v1/activation/deactivate":
            return httpx.Response(
                200,
                json={
                    "deactivated": True,
                    "license_id": "lic-1",
                    "device_id": "d" * 64,
                    "message": "Deactivated",
                },
            )
        return httpx.Response(404)

    client = BackendAPIClient(
        "http://test.local/api/v1",
        transport=httpx.MockTransport(_handler),
        activation_store=store,
        max_retries=1,
    )
    # 503 retried transparently and succeeded on 2nd attempt
    sess = client.activate_license(
        activation_key="PV-123456-ABCDEF-123456",
        device_id="d" * 64,
        device_label="Windows Workstation",
    )
    assert sess.key_prefix == "PV-123456"
    assert len(calls) == 2

    # Revocation clears saved DPAPI store and is NOT retried
    with pytest.raises(AuthorizationError):
        client.validate_activation_session(device_id="d" * 64)
    assert len(calls) == 3
    assert client.load_activation_session() is None

    # Offline transport raises BackendConnectionError cleanly
    offline_client = BackendAPIClient(
        "http://offline.local/api/v1",
        transport=httpx.MockTransport(
            lambda req: (_ for _ in ()).throw(httpx.ConnectError("refused"))
        ),
        max_retries=0,
    )
    with pytest.raises(BackendConnectionError):
        offline_client.activate_license(
            activation_key="PV-123456-ABCDEF-123456",
            device_id="d" * 64,
            device_label="Offline Box",
        )


def test_activation_dialog_error_formatting_and_success(qtbot, tmp_path: Path) -> None:
    assert (
        "offline"
        in ActivationDialog.format_activation_error(BackendConnectionError("refused")).lower()
    )
    assert (
        "revoked"
        in ActivationDialog.format_activation_error(
            AuthorizationError("revoked", details={"reason": "revoked"})
        ).lower()
    )

    client = BackendAPIClient(
        "http://test.local/api/v1",
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={
                    "activated": True,
                    "license_id": "lic-9",
                    "key_prefix": "PV-ABCDEF",
                    "label": "Dialog Key",
                    "status": "active",
                    "device_id": "e" * 64,
                    "device_label": "Windows Workstation",
                    "active_device_count": 1,
                    "max_devices": 1,
                    "expires_at": None,
                    "activation_token": "tok-dlg",
                    "refresh_token": "ref-dlg",
                    "expires_in_seconds": 1800,
                },
            )
        ),
        activation_store=ActivationSessionStore(tmp_path / "dlg_act.dpapi"),
    )
    dlg = ActivationDialog(client, device_id="e" * 64, device_label="Windows Workstation")
    qtbot.addWidget(dlg)
    dlg._key_input.setText("PV-ABCDEF-112233-445566")
    dlg._on_activate()
    assert dlg.activation_session is not None
    assert dlg.activation_session.key_prefix == "PV-ABCDEF"


@pytest.mark.asyncio
async def test_explanation_service_mcq_coding_and_invalid_schema() -> None:
    mcq_q = ParsedQuestion(
        question_type=QuestionType.MCQ,
        stem="2 + 2 = ?",
        options=[QuestionOption(label="A", text="3"), QuestionOption(label="B", text="4")],
        ocr_confidence=0.95,
    )
    mcq_provider = _CodingMockProvider(
        {
            "relevant_concepts": ["Arithmetic"],
            "explanation": "2 + 2 equals 4.",
            "solution_steps": ["Add 2 and 2."],
            "final_answer": "B",
            "confidence": 0.99,
            "uncertainty_notes": [],
            "abstained": False,
        }
    )
    mcq_svc = ExplanationService(ProviderRegistry([mcq_provider], default_provider="coding_mock"))
    mcq_exp = await mcq_svc.explain(mcq_q)
    assert mcq_exp.question_mode == "mcq"
    assert isinstance(mcq_exp.mcq_result, McqStructuredResponse)
    assert mcq_exp.mcq_result.selected_answer == "B"
    assert len(mcq_exp.mcq_result.detected_options) == 2

    coding_q = ParsedQuestion(
        question_type=QuestionType.CODING,
        stem="Reverse a linked list.",
        ocr_confidence=0.96,
    )
    coding_provider = _CodingMockProvider(
        {
            "relevant_concepts": ["Linked List", "Two Pointers"],
            "explanation": "Iteratively reverse next pointers.",
            "solution_steps": ["Track prev, curr", "Flip next pointer"],
            "final_answer": "def reverse_list(head): ...",
            "confidence": 0.94,
            "coding_solution": {
                "constraints": ["0 <= n <= 5000"],
                "algorithm": "Iterative pointer reversal",
                "complexity": "Time: O(n), Space: O(1)",
                "generated_code": "def reverse_list(head):\n    prev = None\n    return prev",
                "language": "python",
                "test_cases": ["[1,2,3] -> [3,2,1]"],
            },
        }
    )
    coding_svc = ExplanationService(
        ProviderRegistry([coding_provider], default_provider="coding_mock")
    )
    coding_exp = await coding_svc.explain(coding_q)
    assert coding_exp.question_mode == "coding"
    assert isinstance(coding_exp.coding_result, CodingStructuredResponse)
    assert "def reverse_list" in coding_exp.coding_result.generated_code
    assert coding_exp.coding_result.complexity == "Time: O(n), Space: O(1)"

    # Invalid coding_solution schema must raise non-retryable ProviderError
    bad_coding_provider = _CodingMockProvider(
        {
            "relevant_concepts": ["Arrays"],
            "explanation": "Bad",
            "solution_steps": [],
            "final_answer": "x",
            "confidence": 0.9,
            "coding_solution": {"constraints": "NOT_A_LIST_SHOULD_FAIL"},
        }
    )
    bad_svc = ExplanationService(
        ProviderRegistry([bad_coding_provider], default_provider="coding_mock")
    )
    with pytest.raises(ProviderError, match="coding schema validation"):
        await bad_svc.explain(coding_q)


def test_state_machine_pause_overlay_shortcuts_and_editor_insertion(
    qtbot, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *_args, **_kwargs: QMessageBox.StandardButton.Ok
    )

    settings = AppSettings(
        app_env="test",
        local_sessions_path=tmp_path / "sessions.json",
        desktop_activation_session_path=tmp_path / "act.dpapi",
    )
    service = OCRWorkflowService(settings)
    vm = PracticeViewModel(service)
    win = MainWindow(vm)
    qtbot.addWidget(win)
    qtbot.addWidget(win.overlay_window)

    # All required shortcuts exist without conflicting key bindings
    shortcut_keys = [
        win._shortcut_f8_capture.key().toString(),
        win._shortcut_f9_overlay.key().toString(),
        win._shortcut_f10_pause.key().toString(),
        win._shortcut_copy_overlay.key().toString(),
        win._shortcut_capture.key().toString(),
        win._shortcut_mcq.key().toString(),
        win._shortcut_coding.key().toString(),
    ]
    assert {"F8", "F9", "F10", "Ctrl+Shift+C", "Alt+S", "Alt+1", "Alt+2"}.issubset(
        set(shortcut_keys)
    )
    assert len(shortcut_keys) == len(set(shortcut_keys))

    # FSM transition via capture error (cancelled / missing display)
    with patch(
        "practicevision.desktop.viewmodels.practice_vm.QGuiApplication.primaryScreen",
        return_value=None,
    ):
        vm.capture_visible_screen()
    assert vm.assistant_state == AssistantState.ERROR

    # Pause blocks capture/OCR/AI cleanly and preserves existing result
    coding_exp = PracticeExplanation(
        recognized_question="Two Sum",
        question_mode="coding",
        relevant_concepts=["Hash Map"],
        explanation="Store seen values.",
        solution_steps=["Scan list"],
        final_answer="def two_sum(): pass",
        confidence=0.92,
        provider_name="nvidia",
        model_name="nvidia/nemotron-3.5-bolt-e4b",
        coding_result=CodingStructuredResponse(
            problem_statement="Two Sum",
            constraints=["n <= 10^4"],
            algorithm="Single pass hash map",
            complexity="O(n)",
            generated_code="def two_sum(nums, target):\n    return [0, 1]",
            language="python",
            explanation="Store seen values.",
            test_cases=["[2,7],9 -> [0,1]"],
            confidence=0.92,
        ),
    )
    vm._current_explanation = coding_exp
    vm.explanation_completed.emit(coding_exp, True)
    vm._set_state(AssistantState.RESULT_READY)
    assert vm.assistant_state == AssistantState.RESULT_READY

    vm.toggle_pause()
    assert vm.assistant_state == AssistantState.PAUSED
    assert vm.is_paused is True
    assert vm.current_explanation is not None

    # Capture is ignored while paused
    vm.capture_visible_screen()
    assert vm.assistant_state == AssistantState.PAUSED

    # Resume requires explicit user call and restores RESULT_READY
    vm.toggle_pause()
    assert vm.is_paused is False
    assert vm.assistant_state == AssistantState.RESULT_READY

    # Overlay behavior: show/hide, opacity, copy, always-on-top, position move, close
    overlay: AnswerOverlayWindow = win.overlay_window
    overlay.toggle_visibility()
    assert overlay.isVisible() is True
    overlay._opacity_slider.setValue(75)
    assert abs(overlay.windowOpacity() - 0.75) < 0.05
    assert bool(overlay.windowFlags() & Qt.WindowType.WindowStaysOnTopHint) is True
    overlay.move(120, 140)
    with patch(
        "practicevision.desktop.widgets.overlay_window.QGuiApplication.clipboard", return_value=None
    ):
        copied = overlay.copy_displayed_content()
    assert "def two_sum" in copied
    overlay.toggle_visibility()
    assert overlay.isVisible() is False
    overlay.show()
    overlay.close()
    assert overlay.isVisible() is False

    # Explicit user-approved EditorInsertionService: cancel leaves untouched, confirm writes cleanly
    inserter = EditorInsertionService()
    with pytest.raises(PracticeVisionError, match="Unsupported editor target"):
        inserter.prepare_plan(target_path=tmp_path / "bad.exe", code_text="print(1)")

    target_py = tmp_path / "solution.py"
    plan = inserter.prepare_plan(target_path=target_py, code_text=copied, mode="replace")
    cancelled = inserter.execute_insertion(plan, user_confirmed=False)
    assert cancelled.written is False
    assert not target_py.exists()

    confirmed = inserter.execute_insertion(plan, user_confirmed=True)
    assert confirmed.written is True
    assert "def two_sum" in target_py.read_text(encoding="utf-8")
