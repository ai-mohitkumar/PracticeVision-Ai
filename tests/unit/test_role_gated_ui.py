"""Tests for activation-only regular-user UX and admin-only dashboard gating."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import httpx
import jwt

from practicevision.core.config import AppSettings
from practicevision.desktop import app as desktop_app
from practicevision.desktop.main_window import MainWindow
from practicevision.desktop.services.backend_client import BackendAPIClient
from practicevision.desktop.services.ocr_workflow import OCRWorkflowService
from practicevision.desktop.services.session_store import PersistedActivationSession
from practicevision.desktop.viewmodels.practice_vm import PracticeViewModel
from practicevision.desktop.widgets.access_key_dialog import ActivationDialog
from practicevision.desktop.widgets.overlay_window import AnswerOverlayWindow


def _make_jwt(role: str) -> str:
    return jwt.encode(
        {
            "sub": "u-1",
            "username": "alice",
            "role": role,
            "token_type": "access",
            "iss": "practicevision-ai",
            "aud": "practicevision-api",
            "exp": 9999999999,
        },
        "test-secret-for-unit-role-check-32b",
        algorithm="HS256",
    )


def test_desktop_role_detection_and_overlay_admin_button(qtbot) -> None:
    cfg = AppSettings(app_env="test")

    user_client = BackendAPIClient("http://test.local/api/v1")
    user_client.set_access_token(_make_jwt("user"), username="alice")
    assert user_client.is_admin is False

    wf_user = OCRWorkflowService(cfg, backend_client=user_client)
    vm_user = PracticeViewModel(wf_user)
    overlay_user = AnswerOverlayWindow(vm_user, on_open_dashboard=lambda: None)
    qtbot.addWidget(overlay_user)
    assert overlay_user._admin_btn.isHidden() is True
    assert overlay_user._sc_capture.key().toString() == "Alt+S"
    assert overlay_user._sc_mcq.key().toString() == "Alt+1"
    assert overlay_user._sc_coding.key().toString() == "Alt+2"

    admin_client = BackendAPIClient("http://test.local/api/v1")
    admin_client.set_access_token(_make_jwt("admin"), username="boss")
    assert admin_client.is_admin is True

    wf_admin = OCRWorkflowService(cfg, backend_client=admin_client)
    vm_admin = PracticeViewModel(wf_admin)
    overlay_admin = AnswerOverlayWindow(vm_admin, on_open_dashboard=lambda: None)
    qtbot.addWidget(overlay_admin)
    assert overlay_admin._admin_btn.isHidden() is False


def test_activation_dialog_optional_login_populates_role(qtbot, tmp_path: Path) -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/auth/login":
            return httpx.Response(
                200,
                json={
                    "access_token": _make_jwt("admin"),
                    "refresh_token": "ref-1",
                    "expires_in_seconds": 1800,
                    "user": {"username": "boss", "role": "admin"},
                },
            )
        if request.url.path == "/api/v1/activation/activate":
            return httpx.Response(
                200,
                json={
                    "activated": True,
                    "license_id": "lic-2",
                    "key_prefix": "PV-111111",
                    "label": "Admin Key",
                    "status": "active",
                    "device_id": "a" * 64,
                    "device_label": "Admin PC",
                    "active_device_count": 1,
                    "max_devices": 2,
                    "expires_at": None,
                    "activation_token": "act-tok",
                    "refresh_token": "act-ref",
                    "expires_in_seconds": 1800,
                },
            )
        return httpx.Response(404)

    client = BackendAPIClient(
        "http://test.local/api/v1",
        transport=httpx.MockTransport(_handler),
    )
    dlg = ActivationDialog(client, device_id="a" * 64, device_label="Admin PC")
    qtbot.addWidget(dlg)
    dlg._username_input.setText("boss")
    dlg._password_input.setText("Password123!")
    dlg._key_input.setText("PV-111111-222222-333333")
    dlg._on_activate()
    assert client.is_admin is True
    assert dlg.activation_session is not None


def test_desktop_main_opens_overlay_only_for_user_and_dashboard_for_admin(
    qtbot,
    tmp_path: Path,
) -> None:
    cfg = AppSettings(
        app_env="test",
        desktop_access_key_path=tmp_path / "no_pin.json",
        desktop_activation_session_path=tmp_path / "act.dpapi",
    )
    sample_act = PersistedActivationSession(
        license_id="lic-u",
        key_prefix="PV-ABCDEF",
        label="Student Key",
        status="active",
        device_id="b" * 64,
        device_label="Student Box",
        active_device_count=1,
        max_devices=2,
        activation_token="act-tok",
        refresh_token="act-ref",
    )

    for role, expect_dashboard, expect_overlay in (
        ("user", False, True),
        ("admin", True, False),
    ):
        client = BackendAPIClient("http://test.local/api/v1")
        client.set_access_token(_make_jwt(role), username="tester")
        client.load_activation_session = lambda: sample_act  # type: ignore[method-assign]
        client.validate_activation_session = lambda **_kw: sample_act  # type: ignore[method-assign]
        wf = OCRWorkflowService(cfg, backend_client=client)
        vm = PracticeViewModel(wf)
        win = MainWindow(vm)
        qtbot.addWidget(win)
        qtbot.addWidget(win.overlay_window)

        with (
            patch.object(desktop_app, "create_application", return_value=(qtbot, win, vm)),
            patch.object(qtbot, "exec", return_value=0)
            if hasattr(qtbot, "exec")
            else patch("PySide6.QtWidgets.QApplication.exec", return_value=0),
        ):
            # Emulate app.main post-setup app.exec return cleanly
            class _FakeApp:
                @staticmethod
                def exec() -> int:
                    return 0

            with patch.object(
                desktop_app, "create_application", return_value=(_FakeApp(), win, vm)
            ):
                rc = desktop_app.main([])
            assert rc == 0
            assert win.isVisible() is expect_dashboard
            assert win.overlay_window.isVisible() is expect_overlay
            win.overlay_window.close()
            win.close()


def test_web_ui_defaults_to_auth_and_licenses_only_for_non_admin() -> None:
    root = Path(__file__).resolve().parents[2] / "practicevision" / "backend" / "web"
    html = (root / "index.html").read_text(encoding="utf-8")
    js = (root / "app.js").read_text(encoding="utf-8")

    assert 'id="nav-tabs" class="nav-tabs hidden"' in html
    assert 'id="view-dashboard" class="tab-view hidden"' in html
    assert 'if (!isAdmin && tabName !== "licenses")' in js
    assert 'el("tab-btn-dashboard").classList.toggle("hidden", !isAdmin);' in js
