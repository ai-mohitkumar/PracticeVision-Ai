"""End-to-end UI vertical-slice tests for the PySide6 desktop prototype."""

from __future__ import annotations

from pathlib import Path

from practicevision.core.config import AppSettings
from practicevision.desktop.main_window import MainWindow
from practicevision.desktop.services.ocr_workflow import OCRWorkflowService
from practicevision.desktop.viewmodels.practice_vm import PracticeViewModel
from practicevision.desktop.views.import_ocr_view import ImportOCRView
from practicevision.desktop.views.question_review_view import QuestionReviewView
from practicevision.vision.ocr_engine import OCRPipeline
from practicevision.vision.reading_order import OCRBlock
from tests.fixtures.ocr_fixtures import StubOCREngine, create_practice_screenshot


def test_desktop_vertical_slice_import_ocr_correct_and_save(qtbot, tmp_path: Path) -> None:
    screenshot = create_practice_screenshot(tmp_path / "mock_question.png")
    sessions_file = tmp_path / "sessions.json"

    settings = AppSettings(
        app_env="test",
        local_sessions_path=sessions_file,
        store_screenshots_by_default=False,
    )
    stub_engine = StubOCREngine(
        [
            OCRBlock(
                text="Q1. A train travels 120 km in 2 hrs. Find speed.",
                confidence=0.88,
                bbox=(40, 100, 600, 130),
            ),
            OCRBlock(text="(A) 40 km/h", confidence=0.90, bbox=(40, 160, 180, 190)),
            OCRBlock(text="(B) 50 km/h", confidence=0.91, bbox=(40, 200, 180, 230)),
            OCRBlock(text="(C) 60 km/h", confidence=0.92, bbox=(40, 240, 180, 270)),
            OCRBlock(text="(D) 70 km/h", confidence=0.93, bbox=(40, 280, 180, 310)),
        ]
    )
    service = OCRWorkflowService(settings, ocr_pipeline=OCRPipeline(engines=[stub_engine]))
    vm = PracticeViewModel(service)
    window = MainWindow(vm)
    qtbot.addWidget(window)

    # 1. Navigate to Import & OCR Preview
    window.navigate_to("import_ocr")
    import_view = window._stack.currentWidget()
    assert isinstance(import_view, ImportOCRView)

    # 2. Load screenshot and run OCR asynchronously
    vm.load_screenshot(str(screenshot))
    assert vm.current_image_path == str(screenshot)

    with qtbot.waitSignal(vm.ocr_completed, timeout=5000):
        vm.run_ocr()

    assert "120 km" in import_view._ocr_editor.toPlainText()
    assert vm.current_question is not None
    assert len(vm.current_question.options) == 4

    # 3. User manually corrects OCR text ("2 hrs" -> "2 hours") and re-parses
    corrected = import_view._ocr_editor.toPlainText().replace("2 hrs", "2 hours")
    import_view._ocr_editor.setPlainText(corrected)
    import_view._apply_and_open_review()

    review_view = window._stack.currentWidget()
    assert isinstance(review_view, QuestionReviewView)
    assert "2 hours" in review_view._stem_lbl.text()
    assert "(C) 60 km/h" in review_view._options_lbl.text()

    # 4. Save session and verify privacy (screenshot_path is omitted by default)
    vm.save_current_session()
    assert len(vm.sessions) == 1
    assert vm.sessions[0].screenshot_path is None
    assert sessions_file.exists()

    # 5. Theme toggle works cleanly
    vm.set_theme("light")
    assert vm.theme == "light"
