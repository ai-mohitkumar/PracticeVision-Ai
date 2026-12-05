"""Visible, transparent, user-controlled PySide6 answer and coding overlay window."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QGuiApplication, QKeySequence, QMouseEvent, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizeGrip,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from practicevision.ai.explanation import PracticeExplanation
from practicevision.core.exceptions import PracticeVisionError
from practicevision.desktop.services.editor_insertion import EditorInsertionService
from practicevision.desktop.viewmodels.practice_vm import AssistantState, PracticeViewModel
from practicevision.desktop.widgets.code_highlighter import CodeSyntaxHighlighter


class AnswerOverlayWindow(QWidget):
    """Visible, resizable, opacity-adjustable answer & coding solution overlay."""

    def __init__(
        self,
        vm: PracticeViewModel,
        *,
        insertion_service: EditorInsertionService | None = None,
        on_open_dashboard: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._vm = vm
        self._insertion = insertion_service or EditorInsertionService()
        self._on_open_dashboard = on_open_dashboard
        self._drag_origin: QPoint | None = None
        self._current_copy_text: str = ""
        self._current_code_text: str = ""
        self._always_on_top: bool = True

        self.setWindowTitle("PracticeVision AI — Answer Overlay")
        self.setObjectName("AnswerOverlayWindow")
        self.setMinimumSize(380, 280)
        self.resize(520, 460)
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setWindowOpacity(0.92)
        self.setStyleSheet(
            "QWidget#AnswerOverlayWindow { "
            "background-color: #11161d; color: #e6edf3; "
            "border: 1px solid #388bfd; border-radius: 10px; "
            "font-family: 'Segoe UI', sans-serif; font-size: 13px; }"
            "QFrame.OverlayPanel { background-color: #161d26; border: 1px solid #26303d; "
            "border-radius: 6px; }"
            "QPlainTextEdit { background-color: #0d1218; color: #e6edf3; "
            "border: 1px solid #303b4a; border-radius: 6px; font-family: Consolas, monospace; }"
            "QPushButton { background-color: #212a36; color: #e6edf3; "
            "border: 1px solid #303b4a; border-radius: 5px; padding: 5px 10px; }"
            "QPushButton:hover { background-color: #2b3646; }"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        # Header / Drag bar
        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel("PracticeVision Overlay")
        title.setStyleSheet("font-weight: 700; font-size: 14px; color: #f0f6fc;")

        self._state_badge = QLabel(self._vm.assistant_state.value)

        self._pin_chk = QCheckBox("On Top")
        self._pin_chk.setChecked(True)
        self._pin_chk.toggled.connect(self._set_always_on_top)

        self._pause_btn = QPushButton("Pause (F10)")
        self._pause_btn.clicked.connect(self._vm.toggle_pause)
        self._update_state_badge(self._vm.assistant_state.value)

        self._hide_btn = QPushButton("Hide (F9)")
        self._hide_btn.clicked.connect(self.toggle_visibility)

        self._close_btn = QPushButton("✕")
        self._close_btn.setToolTip("Close Overlay (Esc)")
        self._close_btn.clicked.connect(self.close)

        header.addWidget(title)
        header.addWidget(self._state_badge)
        header.addStretch()
        header.addWidget(self._pin_chk)
        header.addWidget(self._pause_btn)
        header.addWidget(self._hide_btn)
        header.addWidget(self._close_btn)
        root.addLayout(header)

        # Action control row (Capture, MCQ, Coding, Opacity) so overlay works standalone
        controls_row = QHBoxLayout()
        self._capture_btn = QPushButton("Capture (Alt+S)")
        self._capture_btn.clicked.connect(self._vm.capture_visible_screen)
        self._mcq_btn = QPushButton("MCQ (Alt+1)")
        self._mcq_btn.clicked.connect(lambda: self._vm.solve_practice_mode("mcq"))
        self._coding_btn = QPushButton("Coding (Alt+2)")
        self._coding_btn.clicked.connect(lambda: self._vm.solve_practice_mode("coding"))
        self._admin_btn = QPushButton("Admin Dashboard")
        self._admin_btn.setVisible(
            bool(on_open_dashboard is not None and self._vm.service.backend_client.is_admin)
        )
        if on_open_dashboard is not None:
            self._admin_btn.clicked.connect(on_open_dashboard)
        controls_row.addWidget(self._capture_btn)
        controls_row.addWidget(self._mcq_btn)
        controls_row.addWidget(self._coding_btn)
        controls_row.addWidget(self._admin_btn)
        controls_row.addStretch()
        root.addLayout(controls_row)

        # Opacity control row
        opacity_row = QHBoxLayout()
        opacity_row.addWidget(QLabel("Opacity:"))
        self._opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self._opacity_slider.setAccessibleName("Overlay Opacity")
        self._opacity_slider.setRange(45, 100)
        self._opacity_slider.setValue(92)
        self._opacity_slider.valueChanged.connect(self._on_opacity_changed)
        self._opacity_pct_lbl = QLabel("92%")
        opacity_row.addWidget(self._opacity_slider, 1)
        opacity_row.addWidget(self._opacity_pct_lbl)
        root.addLayout(opacity_row)

        # Content stack: Index 0 = Waiting / Status, Index 1 = MCQ, Index 2 = Coding
        self._stack = QStackedWidget()

        # Page 0: Empty / status
        empty_panel = QFrame()
        empty_panel.setProperty("class", "OverlayPanel")
        ep_layout = QVBoxLayout(empty_panel)
        self._empty_label = QLabel(
            "PracticeVision Assistant Active.\n\n"
            "Shortcuts:\n"
            "• F8 / Alt+S — Capture authorized question screenshot\n"
            "• Alt+1 — Solve MCQ question\n"
            "• Alt+2 — Solve Coding question (all queued screenshots)\n"
            "• F9 — Show / hide overlay\n"
            "• F10 — Pause / resume processing\n"
            "• Ctrl+Shift+C — Copy answer or code\n"
            "• Esc — Close overlay"
        )
        self._empty_label.setWordWrap(True)
        ep_layout.addWidget(self._empty_label)
        ep_layout.addStretch()
        self._stack.addWidget(empty_panel)

        # Page 1: MCQ Result
        mcq_panel = QFrame()
        mcq_panel.setProperty("class", "OverlayPanel")
        mcq_layout = QVBoxLayout(mcq_panel)
        self._mcq_answer_lbl = QLabel("Selected Answer: —")
        self._mcq_answer_lbl.setStyleSheet("font-weight: 700; font-size: 15px; color: #56d364;")
        self._mcq_answer_lbl.setWordWrap(True)
        self._mcq_meta_lbl = QLabel("")
        self._mcq_meta_lbl.setWordWrap(True)
        self._mcq_body = QPlainTextEdit()
        self._mcq_body.setReadOnly(True)
        mcq_layout.addWidget(self._mcq_answer_lbl)
        mcq_layout.addWidget(self._mcq_meta_lbl)
        mcq_layout.addWidget(self._mcq_body, 1)
        self._stack.addWidget(mcq_panel)

        # Page 2: Coding Solution + Highlighter
        code_panel = QFrame()
        code_panel.setProperty("class", "OverlayPanel")
        code_layout = QVBoxLayout(code_panel)
        self._code_meta_lbl = QLabel("Coding Solution")
        self._code_meta_lbl.setStyleSheet("font-weight: 600; color: #79c0ff;")
        self._code_meta_lbl.setWordWrap(True)
        self._code_editor = QPlainTextEdit()
        self._code_editor.setAccessibleName("Overlay Coding Solution Editor")
        self._highlighter = CodeSyntaxHighlighter(self._code_editor.document())
        self._code_notes = QLabel("")
        self._code_notes.setWordWrap(True)
        code_layout.addWidget(self._code_meta_lbl)
        code_layout.addWidget(self._code_editor, 1)
        code_layout.addWidget(self._code_notes)
        self._stack.addWidget(code_panel)

        root.addWidget(self._stack, 1)

        # Footer action bar + resize grip
        footer = QHBoxLayout()
        self._copy_btn = QPushButton("Copy Answer / Code (Ctrl+Shift+C)")
        self._copy_btn.clicked.connect(self.copy_displayed_content)
        self._insert_btn = QPushButton("Insert Code into Editor...")
        self._insert_btn.setVisible(False)
        self._insert_btn.clicked.connect(self._prompt_insert_code)
        self._grip = QSizeGrip(self)

        footer.addWidget(self._copy_btn)
        footer.addWidget(self._insert_btn)
        footer.addStretch()
        footer.addWidget(self._grip)
        root.addLayout(footer)

        # Overlay-scoped shortcuts (no global hooks)
        self._sc_capture = QShortcut(QKeySequence("Alt+S"), self)
        self._sc_capture.setContext(Qt.ShortcutContext.WindowShortcut)
        self._sc_capture.activated.connect(self._vm.capture_visible_screen)

        self._sc_f8_capture = QShortcut(QKeySequence("F8"), self)
        self._sc_f8_capture.setContext(Qt.ShortcutContext.WindowShortcut)
        self._sc_f8_capture.activated.connect(self._vm.capture_visible_screen)

        self._sc_mcq = QShortcut(QKeySequence("Alt+1"), self)
        self._sc_mcq.setContext(Qt.ShortcutContext.WindowShortcut)
        self._sc_mcq.activated.connect(lambda: self._vm.solve_practice_mode("mcq"))

        self._sc_coding = QShortcut(QKeySequence("Alt+2"), self)
        self._sc_coding.setContext(Qt.ShortcutContext.WindowShortcut)
        self._sc_coding.activated.connect(lambda: self._vm.solve_practice_mode("coding"))

        self._sc_hide = QShortcut(QKeySequence("F9"), self)
        self._sc_hide.setContext(Qt.ShortcutContext.WindowShortcut)
        self._sc_hide.activated.connect(self.toggle_visibility)

        self._sc_pause = QShortcut(QKeySequence("F10"), self)
        self._sc_pause.setContext(Qt.ShortcutContext.WindowShortcut)
        self._sc_pause.activated.connect(self._vm.toggle_pause)

        self._sc_close = QShortcut(QKeySequence("Esc"), self)
        self._sc_close.setContext(Qt.ShortcutContext.WindowShortcut)
        self._sc_close.activated.connect(self.close)

        self._sc_copy = QShortcut(QKeySequence("Ctrl+Shift+C"), self)
        self._sc_copy.setContext(Qt.ShortcutContext.WindowShortcut)
        self._sc_copy.activated.connect(self.copy_displayed_content)

        self._status_lbl = QLabel(
            "Ready. Capture (Alt+S / F8), then Alt+1 (MCQ) or Alt+2 (Coding)."
        )
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setStyleSheet("color: #8b949e; font-size: 11px;")
        root.addWidget(self._status_lbl)

        # Connect VM signals
        self._vm.state_changed.connect(self._update_state_badge)
        self._vm.status_changed.connect(self._status_lbl.setText)
        self._vm.explanation_completed.connect(self._on_explanation_completed)
        if self._vm.current_explanation is not None:
            self._on_explanation_completed(self._vm.current_explanation, True)

    def refresh_admin_controls(self) -> None:
        """Show Admin Dashboard toggle only when authenticated user holds admin role."""
        self._admin_btn.setVisible(
            bool(self._on_open_dashboard is not None and self._vm.service.backend_client.is_admin)
        )

    @property
    def always_on_top(self) -> bool:
        return self._always_on_top

    def toggle_visibility(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self.raise_()

    def _set_always_on_top(self, enabled: bool) -> None:
        self._always_on_top = enabled
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, enabled)
        if was_visible:
            self.show()

    def _on_opacity_changed(self, value: int) -> None:
        self.setWindowOpacity(value / 100.0)
        self._opacity_pct_lbl.setText(f"{value}%")

    def _update_state_badge(self, state_name: str) -> None:
        self._state_badge.setText(state_name)
        is_paused = state_name == AssistantState.PAUSED.value
        self._pause_btn.setText("Resume (F10)" if is_paused else "Pause (F10)")
        if is_paused or state_name == AssistantState.ERROR.value:
            color = "#da3633" if state_name == AssistantState.ERROR.value else "#9e6a03"
            bg = "#3d181c" if state_name == AssistantState.ERROR.value else "#3b2a10"
            fg = "#f85149" if state_name == AssistantState.ERROR.value else "#e3b341"
        else:
            color = "#238636"
            bg = "#133929"
            fg = "#56d364"
        self._state_badge.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border: 1px solid {color}; "
            "border-radius: 4px; padding: 2px 7px; font-weight: 700;"
        )

    def _on_explanation_completed(
        self,
        explanation: PracticeExplanation,
        _used_backend: bool,
    ) -> None:
        if explanation.question_mode == "coding" and explanation.coding_result is not None:
            cr = explanation.coding_result
            self._stack.setCurrentIndex(2)
            self._insert_btn.setVisible(bool(cr.generated_code.strip()))
            self._code_meta_lbl.setText(
                f"Language: {cr.language} | Complexity: {cr.complexity or 'N/A'} | "
                f"Confidence: {cr.confidence:.0%}"
                + (" | ⚠ Review Advised" if cr.needs_human_review else "")
            )
            self._code_editor.setPlainText(cr.generated_code or explanation.explanation)
            notes_parts: list[str] = []
            if cr.algorithm:
                notes_parts.append(f"Algorithm: {cr.algorithm}")
            if cr.constraints:
                notes_parts.append("Constraints: " + "; ".join(cr.constraints))
            if cr.test_cases:
                notes_parts.append("Tests: " + " | ".join(cr.test_cases))
            self._code_notes.setText("\n".join(notes_parts))
            self._current_code_text = self._code_editor.toPlainText()
            self._current_copy_text = self._current_code_text
            return

        # General or MCQ mode
        self._stack.setCurrentIndex(1)
        self._insert_btn.setVisible(False)
        mcq = explanation.mcq_result
        answer = (
            mcq.selected_answer
            if mcq and mcq.selected_answer
            else (explanation.final_answer or "Abstained")
        )
        conf = mcq.confidence if mcq else explanation.confidence
        review_flag = mcq.needs_human_review if mcq else explanation.abstained
        self._mcq_answer_lbl.setText(
            f"Answer: {answer} ({conf:.0%})" + (" — ⚠ Review Advised" if review_flag else "")
        )
        concepts = ", ".join(mcq.relevant_concepts if mcq else explanation.relevant_concepts) or "—"
        self._mcq_meta_lbl.setText(f"Concepts: {concepts} | Provider: {explanation.provider_name}")
        lines: list[str] = []
        if mcq and mcq.detected_options:
            lines.append("Detected Options:")
            lines.extend(f"  ({o.label}) {o.text}" for o in mcq.detected_options)
            lines.append("")
        lines.append(explanation.explanation)
        if explanation.solution_steps:
            lines.append("\nSteps:")
            lines.extend(f"{i + 1}. {s}" for i, s in enumerate(explanation.solution_steps))
        if explanation.abstained and explanation.abstention_reason:
            lines.append(f"\nAbstention Notice: {explanation.abstention_reason}")
        body = "\n".join(lines)
        self._mcq_body.setPlainText(body)
        self._current_copy_text = f"{answer}\n\n{body}"

    def copy_displayed_content(self) -> str:
        """Copy the currently visible code or MCQ answer to the system clipboard."""
        text = (
            self._code_editor.toPlainText()
            if self._stack.currentIndex() == 2
            else self._current_copy_text
        )
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None and text:
            clipboard.setText(text)
            self._vm.status_changed.emit("Copied overlay output to clipboard.")
        return text

    def _prompt_insert_code(self) -> None:
        code = self._code_editor.toPlainText()
        target_path, _ = QFileDialog.getSaveFileName(
            self,
            "Select Local Editor File for Code Insertion",
            "",
            "Source Files (*.py *.cpp *.c *.java *.js *.ts *.go *.rs *.txt)",
        )
        if not target_path:
            return
        try:
            plan = self._insertion.prepare_plan(target_path=target_path, code_text=code)
        except PracticeVisionError as exc:
            QMessageBox.warning(self, "Invalid Target File", exc.message)
            return

        confirm = QMessageBox.question(
            self,
            "Confirm Code Insertion",
            f"Insert {plan.line_count} line(s) ({plan.byte_count} bytes) into:\n"
            f"{plan.target_path}\n\nCode will NOT be executed automatically.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        result = self._insertion.execute_insertion(
            plan,
            user_confirmed=(confirm == QMessageBox.StandardButton.Yes),
        )
        self._vm.status_changed.emit(result.message)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_origin = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_origin is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_origin)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._drag_origin = None
        super().mouseReleaseEvent(event)
