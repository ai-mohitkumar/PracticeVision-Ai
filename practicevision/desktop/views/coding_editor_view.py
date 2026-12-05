"""Dedicated Coding Solution review, editing, syntax highlighting, and explicit insertion view."""

from __future__ import annotations

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from practicevision.ai.explanation import PracticeExplanation
from practicevision.core.exceptions import PracticeVisionError
from practicevision.desktop.services.editor_insertion import EditorInsertionService
from practicevision.desktop.viewmodels.practice_vm import PracticeViewModel
from practicevision.desktop.widgets.code_highlighter import CodeSyntaxHighlighter


class CodingEditorView(QWidget):
    """Lets users review, edit, copy, and explicitly insert generated code into a local file."""

    def __init__(
        self,
        vm: PracticeViewModel,
        *,
        insertion_service: EditorInsertionService | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._vm = vm
        self._insertion = insertion_service or EditorInsertionService()

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel("Coding Solution Editor & Safe Insertion")
        title.setProperty("class", "SectionTitle")
        self._lang_badge = QLabel("Language: python")
        self._lang_badge.setProperty("class", "BadgeSuccess")
        header.addWidget(title)
        header.addStretch()
        header.addWidget(self._lang_badge)
        root.addLayout(header)

        meta_card = QFrame()
        meta_card.setProperty("class", "Card")
        m_layout = QVBoxLayout(meta_card)
        m_layout.setContentsMargins(14, 12, 14, 12)
        self._problem_lbl = QLabel("Generate a coding solution (Alt+2) to review code here.")
        self._problem_lbl.setWordWrap(True)
        self._constraints_lbl = QLabel("")
        self._constraints_lbl.setProperty("class", "SubtleText")
        self._constraints_lbl.setWordWrap(True)
        m_layout.addWidget(self._problem_lbl)
        m_layout.addWidget(self._constraints_lbl)
        root.addWidget(meta_card)

        self._editor = QPlainTextEdit()
        self._editor.setAccessibleName("Coding Solution Editor")
        self._editor.setPlaceholderText(
            "# Generated solution code appears here for review and editing"
        )
        self._highlighter = CodeSyntaxHighlighter(self._editor.document())
        root.addWidget(self._editor, 1)

        insert_card = QFrame()
        insert_card.setProperty("class", "Card")
        ins_layout = QHBoxLayout(insert_card)
        ins_layout.setContentsMargins(14, 10, 14, 10)

        self._target_edit = QLineEdit()
        self._target_edit.setAccessibleName("Editor Target File Path")
        self._target_edit.setPlaceholderText(
            "Select local editor file (.py, .cpp, .java, .js, ...)"
        )

        browse_btn = QPushButton("Select File...")
        browse_btn.clicked.connect(self._browse_target)

        self._mode_combo = QComboBox()
        self._mode_combo.addItem("Append", "append")
        self._mode_combo.addItem("Replace File", "replace")
        self._mode_combo.addItem("Prepend", "prepend")

        copy_btn = QPushButton("Copy Code")
        copy_btn.clicked.connect(self._copy_code)

        insert_btn = QPushButton("Insert Code (Confirm Required)")
        insert_btn.setObjectName("PrimaryButton")
        insert_btn.clicked.connect(self._confirm_and_insert)

        ins_layout.addWidget(QLabel("Target:"))
        ins_layout.addWidget(self._target_edit, 1)
        ins_layout.addWidget(browse_btn)
        ins_layout.addWidget(self._mode_combo)
        ins_layout.addWidget(copy_btn)
        ins_layout.addWidget(insert_btn)
        root.addWidget(insert_card)

        self._vm.explanation_completed.connect(self._on_explanation)
        if self._vm.current_explanation is not None:
            self._on_explanation(self._vm.current_explanation, True)

    def _on_explanation(self, explanation: PracticeExplanation, _used_backend: bool) -> None:
        if explanation.coding_result is not None:
            cr = explanation.coding_result
            self._lang_badge.setText(f"{cr.language} | {cr.complexity or 'Complexity N/A'}")
            self._problem_lbl.setText(cr.problem_statement[:400])
            details: list[str] = []
            if cr.constraints:
                details.append("Constraints: " + "; ".join(cr.constraints))
            if cr.algorithm:
                details.append("Algorithm: " + cr.algorithm)
            if cr.test_cases:
                details.append("Test Cases: " + " | ".join(cr.test_cases))
            self._constraints_lbl.setText("\n".join(details))
            self._editor.setPlainText(cr.generated_code or explanation.final_answer or "")
        elif explanation.question_mode == "coding":
            self._editor.setPlainText(explanation.final_answer or explanation.explanation)

    def _browse_target(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Select Local Source File for Insertion",
            "",
            "Source Files (*.py *.cpp *.c *.java *.js *.ts *.go *.rs *.txt)",
        )
        if path:
            self._target_edit.setText(path)

    def _copy_code(self) -> None:
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self._editor.toPlainText())
            self._vm.status_changed.emit("Copied code solution to clipboard.")

    def _confirm_and_insert(self) -> None:
        target = self._target_edit.text().strip()
        if not target:
            QMessageBox.warning(self, "No Target Selected", "Select a target source file first.")
            return
        mode = str(self._mode_combo.currentData())
        try:
            plan = self._insertion.prepare_plan(
                target_path=target,
                code_text=self._editor.toPlainText(),
                mode=mode,  # type: ignore[arg-type]
            )
        except PracticeVisionError as exc:
            QMessageBox.warning(self, "Insertion Error", exc.message)
            return

        reply = QMessageBox.question(
            self,
            "Confirm Editor File Insertion",
            f"Write {plan.line_count} line(s) ({plan.mode}) into:\n{plan.target_path}\n\n"
            "No code will be executed automatically.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        result = self._insertion.execute_insertion(
            plan,
            user_confirmed=(reply == QMessageBox.StandardButton.Yes),
        )
        self._vm.status_changed.emit(result.message)
