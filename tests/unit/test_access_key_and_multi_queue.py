"""Tests for startup access key gate, multi-screenshot queue, and solve shortcuts."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from practicevision.adapters.base import AdapterMatch
from practicevision.adapters.generic_practice import GenericPracticeAdapter
from practicevision.adapters.registry import AdapterRegistry
from practicevision.ai.explanation import PracticeExplanation
from practicevision.core.config import AppSettings
from practicevision.desktop.main_window import MainWindow
from practicevision.desktop.services.access_key import (
    AccessKeyStore,
    bootstrap_access_key_from_env,
)
from practicevision.desktop.services.ocr_workflow import OCRWorkflowService
from practicevision.desktop.viewmodels.practice_vm import PracticeViewModel
from practicevision.desktop.widgets.access_key_dialog import AccessKeyDialog
from practicevision.question_engine.schemas import QuestionType
from practicevision.vision.confidence import ConfidenceReport
from practicevision.vision.ocr_engine import OCRPipeline, OCRPipelineResult
from practicevision.vision.reading_order import OCRBlock


def _make_sample_image(path: Path, text_label: str) -> Path:
    img = Image.new("RGB", (600, 220), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((20, 40), text_label, fill=(0, 0, 0))
    img.save(path)
    return path


class _StubPipeline(OCRPipeline):
    def __init__(self) -> None:
        super().__init__(confidence_threshold=0.75)

    def available_engines(self) -> list[str]:
        return ["stub_ocr"]

    def run_on_image(self, image_path: Path | str, **_kwargs) -> OCRPipelineResult:
        name = Path(image_path).name
        text = (
            "Write a function two_sum(nums, target) returning indices.\nExample 1: [2,7,11,15], 9"
            if "part1" in name
            else "Constraints: 2 <= nums.length <= 10^4\ndef two_sum(nums, target):"
        )
        block = OCRBlock(text=text, confidence=0.95, bbox=(10, 10, 500, 180))
        return OCRPipelineResult(
            engine_name="stub_ocr",
            full_text=text,
            blocks=[block],
            confidence=ConfidenceReport(
                mean_confidence=0.95,
                min_confidence=0.95,
                block_count=1,
                low_confidence_count=0,
            ),
            image_width=600,
            image_height=220,
        )


def test_access_key_store_hashing_and_verification(tmp_path: Path, monkeypatch) -> None:
    store = AccessKeyStore(tmp_path / "access_key.json")
    assert store.is_configured() is False

    with pytest.raises(ValueError, match="at least 4"):
        store.set_access_key("123")

    store.set_access_key("MySecretKey#99")
    assert store.is_configured() is True
    raw_file = store.path.read_text(encoding="utf-8")
    assert "MySecretKey#99" not in raw_file
    assert store.verify("MySecretKey#99") is True
    assert store.verify("WrongKey") is False

    store.clear()
    assert store.is_configured() is False

    monkeypatch.setenv("PV_ACCESS_KEY", "EnvBootKey1")
    bootstrap_access_key_from_env(store)
    assert store.verify("EnvBootKey1") is True


def test_access_key_dialog_setup_and_unlock(qtbot, tmp_path: Path) -> None:
    store = AccessKeyStore(tmp_path / "dialog_key.json")

    setup_dlg = AccessKeyDialog(store)
    qtbot.addWidget(setup_dlg)
    setup_dlg._key_input.setText("abcd1234")
    assert setup_dlg._confirm_input is not None
    setup_dlg._confirm_input.setText("mismatch")
    setup_dlg._on_submit()
    assert setup_dlg.unlocked is False

    setup_dlg._confirm_input.setText("abcd1234")
    setup_dlg._on_submit()
    assert setup_dlg.unlocked is True
    assert store.verify("abcd1234") is True

    unlock_dlg = AccessKeyDialog(store)
    qtbot.addWidget(unlock_dlg)
    unlock_dlg._key_input.setText("wrongpass")
    unlock_dlg._on_submit()
    assert unlock_dlg.unlocked is False

    unlock_dlg._key_input.setText("abcd1234")
    unlock_dlg._on_submit()
    assert unlock_dlg.unlocked is True


def test_multi_screenshot_coding_queue_and_shortcuts(qtbot, tmp_path: Path, monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(
        QMessageBox, "warning", lambda *_args, **_kwargs: QMessageBox.StandardButton.Ok
    )
    img1 = _make_sample_image(tmp_path / "part1.png", "Part 1")
    img2 = _make_sample_image(tmp_path / "part2.png", "Part 2")

    settings = AppSettings(
        app_env="test",
        local_sessions_path=tmp_path / "sessions.json",
        desktop_access_key_path=tmp_path / "access.json",
    )
    registry = AdapterRegistry([GenericPracticeAdapter()])
    service = OCRWorkflowService(
        settings,
        ocr_pipeline=_StubPipeline(),
        adapter_registry=registry,
    )
    vm = PracticeViewModel(service)
    win = MainWindow(vm)
    qtbot.addWidget(win)

    assert win._shortcut_capture.key().toString() == "Alt+S"
    assert win._shortcut_mcq.key().toString() == "Alt+1"
    assert win._shortcut_coding.key().toString() == "Alt+2"

    vm.add_screenshot_to_queue(str(img1))
    vm.add_screenshot_to_queue(str(img2))
    assert len(vm.queued_image_paths) == 2

    out = service.process_screenshot_queue(
        vm.queued_image_paths,
        force_question_type=QuestionType.CODING,
    )
    assert isinstance(out.adapter_match, AdapterMatch)
    assert "--- Screenshot 1/2 ---" in out.ocr_result.full_text
    assert "--- Screenshot 2/2 ---" in out.ocr_result.full_text
    assert out.parsed_question.question_type == QuestionType.CODING
    assert "two_sum" in out.parsed_question.stem

    # Verify solve_practice_mode routes multi-screenshot queue into coding explanation
    captured_questions: list[QuestionType] = []

    def _fake_explain(question, **_kwargs):
        captured_questions.append(question.question_type)
        return (
            "exp-1",
            PracticeExplanation(
                recognized_question=question.stem,
                relevant_concepts=["Hash Map"],
                explanation="Use a dictionary for O(n) lookup.",
                solution_steps=["Iterate nums", "Check complement"],
                final_answer="def two_sum(nums, target): ...",
                confidence=0.95,
                provider_name="nvidia",
                model_name="nvidia/nemotron-3.5-bolt-e4b",
            ),
            True,
        )

    service.request_explanation = _fake_explain  # type: ignore[method-assign]
    with qtbot.waitSignal(vm.explanation_completed, timeout=5000):
        vm.solve_practice_mode("coding")

    assert captured_questions == [QuestionType.CODING]
