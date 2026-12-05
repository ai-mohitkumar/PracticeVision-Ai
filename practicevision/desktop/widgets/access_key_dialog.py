"""Modal startup dialog for setting or verifying the user's local access key."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from practicevision.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    PracticeVisionError,
)
from practicevision.desktop.services.access_key import (
    MIN_ACCESS_KEY_LENGTH,
    AccessKeyStore,
)
from practicevision.desktop.services.backend_client import (
    BackendAPIClient,
    BackendConnectionError,
    BackendTimeoutError,
)
from practicevision.desktop.services.session_store import PersistedActivationSession


class AccessKeyDialog(QDialog):
    """Startup gate prompting the user to set (first run) or enter their access key."""

    def __init__(
        self,
        store: AccessKeyStore,
        *,
        theme_stylesheet: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._store = store
        self._setup_mode = not store.is_configured()
        self._unlocked = False

        if theme_stylesheet:
            self.setStyleSheet(theme_stylesheet)

        self.setWindowTitle(
            "PracticeVision AI — Set Activation Access Key"
            if self._setup_mode
            else "PracticeVision AI — Activation Access Key"
        )
        self.setMinimumWidth(420)
        self.setModal(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(10)

        heading = QLabel(
            "Set Your Startup Access Key"
            if self._setup_mode
            else "Enter Access Key to Activate PracticeVision AI"
        )
        heading.setProperty("class", "SectionTitle")
        root.addWidget(heading)

        desc = QLabel(
            "Choose a personal access key (minimum 4 characters) to lock this launcher. "
            "Only a salted cryptographic hash is stored locally; "
            "you can change it later in Settings."
            if self._setup_mode
            else "Enter the access key you configured to open PracticeVision AI."
        )
        desc.setProperty("class", "SubtleText")
        desc.setWordWrap(True)
        root.addWidget(desc)

        self._key_input = QLineEdit()
        self._key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_input.setAccessibleName("Access Key Input")
        self._key_input.setPlaceholderText("Enter access key")
        root.addWidget(self._key_input)

        self._confirm_input: QLineEdit | None = None
        if self._setup_mode:
            self._confirm_input = QLineEdit()
            self._confirm_input.setEchoMode(QLineEdit.EchoMode.Password)
            self._confirm_input.setAccessibleName("Confirm Access Key Input")
            self._confirm_input.setPlaceholderText("Confirm access key")
            root.addWidget(self._confirm_input)

        self._error_label = QLabel("")
        self._error_label.setProperty("class", "BadgeError")
        self._error_label.setWordWrap(True)
        self._error_label.setVisible(False)
        root.addWidget(self._error_label)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel_btn = QPushButton("Exit")
        cancel_btn.clicked.connect(self.reject)

        submit_btn = QPushButton("Save & Activate" if self._setup_mode else "Unlock & Open")
        submit_btn.setObjectName("PrimaryButton")
        submit_btn.setDefault(True)
        submit_btn.clicked.connect(self._on_submit)

        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(submit_btn)
        root.addLayout(btn_row)

    @property
    def unlocked(self) -> bool:
        return self._unlocked

    def _show_error(self, message: str) -> None:
        self._error_label.setText(message)
        self._error_label.setVisible(True)

    def _on_submit(self) -> None:
        entered = self._key_input.text().strip()
        if self._setup_mode:
            if len(entered) < MIN_ACCESS_KEY_LENGTH:
                self._show_error(f"Access key must be at least {MIN_ACCESS_KEY_LENGTH} characters.")
                return
            confirm = self._confirm_input.text().strip() if self._confirm_input else ""
            if entered != confirm:
                self._show_error("Access keys do not match.")
                return
            self._store.set_access_key(entered)
            self._unlocked = True
            self.accept()
            return

        if self._store.verify(entered):
            self._unlocked = True
            self.accept()
            return

        self._show_error("Invalid access key. Please try again.")
        self._key_input.clear()
        self._key_input.setFocus()


class ActivationDialog(QDialog):
    """Branded backend activation dialog with DPAPI session validation & device binding."""

    def __init__(
        self,
        backend_client: BackendAPIClient,
        *,
        device_id: str,
        device_label: str,
        initial_error: str = "",
        theme_stylesheet: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._client = backend_client
        self._device_id = device_id
        self._device_label = device_label
        self._activation_session: PersistedActivationSession | None = None

        if theme_stylesheet:
            self.setStyleSheet(theme_stylesheet)

        self.setWindowTitle("PracticeVision AI — Device Activation")
        self.setMinimumWidth(480)
        self.setModal(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 20)
        root.setSpacing(12)

        heading = QLabel("Activate PracticeVision AI")
        heading.setProperty("class", "SectionTitle")
        root.addWidget(heading)

        subtitle = QLabel(
            "Enter your administrator-issued activation key to validate this workstation "
            "with your PracticeVision backend."
        )
        subtitle.setProperty("class", "SubtleText")
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)

        device_card = QFrame()
        device_card.setProperty("class", "Card")
        dc_layout = QVBoxLayout(device_card)
        dc_layout.setContentsMargins(12, 10, 12, 10)
        dc_layout.setSpacing(4)
        short_id = f"{device_id[:8]}...{device_id[-6:]}" if len(device_id) > 16 else device_id
        dc_layout.addWidget(QLabel(f"Device: {device_label}"))
        id_lbl = QLabel(f"Privacy Device ID: {short_id} | Server: {backend_client.base_url}")
        id_lbl.setProperty("class", "SubtleText")
        id_lbl.setWordWrap(True)
        dc_layout.addWidget(id_lbl)
        root.addWidget(device_card)

        self._key_input = QLineEdit()
        self._key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_input.setAccessibleName("Activation Key Input")
        self._key_input.setPlaceholderText("PV-XXXXXX-XXXXXX-XXXXXX")
        root.addWidget(self._key_input)

        self._show_key_chk = QCheckBox("Show activation key")
        self._show_key_chk.toggled.connect(self._toggle_key_visibility)
        root.addWidget(self._show_key_chk)

        # Optional user sign-in inside the activation gate so users don't need a separate dashboard
        auth_lbl = QLabel(
            "Account Sign-In (for OCR/AI API access; Admin role opens full dashboard):"
        )
        auth_lbl.setProperty("class", "SubtleText")
        auth_lbl.setWordWrap(True)
        root.addWidget(auth_lbl)

        auth_row = QHBoxLayout()
        self._username_input = QLineEdit()
        self._username_input.setAccessibleName("Backend Username Input")
        self._username_input.setPlaceholderText("Username or email (optional)")
        self._password_input = QLineEdit()
        self._password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._password_input.setAccessibleName("Backend Password Input")
        self._password_input.setPlaceholderText("Password (optional)")
        auth_row.addWidget(self._username_input)
        auth_row.addWidget(self._password_input)
        root.addLayout(auth_row)
        if self._client.is_authenticated:
            auth_lbl.setVisible(False)
            self._username_input.setVisible(False)
            self._password_input.setVisible(False)

        self._status_label = QLabel("")
        self._status_label.setProperty("class", "BadgeError")
        self._status_label.setWordWrap(True)
        self._status_label.setVisible(False)
        root.addWidget(self._status_label)

        if initial_error:
            self._set_status(initial_error, is_error=True)

        btn_row = QHBoxLayout()
        self._retry_btn = QPushButton("Retry Saved Session")
        self._retry_btn.setVisible(self._client.load_activation_session() is not None)
        self._retry_btn.clicked.connect(self._on_retry_saved)
        btn_row.addWidget(self._retry_btn)
        btn_row.addStretch()

        cancel_btn = QPushButton("Exit")
        cancel_btn.clicked.connect(self.reject)

        self._activate_btn = QPushButton("Activate & Open")
        self._activate_btn.setObjectName("PrimaryButton")
        self._activate_btn.setDefault(True)
        self._activate_btn.clicked.connect(self._on_activate)

        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(self._activate_btn)
        root.addLayout(btn_row)

    @property
    def activation_session(self) -> PersistedActivationSession | None:
        return self._activation_session

    def _toggle_key_visibility(self, checked: bool) -> None:
        self._key_input.setEchoMode(
            QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
        )

    def _set_status(self, message: str, *, is_error: bool) -> None:
        self._status_label.setText(message)
        self._status_label.setProperty("class", "BadgeError" if is_error else "BadgeSuccess")
        self._status_label.style().unpolish(self._status_label)
        self._status_label.style().polish(self._status_label)
        self._status_label.setVisible(True)

    @staticmethod
    def format_activation_error(exc: PracticeVisionError) -> str:
        """Convert backend activation errors into clear, actionable messages."""
        if isinstance(exc, (BackendConnectionError, BackendTimeoutError)):
            return (
                "Backend server is offline or timed out. "
                "Start the PracticeVision backend and click Retry or Activate again."
            )
        reason = str(exc.details.get("reason") or "").lower()
        if reason == "revoked" or reason == "device_revoked":
            return "Activation key or device binding has been revoked by your administrator."
        if reason == "suspended":
            return "This activation license is currently suspended by an administrator."
        if reason == "expired":
            return "Activation license has expired. Contact your administrator to renew."
        if exc.code == "DEVICE_LIMIT_REACHED":
            return exc.message
        if isinstance(exc, (AuthenticationError, AuthorizationError)):
            return exc.message
        return exc.message

    def _maybe_authenticate_user(self) -> None:
        username = self._username_input.text().strip()
        password = self._password_input.text()
        if username and password:
            self._client.login(username_or_email=username, password=password)

    def _on_retry_saved(self) -> None:
        self._set_status("Validating saved activation session...", is_error=False)
        try:
            self._maybe_authenticate_user()
            session = self._client.validate_activation_session(device_id=self._device_id)
        except PracticeVisionError as exc:
            self._set_status(self.format_activation_error(exc), is_error=True)
            self._retry_btn.setVisible(self._client.load_activation_session() is not None)
            return

        self._activation_session = session
        self.accept()

    def _on_activate(self) -> None:
        key = self._key_input.text().strip()
        if len(key) < 8:
            self._set_status("Enter a valid activation key (minimum 8 characters).", is_error=True)
            return

        self._activate_btn.setEnabled(False)
        try:
            self._maybe_authenticate_user()
            session = self._client.activate_license(
                activation_key=key,
                device_id=self._device_id,
                device_label=self._device_label,
            )
        except PracticeVisionError as exc:
            self._set_status(self.format_activation_error(exc), is_error=True)
            self._activate_btn.setEnabled(True)
            return

        self._activation_session = session
        self._set_status(
            f"Activated: {session.label} ({session.key_prefix}) — "
            f"Devices: {session.active_device_count}/{session.max_devices}",
            is_error=False,
        )
        self.accept()
