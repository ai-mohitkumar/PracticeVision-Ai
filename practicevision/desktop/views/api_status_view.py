"""API Connection Status and PracticeVision Backend Authentication view."""

from __future__ import annotations

from collections.abc import Mapping

from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from practicevision.desktop.viewmodels.practice_vm import PracticeViewModel
from practicevision.desktop.views.dashboard_view import format_usage_summary_lines


class APIStatusView(QWidget):
    """Displays local OCR status, backend health probe, and PracticeVision account sign-in."""

    def __init__(self, vm: PracticeViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(14)

        title = QLabel("API, OCR & Account Status")
        title.setProperty("class", "SectionTitle")
        layout.addWidget(title)

        ocr_card = QFrame()
        ocr_card.setProperty("class", "Card")
        ocr_layout = QVBoxLayout(ocr_card)
        ocr_layout.setContentsMargins(16, 14, 16, 14)
        ocr_heading = QLabel("Local Vision & OCR Runtime")
        ocr_heading.setStyleSheet("font-weight: 600;")
        self._ocr_lbl = QLabel(self._ocr_summary())
        self._ocr_lbl.setWordWrap(True)
        ocr_layout.addWidget(ocr_heading)
        ocr_layout.addWidget(self._ocr_lbl)
        layout.addWidget(ocr_card)

        api_card = QFrame()
        api_card.setProperty("class", "Card")
        api_layout = QVBoxLayout(api_card)
        api_layout.setContentsMargins(16, 14, 16, 14)
        api_heading = QLabel("Backend FastAPI Service")
        api_heading.setStyleSheet("font-weight: 600;")
        self._endpoint_lbl = QLabel(f"Configured URL: {self._vm.service.settings.backend_api_url}")
        self._endpoint_lbl.setProperty("class", "SubtleText")
        self._status_badge = QLabel("Not Checked")
        self._status_badge.setProperty("class", "BadgeWarning")
        self._detail_lbl = QLabel("Click 'Check Connection' to probe /api/v1/health.")
        self._detail_lbl.setWordWrap(True)

        row = QHBoxLayout()
        row.addWidget(self._status_badge)
        check_btn = QPushButton("Check Connection")
        check_btn.setObjectName("PrimaryButton")
        check_btn.setAccessibleName("Check Backend Connection")
        check_btn.clicked.connect(self._check)
        row.addWidget(check_btn)
        row.addStretch()

        api_layout.addWidget(api_heading)
        api_layout.addWidget(self._endpoint_lbl)
        api_layout.addLayout(row)
        api_layout.addWidget(self._detail_lbl)
        layout.addWidget(api_card)

        # PracticeVision Backend Account Sign-In (strictly for PracticeVision backend JWT)
        auth_card = QFrame()
        auth_card.setProperty("class", "Card")
        auth_layout = QVBoxLayout(auth_card)
        auth_layout.setContentsMargins(16, 14, 16, 14)
        auth_layout.setSpacing(10)

        auth_head = QHBoxLayout()
        auth_title = QLabel("PracticeVision Backend Account")
        auth_title.setStyleSheet("font-weight: 600;")
        self._auth_badge = QLabel("Signed Out")
        self._auth_badge.setProperty("class", "BadgeWarning")
        auth_head.addWidget(auth_title)
        auth_head.addStretch()
        auth_head.addWidget(self._auth_badge)
        auth_layout.addLayout(auth_head)

        form = QFormLayout()
        self._email_edit = QLineEdit()
        self._email_edit.setPlaceholderText("user@example.com (for new registration)")
        self._user_edit = QLineEdit()
        self._user_edit.setPlaceholderText("username or email")
        self._pass_edit = QLineEdit()
        self._pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._pass_edit.setPlaceholderText("PracticeVision account password")
        form.addRow("Email (Register):", self._email_edit)
        form.addRow("Username / Email:", self._user_edit)
        form.addRow("Password:", self._pass_edit)
        auth_layout.addLayout(form)

        auth_btns = QHBoxLayout()
        self._login_btn = QPushButton("Sign In")
        self._login_btn.setObjectName("PrimaryButton")
        self._login_btn.clicked.connect(self._do_login)

        self._reg_btn = QPushButton("Register Account")
        self._reg_btn.clicked.connect(self._do_register)

        self._logout_btn = QPushButton("Sign Out")
        self._logout_btn.setEnabled(False)
        self._logout_btn.clicked.connect(self._vm.logout_backend)

        auth_btns.addWidget(self._login_btn)
        auth_btns.addWidget(self._reg_btn)
        auth_btns.addWidget(self._logout_btn)
        auth_btns.addStretch()
        auth_layout.addLayout(auth_btns)

        self._remember_chk = QCheckBox(
            "Keep me signed in on this device (Windows DPAPI-encrypted session)"
        )
        self._remember_chk.setChecked(self._vm.service.backend_client.remember_session)
        self._remember_chk.toggled.connect(self._vm.set_remember_session)
        auth_layout.addWidget(self._remember_chk)

        layout.addWidget(auth_card)

        usage_card = QFrame()
        usage_card.setProperty("class", "Card")
        usage_layout = QVBoxLayout(usage_card)
        usage_layout.setContentsMargins(16, 14, 16, 14)
        usage_head = QHBoxLayout()
        usage_title = QLabel("Backend Usage & Cost Summary")
        usage_title.setStyleSheet("font-weight: 600;")
        self._refresh_usage_btn = QPushButton("Refresh Usage")
        self._refresh_usage_btn.setAccessibleName("Refresh Backend Usage")
        self._refresh_usage_btn.clicked.connect(lambda: self._vm.refresh_usage(True))
        usage_head.addWidget(usage_title)
        usage_head.addStretch()
        usage_head.addWidget(self._refresh_usage_btn)
        self._usage_lbl = QLabel(
            "Sign in to retrieve token and cost usage metrics (local OCR works offline)."
        )
        self._usage_lbl.setWordWrap(True)
        usage_layout.addLayout(usage_head)
        usage_layout.addWidget(self._usage_lbl)
        layout.addWidget(usage_card)

        # Device Activation Status Card
        act_card = QFrame()
        act_card.setProperty("class", "Card")
        act_layout = QVBoxLayout(act_card)
        act_layout.setContentsMargins(16, 14, 16, 14)
        act_head = QHBoxLayout()
        act_title = QLabel("Workstation Activation")
        act_title.setStyleSheet("font-weight: 600;")
        self._act_badge = QLabel("Not Activated")
        self._act_badge.setProperty("class", "BadgeWarning")
        self._deactivate_btn = QPushButton("Deactivate Device")
        self._deactivate_btn.setEnabled(False)
        self._deactivate_btn.clicked.connect(self._vm.deactivate_device)
        act_head.addWidget(act_title)
        act_head.addStretch()
        act_head.addWidget(self._act_badge)
        act_head.addWidget(self._deactivate_btn)
        self._act_detail_lbl = QLabel("Activate via startup dialog with a backend license key.")
        self._act_detail_lbl.setWordWrap(True)
        act_layout.addLayout(act_head)
        act_layout.addWidget(self._act_detail_lbl)
        layout.addWidget(act_card)

        layout.addStretch()

        self._vm.api_status_changed.connect(self._on_status)
        self._vm.auth_changed.connect(self._on_auth_changed)
        self._vm.usage_updated.connect(self._on_usage_updated)
        self._vm.usage_state_changed.connect(self._on_usage_state_changed)
        self._vm.activation_changed.connect(self._on_activation_changed)
        if self._vm.activation_session is not None:
            self._on_activation_changed(True, self._vm.activation_session)
        if self._vm.service.backend_client.is_authenticated:
            self._on_auth_changed(True, self._vm.service.backend_client.username or "")

    def _ocr_summary(self) -> str:
        engines = self._vm.service.available_ocr_engines()
        if engines:
            return f"Available local OCR engines: {', '.join(engines)}"
        return (
            "No local OCR backend detected. Install `paddleocr` + `paddlepaddle` "
            "or Tesseract OCR + `pytesseract`."
        )

    def _check(self) -> None:
        self._endpoint_lbl.setText(f"Configured URL: {self._vm.service.settings.backend_api_url}")
        self._vm.check_api_health()

    def _do_login(self) -> None:
        self._vm.login_backend(self._user_edit.text().strip(), self._pass_edit.text())

    def _do_register(self) -> None:
        self._vm.register_backend(
            self._email_edit.text().strip(),
            self._user_edit.text().strip(),
            self._pass_edit.text(),
        )

    def _on_status(self, connected: bool, message: str) -> None:
        self._status_badge.setText("Connected" if connected else "Offline / Unreachable")
        self._status_badge.setProperty("class", "BadgeSuccess" if connected else "BadgeError")
        self._status_badge.style().unpolish(self._status_badge)
        self._status_badge.style().polish(self._status_badge)
        self._detail_lbl.setText(message)

    def _on_auth_changed(self, signed_in: bool, username: str) -> None:
        self._auth_badge.setText(f"Signed in: {username}" if signed_in else "Signed Out")
        self._auth_badge.setProperty("class", "BadgeSuccess" if signed_in else "BadgeWarning")
        self._auth_badge.style().unpolish(self._auth_badge)
        self._auth_badge.style().polish(self._auth_badge)
        self._logout_btn.setEnabled(signed_in)
        if not signed_in:
            self._usage_lbl.setText(
                "Sign in to retrieve token and cost usage metrics (local OCR works offline)."
            )

    def _on_usage_updated(self, summary: dict[str, object]) -> None:
        headline, breakdown = format_usage_summary_lines(summary)
        self._usage_lbl.setText(f"{headline}\n{breakdown}")

    def _on_usage_state_changed(self, state: str, message: str, summary: object) -> None:
        if state == "loading":
            self._refresh_usage_btn.setEnabled(False)
            self._usage_lbl.setText(message)
            return
        self._refresh_usage_btn.setEnabled(True)
        if state in ("ready", "empty") and isinstance(summary, Mapping):
            headline, breakdown = format_usage_summary_lines(summary)
            self._usage_lbl.setText(f"{headline}\n{breakdown}")
        else:
            self._usage_lbl.setText(message)

    def _on_activation_changed(self, active: bool, session: object) -> None:
        self._deactivate_btn.setEnabled(active)
        if not active or session is None:
            self._act_badge.setText("Not Activated")
            self._act_badge.setProperty("class", "BadgeWarning")
            self._act_detail_lbl.setText("No active license session bound to this device.")
        else:
            prefix = getattr(session, "key_prefix", "")
            label = getattr(session, "label", "Licensed")
            cnt = getattr(session, "active_device_count", 1)
            mx = getattr(session, "max_devices", 1)
            exp = getattr(session, "expires_at", None) or "No expiration"
            self._act_badge.setText(f"Active ({prefix})")
            self._act_badge.setProperty("class", "BadgeSuccess")
            self._act_detail_lbl.setText(
                f"License: {label} | Bound Devices: {cnt}/{mx} | Expires: {exp}"
            )
        self._act_badge.style().unpolish(self._act_badge)
        self._act_badge.style().polish(self._act_badge)
