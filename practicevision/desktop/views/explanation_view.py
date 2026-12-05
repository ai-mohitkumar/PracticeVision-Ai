"""Explanation Results view connected to backend AI explanation and verification APIs."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from practicevision.ai.explanation import PracticeExplanation
from practicevision.ai.verification import VerificationResult
from practicevision.desktop.viewmodels.practice_vm import PracticeViewModel
from practicevision.question_engine.schemas import ParsedQuestion


class ExplanationView(QWidget):
    """Displays structured practice explanations, abstention notices, and verification notes."""

    def __init__(self, vm: PracticeViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel("Explanation & Verification Results")
        title.setProperty("class", "SectionTitle")
        self._mode_badge = QLabel("Local Prototype Mode")
        self._mode_badge.setProperty("class", "BadgeWarning")
        header.addWidget(title)
        header.addStretch()

        self._provider_combo = QComboBox()
        self._provider_combo.setAccessibleName("AI Provider Selector")
        self._provider_combo.addItem("Provider: Auto", "auto")
        self._provider_combo.addItem("NVIDIA NIM", "nvidia")
        self._provider_combo.addItem("OpenAI", "openai")
        self._provider_combo.addItem("Hugging Face", "huggingface")

        self._explain_btn = QPushButton("Generate Explanation")
        self._explain_btn.setObjectName("PrimaryButton")
        self._explain_btn.setAccessibleName("Generate Explanation")
        self._explain_btn.setEnabled(False)
        self._explain_btn.clicked.connect(self._request_explain)

        self._verify_btn = QPushButton("Verify Solution")
        self._verify_btn.setAccessibleName("Verify Solution")
        self._verify_btn.setEnabled(False)
        self._verify_btn.clicked.connect(self._request_verify)

        header.addWidget(self._provider_combo)
        header.addWidget(self._explain_btn)
        header.addWidget(self._verify_btn)
        header.addWidget(self._mode_badge)
        layout.addLayout(header)

        self._progress = QProgressBar()
        self._progress.setRange(0, 0)
        self._progress.setVisible(False)
        self._progress.setFixedHeight(8)
        layout.addWidget(self._progress)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        content = QWidget()
        c_layout = QVBoxLayout(content)
        c_layout.setSpacing(12)

        self._question_card, self._question_summary = self._make_card(
            "Recognized Question", "No question selected yet."
        )
        self._abstention_card, self._abstention_lbl = self._make_card("Abstention Notice", "")
        self._abstention_card.setVisible(False)

        self._concepts_card, self._concepts_lbl = self._make_card(
            "Relevant Concepts", "Generate an explanation to view key concepts."
        )
        self._explanation_card, self._explanation_lbl = self._make_card(
            "Explanation & Solution Steps",
            "Click 'Generate Explanation' when connected to the backend, or continue using "
            "local OCR & parsing in prototype mode.",
        )
        self._answer_card, self._answer_lbl = self._make_card("Result & Confidence", "—")
        self._verify_card, self._verify_lbl = self._make_card(
            "Independent Verification Notes", "Not verified yet."
        )

        for card in (
            self._question_card,
            self._abstention_card,
            self._concepts_card,
            self._explanation_card,
            self._answer_card,
            self._verify_card,
        ):
            c_layout.addWidget(card)
        c_layout.addStretch()
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)

        btn_row = QHBoxLayout()
        check_api = QPushButton("Backend & Sign-In Settings")
        check_api.setAccessibleName("Backend and Sign-In Settings")
        check_api.clicked.connect(lambda: self._vm.navigate_requested.emit("api_status"))
        btn_row.addWidget(check_api)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        self._vm.question_updated.connect(self._on_question_updated)
        self._vm.busy_changed.connect(self._on_busy_changed)
        self._vm.explanation_completed.connect(self._on_explanation_completed)
        self._vm.verification_completed.connect(self._on_verification_completed)

    @staticmethod
    def _make_card(heading: str, initial_text: str) -> tuple[QFrame, QLabel]:
        card = QFrame()
        card.setProperty("class", "Card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(16, 12, 16, 12)
        card_layout.setSpacing(6)
        head = QLabel(heading)
        head.setStyleSheet("font-weight: 600;")
        body = QLabel(initial_text)
        body.setWordWrap(True)
        card_layout.addWidget(head)
        card_layout.addWidget(body)
        return card, body

    def _request_explain(self) -> None:
        provider = str(self._provider_combo.currentData())
        self._vm.request_explanation(provider=provider)

    def _request_verify(self) -> None:
        provider = str(self._provider_combo.currentData())
        self._vm.request_verification(provider=provider)

    def _on_busy_changed(self, busy: bool) -> None:
        self._progress.setVisible(busy)
        self._explain_btn.setEnabled(not busy and self._vm.current_question is not None)
        self._verify_btn.setEnabled(not busy and self._vm.current_explanation is not None)

    def _on_question_updated(self, question: ParsedQuestion) -> None:
        self._explain_btn.setEnabled(True)
        self._verify_btn.setEnabled(False)
        opts = "\n".join(f"({o.label}) {o.text}" for o in question.options)
        summary = f"[{question.question_type.value}] {question.stem}"
        if opts:
            summary += f"\n\n{opts}"
        if question.needs_human_review:
            summary += (
                "\n\n⚠ Abstention notice: Please resolve review warnings before "
                "requesting AI explanation."
            )
        self._question_summary.setText(summary)

    def _on_explanation_completed(
        self,
        explanation: PracticeExplanation,
        used_backend: bool,
    ) -> None:
        self._mode_badge.setText("Backend Connected" if used_backend else "Local Prototype Mode")
        self._mode_badge.setProperty("class", "BadgeSuccess" if used_backend else "BadgeWarning")
        self._mode_badge.style().unpolish(self._mode_badge)
        self._mode_badge.style().polish(self._mode_badge)

        if explanation.abstained:
            self._abstention_lbl.setText(
                explanation.abstention_reason or "Abstained due to uncertainty."
            )
            self._abstention_card.setVisible(True)
        else:
            self._abstention_card.setVisible(False)

        concepts = (
            ", ".join(explanation.relevant_concepts) if explanation.relevant_concepts else "—"
        )
        self._concepts_lbl.setText(concepts)

        steps = "\n".join(
            f"{idx + 1}. {step}" for idx, step in enumerate(explanation.solution_steps)
        )
        body = explanation.explanation
        if steps:
            body += f"\n\nSolution Steps:\n{steps}"
        self._explanation_lbl.setText(body or "—")

        ans_text = f"Answer: {explanation.final_answer or 'Abstained / None'}"
        ans_text += f" | Confidence: {explanation.confidence:.0%}"
        ans_text += f" | Provider: {explanation.provider_name} ({explanation.model_name})"
        if explanation.usage:
            ans_text += (
                f"\nTokens: {explanation.usage.total_tokens} "
                f"| Est. Cost: ${explanation.usage.estimated_cost_usd:.6f}"
            )
        self._answer_lbl.setText(ans_text)

        notes = "\n".join(f"• {n}" for n in explanation.verification_notes) or "—"
        self._verify_lbl.setText(notes)
        self._verify_btn.setEnabled(used_backend and not explanation.abstained)

    def _on_verification_completed(self, result: VerificationResult) -> None:
        status = "Verified" if result.is_verified else "Errors / Discrepancies Found"
        lines = [f"Status: {status} (Confidence: {result.confidence:.0%})"]
        if result.detected_errors:
            lines.append("Detected Errors:\n" + "\n".join(f"• {e}" for e in result.detected_errors))
        if result.verification_notes:
            lines.append("Notes:\n" + "\n".join(f"• {n}" for n in result.verification_notes))
        if result.suggested_correction:
            lines.append(f"Suggested Correction: {result.suggested_correction}")
        self._verify_lbl.setText("\n\n".join(lines))
