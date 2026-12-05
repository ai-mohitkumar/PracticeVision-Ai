"""Question Review view displaying the structured ParsedQuestion schema."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from practicevision.desktop.viewmodels.practice_vm import PracticeViewModel
from practicevision.question_engine.schemas import ParsedQuestion


class QuestionReviewView(QWidget):
    """Displays classified question type, stem, options, warnings, and review status."""

    def __init__(self, vm: PracticeViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 20, 20, 20)
        outer.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel("Structured Question Review")
        title.setProperty("class", "SectionTitle")
        self._type_badge = QLabel("Type: —")
        self._type_badge.setProperty("class", "BadgeWarning")
        self._review_badge = QLabel("No Question Parsed")
        self._review_badge.setProperty("class", "BadgeWarning")
        header.addWidget(title)
        header.addStretch()
        header.addWidget(self._type_badge)
        header.addWidget(self._review_badge)
        outer.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        content = QWidget()
        self._content_layout = QVBoxLayout(content)
        self._content_layout.setSpacing(12)

        self._warnings_card, self._warnings_lbl = self._make_section_card(
            "Validation & Review Notes"
        )
        self._warnings_card.setVisible(False)
        self._context_card, self._context_lbl = self._make_section_card(
            "Context / Passage / Directions"
        )
        self._context_card.setVisible(False)
        self._stem_card, self._stem_lbl = self._make_section_card("Question Stem")
        self._stem_lbl.setText(
            "Import a screenshot and run OCR (or edit text) to review a structured question."
        )
        self._code_card, self._code_lbl = self._make_section_card("Detected Code Snippet")
        self._code_card.setVisible(False)
        self._options_card, self._options_lbl = self._make_section_card("Recognized Options")
        self._meta_card, self._meta_lbl = self._make_section_card("Extraction Metadata")

        for card in (
            self._warnings_card,
            self._context_card,
            self._stem_card,
            self._code_card,
            self._options_card,
            self._meta_card,
        ):
            self._content_layout.addWidget(card)

        self._content_layout.addStretch()
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

        actions = QHBoxLayout()
        back_btn = QPushButton("← Edit OCR Text")
        back_btn.setAccessibleName("Back to Edit OCR Text")
        back_btn.clicked.connect(lambda: self._vm.navigate_requested.emit("import_ocr"))

        save_btn = QPushButton("Save to Session History")
        save_btn.setAccessibleName("Save to Session History")
        save_btn.clicked.connect(self._vm.save_current_session)

        explain_btn = QPushButton("Open Explanation Results →")
        explain_btn.setObjectName("PrimaryButton")
        explain_btn.setAccessibleName("Open Explanation Results")
        explain_btn.clicked.connect(lambda: self._vm.navigate_requested.emit("explanation"))

        actions.addWidget(back_btn)
        actions.addWidget(save_btn)
        actions.addWidget(explain_btn)
        actions.addStretch()
        outer.addLayout(actions)

        self._vm.question_updated.connect(self.render_question)

    def _make_section_card(self, title_text: str) -> tuple[QFrame, QLabel]:
        card = QFrame()
        card.setProperty("class", "Card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(6)
        heading = QLabel(title_text)
        heading.setStyleSheet("font-weight: 600; font-size: 13px;")
        body = QLabel("")
        body.setWordWrap(True)
        body.setTextInteractionFlags(
            body.textInteractionFlags() | body.textInteractionFlags().TextSelectableByMouse
        )
        layout.addWidget(heading)
        layout.addWidget(body)
        return card, body

    def render_question(self, question: ParsedQuestion) -> None:
        """Render a ParsedQuestion into structured review cards."""
        self._type_badge.setText(f"Type: {question.question_type.value}")
        self._type_badge.setProperty("class", "BadgeSuccess")
        self._refresh_style(self._type_badge)

        if question.needs_human_review:
            self._review_badge.setText("Review Recommended")
            self._review_badge.setProperty("class", "BadgeWarning")
        else:
            self._review_badge.setText("Ready for Explanation")
            self._review_badge.setProperty("class", "BadgeSuccess")
        self._refresh_style(self._review_badge)

        if question.warnings:
            self._warnings_lbl.setText("\n".join(f"• {w}" for w in question.warnings))
            self._warnings_card.setVisible(True)
        else:
            self._warnings_card.setVisible(False)

        if question.context_or_passage:
            self._context_lbl.setText(question.context_or_passage)
            self._context_card.setVisible(True)
        else:
            self._context_card.setVisible(False)

        qnum_prefix = f"Q{question.question_number}. " if question.question_number else ""
        self._stem_lbl.setText(f"{qnum_prefix}{question.stem}" if question.stem else "(Empty stem)")

        if question.code_snippet:
            self._code_lbl.setText(question.code_snippet)
            self._code_card.setVisible(True)
        else:
            self._code_card.setVisible(False)

        if question.options:
            formatted = "\n".join(f"({opt.label}) {opt.text}" for opt in question.options)
            self._options_lbl.setText(formatted)
        else:
            self._options_lbl.setText("No answer options detected in the extracted text.")

        self._meta_lbl.setText(
            f"Adapter: {question.adapter_name} | OCR Confidence: {question.ocr_confidence:.0%}"
        )

    @staticmethod
    def _refresh_style(widget: QLabel) -> None:
        widget.style().unpolish(widget)
        widget.style().polish(widget)
