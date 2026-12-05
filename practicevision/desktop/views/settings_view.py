"""Application Settings view (theme, OCR thresholds, privacy/retention, backend URL)."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from practicevision.desktop.services.access_key import (
    MIN_ACCESS_KEY_LENGTH,
    AccessKeyStore,
)
from practicevision.desktop.viewmodels.practice_vm import PracticeViewModel


class SettingsView(QWidget):
    """Settings screen for appearance, OCR thresholds, and privacy retention controls."""

    def __init__(self, vm: PracticeViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        settings = self._vm.service.settings

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(14)

        title = QLabel("Settings & Privacy Controls")
        title.setProperty("class", "SectionTitle")
        layout.addWidget(title)

        card = QFrame()
        card.setProperty("class", "Card")
        form = QFormLayout(card)
        form.setContentsMargins(18, 16, 18, 16)
        form.setSpacing(12)

        self._theme_combo = QComboBox()
        self._theme_combo.setAccessibleName("Application Theme")
        self._theme_combo.addItems(["dark", "light"])
        self._theme_combo.setCurrentText(self._vm.theme)
        self._theme_combo.currentTextChanged.connect(self._vm.set_theme)

        self._threshold_spin = QDoubleSpinBox()
        self._threshold_spin.setAccessibleName("OCR Confidence Threshold")
        self._threshold_spin.setRange(0.30, 0.99)
        self._threshold_spin.setSingleStep(0.05)
        self._threshold_spin.setValue(settings.ocr_confidence_threshold)

        self._store_screenshots_chk = QCheckBox("Store screenshot file paths in session history")
        self._store_screenshots_chk.setAccessibleName("Store Screenshots Option")
        self._store_screenshots_chk.setChecked(settings.store_screenshots_by_default)

        self._retention_spin = QSpinBox()
        self._retention_spin.setAccessibleName("Retention Hours")
        self._retention_spin.setRange(0, 720)
        self._retention_spin.setValue(settings.screenshot_retention_hours)

        self._api_url_edit = QLineEdit(settings.backend_api_url)
        self._api_url_edit.setAccessibleName("Backend API URL")

        form.addRow("Theme:", self._theme_combo)
        form.addRow("OCR Confidence Threshold:", self._threshold_spin)
        form.addRow("Screenshot Privacy:", self._store_screenshots_chk)
        form.addRow("Retention Window (hours):", self._retention_spin)
        form.addRow("Backend API URL:", self._api_url_edit)
        layout.addWidget(card)

        btn_row = QHBoxLayout()
        apply_btn = QPushButton("Apply Settings")
        apply_btn.setObjectName("PrimaryButton")
        apply_btn.setAccessibleName("Apply Settings")
        apply_btn.clicked.connect(self._apply_settings)
        btn_row.addWidget(apply_btn)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        # Startup Access Key Card
        key_card = QFrame()
        key_card.setProperty("class", "Card")
        key_form = QFormLayout(key_card)
        key_form.setContentsMargins(18, 16, 18, 16)
        key_form.setSpacing(10)

        self._access_store = AccessKeyStore(settings.desktop_access_key_path)
        self._access_status_lbl = QLabel(self._format_access_status())
        self._access_status_lbl.setProperty("class", "SubtleText")

        self._new_key_edit = QLineEdit()
        self._new_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._new_key_edit.setPlaceholderText("Minimum 4 characters")

        self._confirm_key_edit = QLineEdit()
        self._confirm_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._confirm_key_edit.setPlaceholderText("Confirm new access key")

        key_btns = QHBoxLayout()
        save_key_btn = QPushButton("Save / Update Access Key")
        save_key_btn.clicked.connect(self._save_access_key)
        clear_key_btn = QPushButton("Reset Access Key")
        clear_key_btn.clicked.connect(self._reset_access_key)
        key_btns.addWidget(save_key_btn)
        key_btns.addWidget(clear_key_btn)
        key_btns.addStretch()

        key_form.addRow("Startup Access Key:", self._access_status_lbl)
        key_form.addRow("New Access Key:", self._new_key_edit)
        key_form.addRow("Confirm Access Key:", self._confirm_key_edit)
        key_form.addRow("", key_btns)
        layout.addWidget(key_card)
        layout.addStretch()

    def _format_access_status(self) -> str:
        return (
            "Configured (startup prompt active)"
            if self._access_store.is_configured()
            else "Not configured yet (will prompt on next launch)"
        )

    def _save_access_key(self) -> None:
        raw = self._new_key_edit.text().strip()
        confirm = self._confirm_key_edit.text().strip()
        if len(raw) < MIN_ACCESS_KEY_LENGTH:
            self._vm.error_occurred.emit(
                "Invalid Access Key",
                f"Access key must be at least {MIN_ACCESS_KEY_LENGTH} characters long.",
            )
            return
        if raw != confirm:
            self._vm.error_occurred.emit("Mismatch", "Access keys do not match.")
            return
        self._access_store.set_access_key(raw)
        self._new_key_edit.clear()
        self._confirm_key_edit.clear()
        self._access_status_lbl.setText(self._format_access_status())
        self._vm.status_changed.emit("Startup access key updated.")

    def _reset_access_key(self) -> None:
        self._access_store.clear()
        self._access_status_lbl.setText(self._format_access_status())
        self._vm.status_changed.emit(
            "Startup access key cleared; next launch will prompt to set one."
        )

    def _apply_settings(self) -> None:
        settings = self._vm.service.settings
        settings.ocr_confidence_threshold = float(self._threshold_spin.value())
        settings.store_screenshots_by_default = self._store_screenshots_chk.isChecked()
        settings.screenshot_retention_hours = int(self._retention_spin.value())
        settings.backend_api_url = self._api_url_edit.text().strip() or settings.backend_api_url
        self._vm.status_changed.emit("Settings updated for current session.")
