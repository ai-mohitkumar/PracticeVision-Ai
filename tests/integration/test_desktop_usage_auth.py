"""Integration and unit tests for desktop cumulative API usage authentication & session handling."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient
from PySide6.QtWidgets import QMessageBox

from practicevision.ai.openai_provider import OpenAIProvider
from practicevision.ai.provider import ProviderRegistry
from practicevision.backend.main import create_app
from practicevision.core.config import AppSettings
from practicevision.core.exceptions import AuthenticationError, AuthorizationError
from practicevision.desktop.main_window import MainWindow
from practicevision.desktop.services.backend_client import (
    BackendAPIClient,
    BackendConnectionError,
    BackendTimeoutError,
)
from practicevision.desktop.services.ocr_workflow import OCRWorkflowService
from practicevision.desktop.services.session_store import DesktopSessionStore
from practicevision.desktop.viewmodels.practice_vm import PracticeViewModel
from practicevision.desktop.views.dashboard_view import DashboardView
from practicevision.vision.ocr_engine import OCRPipeline
from practicevision.vision.reading_order import OCRBlock
from tests.fixtures.ocr_fixtures import StubOCREngine, create_practice_screenshot


class _BridgeTransport(httpx.BaseTransport):
    def __init__(self, tc: TestClient) -> None:
        self._tc = tc

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("ascii")
        r = self._tc.request(
            method=request.method,
            url=path,
            headers=dict(request.headers),
            content=request.content,
        )
        return httpx.Response(status_code=r.status_code, headers=dict(r.headers), content=r.content)


def _make_settings(tmp_path: Path) -> AppSettings:
    return AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'usage_auth.db').as_posix()}",
        local_sessions_path=tmp_path / "sessions.json",
        jwt_secret_key="usage-auth-test-signing-secret-with-32-chars",
        backend_api_url="http://testserver/api/v1",
    )


def _make_jwt(
    *,
    secret: str,
    exp_delta: timedelta,
    token_type: str = "access",  # noqa: S107
) -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": "user-1",
            "username": "alice",
            "role": "user",
            "token_type": token_type,
            "iss": "practicevision-ai",
            "aud": "practicevision-api",
            "iat": int(now.timestamp()),
            "exp": int((now + exp_delta).timestamp()),
        },
        secret,
        algorithm="HS256",
    )


def test_authenticated_usage_and_token_refresh_retry(tmp_path: Path) -> None:
    observed_auth_headers: list[str] = []
    explain_json = json.dumps(
        {
            "relevant_concepts": ["Algebra"],
            "explanation": "x = 5.",
            "solution_steps": ["x = 5"],
            "final_answer": "A",
            "confidence": 0.95,
            "uncertainty_notes": [],
            "abstained": False,
            "abstention_reason": None,
        }
    )

    def _ai_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": explain_json}}],
                "usage": {"prompt_tokens": 40, "completion_tokens": 20, "total_tokens": 60},
            },
        )

    settings = _make_settings(tmp_path)
    registry = ProviderRegistry(
        [OpenAIProvider(api_key="sk-mock", transport=httpx.MockTransport(_ai_handler))],
        default_provider="openai",
    )
    app = create_app(settings, provider_registry=registry, init_schema=True)

    with TestClient(app) as tc:
        base_bridge = _BridgeTransport(tc)

        class _HeaderRecordingTransport(httpx.BaseTransport):
            def handle_request(self, request: httpx.Request) -> httpx.Response:
                auth = request.headers.get("authorization")
                if auth:
                    observed_auth_headers.append(auth)
                return base_bridge.handle_request(request)

        client = BackendAPIClient(
            settings.backend_api_url,
            transport=_HeaderRecordingTransport(),
        )
        # 1. Missing token raises explicit reason="missing"
        with pytest.raises(AuthenticationError) as missing_exc:
            client.get_usage()
        assert missing_exc.value.details.get("reason") == "missing"

        # 2. Register and receive access + refresh tokens, then authenticate /usage
        username = client.register(
            email="usage@example.com",
            username="usage_user",
            password="StrongPassword123!",
        )
        assert username == "usage_user"
        assert client.is_authenticated is True
        assert client.has_refresh_token is True

        empty_summary = client.get_usage()
        assert empty_summary["total_requests"] == 0
        assert observed_auth_headers[-1].startswith("Bearer ")
        original_token = observed_auth_headers[-1].removeprefix("Bearer ")
        # Token is a signed JWT, not a provider API key
        assert len(original_token.split(".")) == 3

        # 3. Simulate expired access token with valid refresh token -> automatic /auth/refresh + retry
        expired_access = _make_jwt(
            secret=settings.jwt_secret_key,
            exp_delta=timedelta(minutes=-5),
        )
        client.set_access_token(expired_access, username="usage_user")
        assert client.is_token_expired() is True
        assert client.is_authenticated is True  # refresh token still valid

        refreshed_summary = client.get_usage()
        assert refreshed_summary["total_requests"] == 0
        new_token = observed_auth_headers[-1].removeprefix("Bearer ")
        assert new_token != expired_access
        assert new_token != original_token


def test_usage_client_error_classification_and_credential_clearing() -> None:
    def _make_client(handler) -> BackendAPIClient:
        return BackendAPIClient(
            "http://mock.local/api/v1",
            transport=httpx.MockTransport(handler),
        )

    # Expired token without refresh token -> detected before HTTP call & cleared
    client_exp = _make_client(lambda req: httpx.Response(200, json={}))
    client_exp.set_access_token(
        _make_jwt(secret="s" * 32, exp_delta=timedelta(minutes=-2)),
        username="alice",
    )
    with pytest.raises(AuthenticationError) as exc_exp:
        client_exp.get_usage()
    assert exc_exp.value.details.get("reason") == "expired"
    assert client_exp.is_authenticated is False

    # Invalid token rejected by backend 401 -> clears stale token & raises reason="invalid"
    client_inv = _make_client(
        lambda req: httpx.Response(
            401,
            json={
                "error": {
                    "code": "AUTHENTICATION_ERROR",
                    "message": "Invalid authentication token.",
                }
            },
        )
    )
    client_inv.set_access_token("not-a-valid-jwt", username="alice")
    with pytest.raises(AuthenticationError) as exc_inv:
        client_inv.get_usage()
    assert exc_inv.value.details.get("reason") == "invalid"
    assert client_inv.is_authenticated is False

    # HTTP 403 -> AuthorizationError (Permission denied), keeps authenticated credentials intact
    client_403 = _make_client(
        lambda req: httpx.Response(
            403,
            json={"error": {"code": "AUTHORIZATION_ERROR", "message": "User account is disabled."}},
        )
    )
    valid_jwt = _make_jwt(secret="s" * 32, exp_delta=timedelta(minutes=20))
    client_403.set_access_token(valid_jwt, username="alice")
    with pytest.raises(AuthorizationError):
        client_403.get_usage()
    assert client_403.is_authenticated is True

    # Timeout vs unreachable
    def _timeout(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=req)

    client_timeout = _make_client(_timeout)
    client_timeout.set_access_token(valid_jwt, username="alice")
    with pytest.raises(BackendTimeoutError):
        client_timeout.get_usage()

    def _unreachable(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=req)

    client_offline = _make_client(_unreachable)
    client_offline.set_access_token(valid_jwt, username="alice")
    with pytest.raises(BackendConnectionError):
        client_offline.get_usage()


def test_desktop_dashboard_login_auto_refresh_empty_offline_and_dedup_dialogs(
    qtbot, monkeypatch, tmp_path: Path
) -> None:
    shown_dialogs: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda _parent, title, msg: shown_dialogs.append((title, msg))),
    )

    explain_json = json.dumps(
        {
            "relevant_concepts": ["Math"],
            "explanation": "2 + 2 = 4.",
            "solution_steps": ["Add 2 and 2"],
            "final_answer": "B",
            "confidence": 0.99,
            "uncertainty_notes": [],
            "abstained": False,
            "abstention_reason": None,
        }
    )

    def _ai_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": explain_json}}],
                "usage": {"prompt_tokens": 30, "completion_tokens": 15, "total_tokens": 45},
            },
        )

    settings = _make_settings(tmp_path)
    registry = ProviderRegistry(
        [OpenAIProvider(api_key="sk-mock", transport=httpx.MockTransport(_ai_handler))],
        default_provider="openai",
    )
    app = create_app(settings, provider_registry=registry, init_schema=True)

    with TestClient(app) as tc:
        bridge = _BridgeTransport(tc)
        client = BackendAPIClient(settings.backend_api_url, transport=bridge)
        stub_ocr = StubOCREngine(
            [
                OCRBlock(text="Q1. What is 2 + 2?", confidence=0.95, bbox=(20, 40, 260, 70)),
                OCRBlock(text="(A) 3", confidence=0.95, bbox=(20, 90, 120, 115)),
                OCRBlock(text="(B) 4", confidence=0.95, bbox=(20, 130, 120, 155)),
            ]
        )
        service = OCRWorkflowService(
            settings,
            ocr_pipeline=OCRPipeline(engines=[stub_ocr]),
            backend_client=client,
        )
        vm = PracticeViewModel(service)
        window = MainWindow(vm)
        qtbot.addWidget(window)
        dashboard = window._stack.widget(0)
        assert isinstance(dashboard, DashboardView)

        # Dashboard initializes without opening any "Sign In Required" dialog
        assert shown_dialogs == []
        assert "Sign in" in dashboard._usage_summary_lbl.text()

        # Local OCR still works offline / signed out without requiring usage login
        screenshot = create_practice_screenshot(tmp_path / "dash_offline.png")
        vm.load_screenshot(str(screenshot))
        with qtbot.waitSignal(vm.ocr_completed, timeout=5000):
            vm.run_ocr()
        assert vm.current_question is not None

        # Repeated unauthenticated usage refreshes show Sign In Required dialog at most once
        with qtbot.waitSignal(vm.usage_state_changed, timeout=5000):
            vm.refresh_usage()
        with qtbot.waitSignal(vm.usage_state_changed, timeout=5000):
            vm.refresh_usage()
        assert len(shown_dialogs) == 1
        assert shown_dialogs[0][0] == "Sign In Required"

        # Registering / logging in automatically refreshes usage (empty state -> 0 requests)
        with qtbot.waitSignal(vm.usage_updated, timeout=5000):
            vm.register_backend("dash@example.com", "dash_user", "StrongPassword123!")
        assert "No Usage Records" in dashboard._usage_badge.text()
        assert "Requests: 0" in dashboard._usage_summary_lbl.text()

        # Logout, generate backend activity elsewhere or log back in -> automatic refresh works
        vm.logout_backend()
        with qtbot.waitSignal(vm.usage_updated, timeout=5000):
            vm.login_backend("dash_user", "StrongPassword123!")

        # Trigger one explanation then refresh usage -> verifies provider/model breakdown on dashboard
        with qtbot.waitSignal(vm.explanation_completed, timeout=5000):
            vm.request_explanation("openai")
        with qtbot.waitSignal(vm.usage_updated, timeout=5000):
            vm.refresh_usage()
        assert dashboard._usage_badge.text() == "Active"
        assert "Requests: 1 | Total Tokens: 45" in dashboard._usage_summary_lbl.text()
        assert "openai / gpt-4o-mini" in dashboard._usage_breakdown_lbl.text()

        # Simulate offline error via monkeypatched transport -> shows Backend Unavailable, not Sign In Required
        def _offline_handler(req: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("Connection refused", request=req)

        client._transport = httpx.MockTransport(_offline_handler)
        with qtbot.waitSignal(
            vm.usage_state_changed,
            check_params_cb=lambda state, _msg, _sum: state != "loading",
            timeout=5000,
        ):
            vm.refresh_usage()
        assert dashboard._usage_badge.text() == "Backend Unavailable"
        assert shown_dialogs[-1][0] == "Backend Unavailable"


def test_dpapi_session_persistence_restores_across_restarts_and_wipes_on_logout(
    qtbot, monkeypatch, tmp_path: Path
) -> None:
    shown_dialogs: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda _parent, title, msg: shown_dialogs.append((title, msg))),
    )

    session_file = tmp_path / "auth_session.dpapi"
    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'persist_auth.db').as_posix()}",
        local_sessions_path=tmp_path / "sessions.json",
        desktop_remember_session=True,
        desktop_session_path=session_file,
        jwt_secret_key="persist-auth-test-signing-secret-32chars",
        backend_api_url="http://testserver/api/v1",
    )
    app = create_app(settings, init_schema=True)

    with TestClient(app) as tc:
        bridge = _BridgeTransport(tc)
        store_1 = DesktopSessionStore(session_file)
        client_1 = BackendAPIClient(
            settings.backend_api_url,
            transport=bridge,
            session_store=store_1,
            remember_session=True,
        )
        client_1.register(
            email="persist@example.com",
            username="persist_user",
            password="StrongPassword123!",
        )
        assert session_file.exists()
        raw_bytes = session_file.read_bytes()
        assert b"persist_user" not in raw_bytes
        assert b"eyJ" not in raw_bytes  # DPAPI ciphertext, never plaintext JWT on disk

        # Restart simulation: fresh BackendAPIClient + PracticeViewModel + MainWindow restores session
        store_2 = DesktopSessionStore(session_file)
        client_2 = BackendAPIClient(
            settings.backend_api_url,
            transport=bridge,
            session_store=store_2,
            remember_session=True,
        )
        assert client_2.is_authenticated is True
        assert client_2.username == "persist_user"

        service_2 = OCRWorkflowService(settings, backend_client=client_2)
        vm_2 = PracticeViewModel(service_2)
        window_2 = MainWindow(vm_2)
        qtbot.addWidget(window_2)
        dashboard_2 = window_2._stack.widget(0)
        assert isinstance(dashboard_2, DashboardView)

        with qtbot.waitSignal(vm_2.usage_updated, timeout=5000):
            pass
        assert dashboard_2._usage_badge.text() == "No Usage Records"
        assert shown_dialogs == []

        # Signing out wipes DPAPI file securely
        vm_2.logout_backend()
        assert not session_file.exists()
        assert client_2.is_authenticated is False


def test_dpapi_remember_disabled_invalid_refresh_and_cross_account_rejection(
    monkeypatch, tmp_path: Path
) -> None:
    session_file = tmp_path / "disabled_or_tampered.dpapi"
    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'dpapi_edge.db').as_posix()}",
        local_sessions_path=tmp_path / "sessions.json",
        desktop_remember_session=False,
        desktop_session_path=session_file,
        jwt_secret_key="dpapi-edge-test-signing-secret-32chars",
        backend_api_url="http://testserver/api/v1",
    )
    app = create_app(settings, init_schema=True)

    with TestClient(app) as tc:
        bridge = _BridgeTransport(tc)
        store = DesktopSessionStore(session_file)

        # 1. Remember-me disabled: login succeeds in RAM only; restart requires login
        client_no_remember = BackendAPIClient(
            settings.backend_api_url,
            transport=bridge,
            session_store=store,
            remember_session=False,
        )
        client_no_remember.register(
            email="noreme@example.com",
            username="noreme_user",
            password="StrongPassword123!",
        )
        assert client_no_remember.is_authenticated is True
        assert not session_file.exists()

        restarted_no_remember = BackendAPIClient(
            settings.backend_api_url,
            transport=bridge,
            session_store=store,
            remember_session=False,
        )
        assert restarted_no_remember.is_authenticated is False

        # 2. Remember-me enabled with expired access token + invalid refresh token -> wipes file
        client_enabled = BackendAPIClient(
            settings.backend_api_url,
            transport=bridge,
            session_store=store,
            remember_session=True,
        )
        expired_access = _make_jwt(
            secret=settings.jwt_secret_key,
            exp_delta=timedelta(minutes=-5),
        )
        invalid_refresh = _make_jwt(
            secret="wrong-secret-key-simulating-other-secret",
            exp_delta=timedelta(hours=1),
            token_type="refresh",
        )
        client_enabled.set_access_token(
            expired_access,
            username="noreme_user",
            refresh_token=invalid_refresh,
        )
        assert session_file.exists()

        restarted_invalid_refresh = BackendAPIClient(
            settings.backend_api_url,
            transport=bridge,
            session_store=DesktopSessionStore(session_file),
            remember_session=True,
        )
        with pytest.raises(AuthenticationError):
            restarted_invalid_refresh.get_usage()
        assert restarted_invalid_refresh.is_authenticated is False
        assert not session_file.exists()

        # 3. Corrupted / other-Windows-account DPAPI ciphertext -> fails safe and clears file
        client_enabled.login(
            username_or_email="noreme_user",
            password="StrongPassword123!",
        )
        assert session_file.exists()

        import practicevision.desktop.services.session_store as store_mod

        def _other_account_unprotect(_blob: bytes) -> bytes:
            raise OSError("CryptUnprotectData failed: different Windows user profile.")

        monkeypatch.setattr(store_mod, "_dpapi_unprotect", _other_account_unprotect)
        other_account_client = BackendAPIClient(
            settings.backend_api_url,
            transport=bridge,
            session_store=DesktopSessionStore(session_file),
            remember_session=True,
        )
        assert other_account_client.is_authenticated is False
        assert not session_file.exists()


def test_explain_401_syncs_signed_out_state_and_clears_dpapi(
    qtbot, monkeypatch, tmp_path: Path
) -> None:
    shown_dialogs: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda _parent, title, msg: shown_dialogs.append((title, msg))),
    )

    session_file = tmp_path / "explain_401.dpapi"
    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'explain_401.db').as_posix()}",
        local_sessions_path=tmp_path / "sessions.json",
        desktop_remember_session=True,
        desktop_session_path=session_file,
        jwt_secret_key="explain-401-sync-test-secret-with-32-chars",
        backend_api_url="http://mock.local/api/v1",
    )

    def _explain_401_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/health"):
            return httpx.Response(200, json={"status": "ok", "configured_providers": ["openai"]})
        if req.url.path.endswith("/usage"):
            return httpx.Response(
                200,
                json={
                    "user_id": "u1",
                    "total_requests": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "total_tokens": 0,
                    "estimated_cost_usd": 0.0,
                    "by_provider": [],
                    "by_model": [],
                },
            )
        return httpx.Response(
            401,
            json={
                "error": {
                    "code": "AUTHENTICATION_ERROR",
                    "message": "Access token has expired.",
                }
            },
        )

    client = BackendAPIClient(
        settings.backend_api_url,
        transport=httpx.MockTransport(_explain_401_handler),
        session_store=DesktopSessionStore(session_file),
        remember_session=True,
    )
    client.set_access_token(
        _make_jwt(secret=settings.jwt_secret_key, exp_delta=timedelta(minutes=20)),
        username="alice",
    )
    assert session_file.exists()

    service = OCRWorkflowService(settings, backend_client=client)
    vm = PracticeViewModel(service)
    vm.apply_corrected_text("Q1. Find x if x + 1 = 2.\n(A) 1\n(B) 2")
    window = MainWindow(vm)
    qtbot.addWidget(window)
    dashboard = window._stack.widget(0)
    assert isinstance(dashboard, DashboardView)

    with qtbot.waitSignal(vm.error_occurred, timeout=5000) as err_sig:
        vm.request_explanation("openai")
    assert client.is_authenticated is False
    assert not session_file.exists()
    assert dashboard._usage_badge.text() == "Session Expired"
    assert err_sig.args[0] == "Session Expired"
    assert shown_dialogs[-1][0] == "Session Expired"
