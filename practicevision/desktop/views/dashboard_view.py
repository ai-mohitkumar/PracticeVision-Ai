"""Dashboard view summarizing PracticeVision AI capabilities and readiness."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from practicevision.desktop.viewmodels.practice_vm import PracticeViewModel


def format_usage_summary_lines(summary: Mapping[str, Any]) -> tuple[str, str]:
    """Build headline and provider/model breakdown text for cumulative API usage."""
    reqs = int(summary.get("total_requests", 0) or 0)
    in_tok = int(summary.get("input_tokens", 0) or 0)
    out_tok = int(summary.get("output_tokens", 0) or 0)
    total_tok = int(summary.get("total_tokens", 0) or 0)
    cost = float(summary.get("estimated_cost_usd", 0.0) or 0.0)
    if reqs == 0:
        return (
            "No AI usage records recorded yet. "
            "Requests: 0 | Total Tokens: 0 | Estimated Cost: $0.000000",
            "Provider / Model breakdown will appear after your first backend AI request.",
        )

    headline = (
        f"Requests: {reqs} | Total Tokens: {total_tok} "
        f"(In: {in_tok}, Out: {out_tok}) | Estimated Cost: ${cost:.6f}"
    )
    by_model = summary.get("by_model")
    by_provider = summary.get("by_provider")
    lines: list[str] = []
    if isinstance(by_model, list) and by_model:
        for row in by_model:
            if not isinstance(row, dict):
                continue
            prov = row.get("provider_name", "unknown")
            model = row.get("model_name", "default")
            cnt = int(row.get("request_count", 0) or 0)
            tok = int(row.get("total_tokens", 0) or 0)
            rcost = float(row.get("estimated_cost_usd", 0.0) or 0.0)
            lines.append(f"• {prov} / {model}: {cnt} reqs, {tok} tokens, ${rcost:.6f}")
    elif isinstance(by_provider, list) and by_provider:
        for row in by_provider:
            if not isinstance(row, dict):
                continue
            prov = row.get("provider_name", "unknown")
            cnt = int(row.get("request_count", 0) or 0)
            tok = int(row.get("total_tokens", 0) or 0)
            rcost = float(row.get("estimated_cost_usd", 0.0) or 0.0)
            lines.append(f"• {prov}: {cnt} reqs, {tok} tokens, ${rcost:.6f}")
    return headline, ("\n".join(lines) if lines else "No provider breakdown available.")


class DashboardView(QWidget):
    """Landing dashboard with quick actions, engine readiness, and privacy pledge."""

    def __init__(self, vm: PracticeViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(16)

        title = QLabel("PracticeVision AI — Authorized Practice Assistant")
        title.setProperty("class", "SectionTitle")
        root.addWidget(title)

        subtitle = QLabel(
            "Analyze user-selected mock test and practice assessment screenshots with "
            "adaptive OCR, manual verification, and structured question parsing."
        )
        subtitle.setProperty("class", "SubtleText")
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)

        # Status cards row
        cards_row = QHBoxLayout()
        cards_row.setSpacing(12)

        self._ocr_card, self._ocr_status_lbl = self._make_card(
            "Local OCR Engines",
            self._format_engines(),
        )
        self._adapters_card, self._adapters_lbl = self._make_card(
            "Assessment Adapters",
            ", ".join(a.display_name for a in self._vm.service.registry.list_adapters()),
        )
        self._sessions_card, self._sessions_lbl = self._make_card(
            "Saved Practice Sessions",
            f"{len(self._vm.sessions)} session(s) stored locally (no raw screenshots stored).",
        )

        cards_row.addWidget(self._ocr_card)
        cards_row.addWidget(self._adapters_card)
        cards_row.addWidget(self._sessions_card)
        root.addLayout(cards_row)

        # Cumulative AI Usage card (initialized passively without error popups)
        usage_card = QFrame()
        usage_card.setProperty("class", "Card")
        u_layout = QVBoxLayout(usage_card)
        u_layout.setContentsMargins(16, 14, 16, 14)
        u_layout.setSpacing(8)
        u_head = QHBoxLayout()
        u_title = QLabel("Cumulative Backend API Usage")
        u_title.setStyleSheet("font-weight: 600; font-size: 14px;")
        self._usage_badge = QLabel("Sign In Required")
        self._usage_badge.setProperty("class", "BadgeWarning")
        self._refresh_usage_btn = QPushButton("Refresh Usage")
        self._refresh_usage_btn.setAccessibleName("Refresh Dashboard Usage")
        self._refresh_usage_btn.clicked.connect(lambda: self._vm.refresh_usage(True))
        u_head.addWidget(u_title)
        u_head.addStretch()
        u_head.addWidget(self._usage_badge)
        u_head.addWidget(self._refresh_usage_btn)

        self._usage_summary_lbl = QLabel(
            "Sign in under API Status to view cumulative API usage. "
            "Local OCR and offline practice review remain available."
        )
        self._usage_summary_lbl.setWordWrap(True)
        self._usage_breakdown_lbl = QLabel("")
        self._usage_breakdown_lbl.setProperty("class", "SubtleText")
        self._usage_breakdown_lbl.setWordWrap(True)
        u_layout.addLayout(u_head)
        u_layout.addWidget(self._usage_summary_lbl)
        u_layout.addWidget(self._usage_breakdown_lbl)
        root.addWidget(usage_card)

        # Privacy & Responsible Use card
        privacy_card = QFrame()
        privacy_card.setProperty("class", "Card")
        p_layout = QVBoxLayout(privacy_card)
        p_layout.setContentsMargins(16, 14, 16, 14)
        p_title = QLabel("Authorized Practice & Privacy Policy")
        p_title.setStyleSheet("font-weight: 600; font-size: 14px;")
        p_body = QLabel(
            "• Only user-selected screenshots or authorized practice captures are processed.\n"
            "• No background capture, stealth behavior, or assessment-control bypass.\n"
            "• Screenshots are not stored in session history by default."
        )
        p_body.setProperty("class", "SubtleText")
        p_body.setWordWrap(True)
        p_layout.addWidget(p_title)
        p_layout.addWidget(p_body)
        root.addWidget(privacy_card)

        # Quick Actions
        actions_row = QHBoxLayout()
        import_btn = QPushButton("Import Practice Screenshot")
        import_btn.setObjectName("PrimaryButton")
        import_btn.setAccessibleName("Import Practice Screenshot")
        import_btn.clicked.connect(lambda: self._vm.navigate_requested.emit("import_ocr"))

        review_btn = QPushButton("Open Question Review")
        review_btn.setAccessibleName("Open Question Review")
        review_btn.clicked.connect(lambda: self._vm.navigate_requested.emit("question_review"))

        api_btn = QPushButton("Check API Status")
        api_btn.setAccessibleName("Check API Status")
        api_btn.clicked.connect(lambda: self._vm.navigate_requested.emit("api_status"))

        actions_row.addWidget(import_btn)
        actions_row.addWidget(review_btn)
        actions_row.addWidget(api_btn)
        actions_row.addStretch()
        root.addLayout(actions_row)
        root.addStretch()

        self._vm.history_updated.connect(self._on_history_updated)
        self._vm.usage_state_changed.connect(self._on_usage_state_changed)
        self._vm.usage_updated.connect(self._on_usage_updated)

    def _format_engines(self) -> str:
        engines = self._vm.service.available_ocr_engines()
        if engines:
            return f"Ready: {', '.join(engines)}"
        return (
            "No local OCR engine installed yet. Install `paddleocr` + `paddlepaddle` "
            "or Tesseract + `pytesseract` (manual text entry still works)."
        )

    def _make_card(self, heading: str, body: str) -> tuple[QFrame, QLabel]:
        card = QFrame()
        card.setProperty("class", "Card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(6)
        h_lbl = QLabel(heading)
        h_lbl.setStyleSheet("font-weight: 600; font-size: 14px;")
        b_lbl = QLabel(body)
        b_lbl.setProperty("class", "SubtleText")
        b_lbl.setWordWrap(True)
        b_lbl.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(h_lbl)
        layout.addWidget(b_lbl)
        layout.addStretch()
        return card, b_lbl

    def _set_usage_badge(self, text: str, badge_class: str) -> None:
        self._usage_badge.setText(text)
        self._usage_badge.setProperty("class", badge_class)
        self._usage_badge.style().unpolish(self._usage_badge)
        self._usage_badge.style().polish(self._usage_badge)

    def _on_usage_updated(self, summary: dict[str, Any]) -> None:
        headline, breakdown = format_usage_summary_lines(summary)
        self._usage_summary_lbl.setText(headline)
        self._usage_breakdown_lbl.setText(breakdown)

    def _on_usage_state_changed(self, state: str, message: str, summary: object) -> None:
        if state == "loading":
            self._set_usage_badge("Loading...", "BadgeWarning")
            self._refresh_usage_btn.setEnabled(False)
            self._usage_summary_lbl.setText(message)
            self._usage_breakdown_lbl.setText("")
            return

        self._refresh_usage_btn.setEnabled(True)
        if state in ("ready", "empty") and isinstance(summary, Mapping):
            self._set_usage_badge(
                "Active" if state == "ready" else "No Usage Records",
                "BadgeSuccess" if state == "ready" else "BadgeWarning",
            )
            headline, breakdown = format_usage_summary_lines(summary)
            self._usage_summary_lbl.setText(headline)
            self._usage_breakdown_lbl.setText(breakdown)
        elif state == "signed_out":
            self._set_usage_badge("Sign In Required", "BadgeWarning")
            self._usage_summary_lbl.setText(message)
            self._usage_breakdown_lbl.setText("")
        elif state == "auth_expired":
            self._set_usage_badge("Session Expired", "BadgeError")
            self._usage_summary_lbl.setText(message)
            self._usage_breakdown_lbl.setText("")
        elif state == "auth_invalid":
            self._set_usage_badge("Invalid Token", "BadgeError")
            self._usage_summary_lbl.setText(message)
            self._usage_breakdown_lbl.setText("")
        elif state == "forbidden":
            self._set_usage_badge("Permission Denied", "BadgeError")
            self._usage_summary_lbl.setText(message)
            self._usage_breakdown_lbl.setText("")
        elif state == "offline":
            self._set_usage_badge("Backend Unavailable", "BadgeError")
            self._usage_summary_lbl.setText(
                f"{message}\nLocal OCR and offline practice sessions remain available."
            )
            self._usage_breakdown_lbl.setText("")
        elif state == "timeout":
            self._set_usage_badge("Network Timeout", "BadgeWarning")
            self._usage_summary_lbl.setText(message)
            self._usage_breakdown_lbl.setText("")
        else:
            self._set_usage_badge("Error", "BadgeError")
            self._usage_summary_lbl.setText(message)
            self._usage_breakdown_lbl.setText("")

    def _on_history_updated(self, sessions: list) -> None:
        self._sessions_lbl.setText(
            f"{len(sessions)} session(s) stored locally (no raw screenshots stored)."
        )
