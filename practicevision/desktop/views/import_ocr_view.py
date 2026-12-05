"""Practice Screenshot Import, OCR Preview, and Manual OCR Correction view."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from practicevision.desktop.services.ocr_workflow import OCRWorkflowOutput
from practicevision.desktop.viewmodels.practice_vm import PracticeViewModel
from practicevision.desktop.widgets.image_viewer import ScreenshotPreviewWidget


class ImportOCRView(QWidget):
    """Combined workspace for importing screenshots, previewing OCR boxes, and editing text."""

    def __init__(self, vm: PracticeViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(12)

        # Header + toolbar
        header_row = QHBoxLayout()
        title = QLabel("Screenshot Import & OCR Preview")
        title.setProperty("class", "SectionTitle")
        header_row.addWidget(title)
        header_row.addStretch()

        self._import_btn = QPushButton("Select Authorized Screenshot...")
        self._import_btn.setObjectName("PrimaryButton")
        self._import_btn.setAccessibleName("Select Authorized Screenshot")
        self._import_btn.clicked.connect(self._browse_file)

        self._queue_multi_btn = QPushButton("Queue Multiple...")
        self._queue_multi_btn.setAccessibleName("Queue Multiple Screenshots")
        self._queue_multi_btn.clicked.connect(self._browse_multiple_files)

        self._capture_btn = QPushButton("Capture Screen (Alt+S)")
        self._capture_btn.setAccessibleName("Capture Visible Screen")
        self._capture_btn.clicked.connect(self._vm.capture_visible_screen)

        self._adapter_combo = QComboBox()
        self._adapter_combo.setAccessibleName("Assessment Adapter Selector")
        self._adapter_combo.addItem("Auto-Detect Layout", "auto")
        for adapter in self._vm.service.registry.list_adapters():
            self._adapter_combo.addItem(adapter.display_name, adapter.name)

        self._engine_combo = QComboBox()
        self._engine_combo.setAccessibleName("OCR Engine Selector")
        self._engine_combo.addItem("OCR: Auto", "auto")
        self._engine_combo.addItem("OCR: PaddleOCR", "paddleocr")
        self._engine_combo.addItem("OCR: Tesseract", "tesseract")

        self._run_ocr_btn = QPushButton("Extract OCR Text")
        self._run_ocr_btn.setAccessibleName("Extract OCR Text")
        self._run_ocr_btn.setEnabled(False)
        self._run_ocr_btn.clicked.connect(self._trigger_ocr)

        header_row.addWidget(self._adapter_combo)
        header_row.addWidget(self._engine_combo)
        header_row.addWidget(self._import_btn)
        header_row.addWidget(self._queue_multi_btn)
        header_row.addWidget(self._capture_btn)
        header_row.addWidget(self._run_ocr_btn)
        root.addLayout(header_row)

        # Loading indicator
        self._progress = QProgressBar()
        self._progress.setRange(0, 0)
        self._progress.setVisible(False)
        self._progress.setFixedHeight(8)
        root.addWidget(self._progress)

        # Responsive Split Workspace: Left = Image Preview, Right = OCR Text Correction
        splitter = QSplitter(Qt.Orientation.Horizontal)

        left_card = QFrame()
        left_card.setProperty("class", "Card")
        left_layout = QVBoxLayout(left_card)
        left_layout.setContentsMargins(12, 12, 12, 12)
        left_top = QHBoxLayout()
        self._file_label = QLabel("No screenshot selected.")
        self._file_label.setProperty("class", "SubtleText")
        self._boxes_chk = QCheckBox("Show OCR Regions")
        self._boxes_chk.setChecked(True)
        self._boxes_chk.toggled.connect(self._toggle_boxes)
        left_top.addWidget(self._file_label, 1)
        left_top.addWidget(self._boxes_chk)
        left_layout.addLayout(left_top)

        self._preview = ScreenshotPreviewWidget()
        self._preview.file_dropped.connect(self._vm.load_screenshot)
        left_layout.addWidget(self._preview, 1)

        queue_header = QHBoxLayout()
        self._queue_title = QLabel("Queued Screenshots (0)")
        self._queue_title.setProperty("class", "SubtleText")
        self._remove_q_btn = QPushButton("Remove Selected")
        self._remove_q_btn.clicked.connect(self._remove_selected_queued)
        self._clear_q_btn = QPushButton("Clear Queue")
        self._clear_q_btn.clicked.connect(self._vm.clear_screenshot_queue)
        queue_header.addWidget(self._queue_title)
        queue_header.addStretch()
        queue_header.addWidget(self._remove_q_btn)
        queue_header.addWidget(self._clear_q_btn)
        left_layout.addLayout(queue_header)

        self._queue_list = QListWidget()
        self._queue_list.setAccessibleName("Queued Screenshots List")
        self._queue_list.setMaximumHeight(110)
        self._queue_list.currentRowChanged.connect(self._on_queue_row_selected)
        left_layout.addWidget(self._queue_list)

        right_card = QFrame()
        right_card.setProperty("class", "Card")
        right_layout = QVBoxLayout(right_card)
        right_layout.setContentsMargins(12, 12, 12, 12)
        right_layout.setSpacing(8)

        ocr_header = QHBoxLayout()
        ocr_title = QLabel("OCR Text & Manual Correction")
        ocr_title.setStyleSheet("font-weight: 600; font-size: 14px;")
        self._conf_badge = QLabel("Confidence: —")
        self._conf_badge.setProperty("class", "BadgeWarning")
        ocr_header.addWidget(ocr_title)
        ocr_header.addStretch()
        ocr_header.addWidget(self._conf_badge)
        right_layout.addLayout(ocr_header)

        self._warning_label = QLabel("")
        self._warning_label.setProperty("class", "SubtleText")
        self._warning_label.setWordWrap(True)
        self._warning_label.setVisible(False)
        right_layout.addWidget(self._warning_label)

        self._ocr_editor = QPlainTextEdit()
        self._ocr_editor.setAccessibleName("OCR Text Manual Correction Editor")
        self._ocr_editor.setPlaceholderText(
            "Extracted OCR text will appear here for review and manual correction.\n"
            "You can also paste or type a practice question directly and click "
            "'Parse Structured Question'."
        )
        right_layout.addWidget(self._ocr_editor, 1)

        footer_row = QHBoxLayout()
        self._parse_btn = QPushButton("Parse Structured Question")
        self._parse_btn.setObjectName("PrimaryButton")
        self._parse_btn.setAccessibleName("Parse Structured Question")
        self._parse_btn.clicked.connect(self._apply_correction)

        self._review_nav_btn = QPushButton("View Structured Question →")
        self._review_nav_btn.setAccessibleName("View Structured Question")
        self._review_nav_btn.clicked.connect(self._apply_and_open_review)

        self._solve_mcq_btn = QPushButton("Solve MCQ (Alt+1)")
        self._solve_mcq_btn.setAccessibleName("Solve MCQ")
        self._solve_mcq_btn.clicked.connect(lambda: self._vm.solve_practice_mode("mcq"))

        self._solve_coding_btn = QPushButton("Solve Coding Queue (Alt+2)")
        self._solve_coding_btn.setAccessibleName("Solve Coding Queue")
        self._solve_coding_btn.clicked.connect(lambda: self._vm.solve_practice_mode("coding"))

        footer_row.addWidget(self._parse_btn)
        footer_row.addWidget(self._review_nav_btn)
        footer_row.addWidget(self._solve_mcq_btn)
        footer_row.addWidget(self._solve_coding_btn)
        footer_row.addStretch()
        right_layout.addLayout(footer_row)

        splitter.addWidget(left_card)
        splitter.addWidget(right_card)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        root.addWidget(splitter, 1)

        # Wire ViewModel signals
        self._vm.image_loaded.connect(self._on_image_loaded)
        self._vm.queue_updated.connect(self._on_queue_updated)
        self._vm.busy_changed.connect(self._on_busy_changed)
        self._vm.ocr_completed.connect(self._on_ocr_completed)

    def _browse_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Authorized Practice Screenshot",
            "",
            "Images (*.png *.jpg *.jpeg *.bmp *.webp)",
        )
        if path:
            self._vm.load_screenshot(path)

    def _browse_multiple_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Queue Authorized Practice Screenshots",
            "",
            "Images (*.png *.jpg *.jpeg *.bmp *.webp)",
        )
        for path in paths:
            self._vm.add_screenshot_to_queue(path)

    def _remove_selected_queued(self) -> None:
        row = self._queue_list.currentRow()
        if row >= 0:
            self._vm.remove_queued_screenshot(row)

    def _on_queue_row_selected(self, row: int) -> None:
        queued = self._vm.queued_image_paths
        if 0 <= row < len(queued):
            self._preview.set_image(queued[row])
            self._file_label.setText(queued[row])

    def _on_queue_updated(self, paths: list[str]) -> None:
        self._queue_list.clear()
        for idx, p in enumerate(paths, start=1):
            self._queue_list.addItem(f"{idx}. {Path(p).name}")
        self._queue_title.setText(f"Queued Screenshots ({len(paths)})")
        has_images = len(paths) > 0 or self._vm.current_image_path is not None
        self._run_ocr_btn.setEnabled(has_images)

    def _trigger_ocr(self) -> None:
        adapter = str(self._adapter_combo.currentData())
        engine = str(self._engine_combo.currentData())
        if len(self._vm.queued_image_paths) > 1:
            self._vm.run_ocr_on_queue(preferred_adapter=adapter, preferred_engine=engine)
        else:
            self._vm.run_ocr(preferred_adapter=adapter, preferred_engine=engine)

    def _toggle_boxes(self, checked: bool) -> None:
        self._preview.set_show_boxes(checked)

    def _apply_correction(self) -> None:
        self._vm.apply_corrected_text(self._ocr_editor.toPlainText())

    def _apply_and_open_review(self) -> None:
        self._apply_correction()
        self._vm.navigate_requested.emit("question_review")

    def _on_image_loaded(self, path: str, width: int, height: int) -> None:
        self._preview.set_image(path)
        self._file_label.setText(f"{path} ({width}×{height})")
        self._run_ocr_btn.setEnabled(True)
        self._warning_label.setVisible(False)

    def _on_busy_changed(self, busy: bool) -> None:
        self._progress.setVisible(busy)
        has_img = bool(self._vm.queued_image_paths) or self._vm.current_image_path is not None
        self._run_ocr_btn.setEnabled(not busy and has_img)
        self._import_btn.setEnabled(not busy)
        self._queue_multi_btn.setEnabled(not busy)
        self._capture_btn.setEnabled(not busy)
        self._solve_mcq_btn.setEnabled(not busy)
        self._solve_coding_btn.setEnabled(not busy)

    def _on_ocr_completed(self, output: OCRWorkflowOutput) -> None:
        self._ocr_editor.setPlainText(output.ocr_result.full_text)
        self._preview.set_ocr_overlay(
            output.ocr_result.blocks,
            scale_factor=output.ocr_result.scale_factor,
            show_boxes=self._boxes_chk.isChecked(),
        )
        conf = output.ocr_result.confidence.mean_confidence
        self._conf_badge.setText(
            f"{output.ocr_result.engine_name} | Conf: {conf:.0%} | "
            f"{output.adapter_match.display_name}"
        )
        badge_class = "BadgeSuccess" if conf >= 0.75 else "BadgeWarning"
        self._conf_badge.setProperty("class", badge_class)
        self._conf_badge.style().unpolish(self._conf_badge)
        self._conf_badge.style().polish(self._conf_badge)

        if output.ocr_result.warnings:
            self._warning_label.setText("⚠ " + " ".join(output.ocr_result.warnings))
            self._warning_label.setVisible(True)
        else:
            self._warning_label.setVisible(False)
