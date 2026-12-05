"""Unit tests for Phase 17 replay fail-closed policy, allowlists, bootstrap, and bundle hygiene."""

from __future__ import annotations

import importlib.util
import json
import sys
import time
from pathlib import Path

import pytest

from practicevision.ai.provider import AIProvider, ProviderRegistry, ProviderResponse, ProviderUsage
from practicevision.backend.services.auth_service import AuthService
from practicevision.core.config import AppSettings
from practicevision.core.exceptions import (
    AuthenticationError,
    PracticeVisionError,
    ProviderError,
)
from practicevision.database.models import ActivationAuditEvent
from practicevision.database.repositories import UserRepository
from practicevision.database.session import create_db_engine, create_session_factory
from scripts.bootstrap_admin import run_admin_bootstrap

_BUILD_SCRIPT_PATH = Path(__file__).resolve().parents[2] / "packaging" / "build_windows.py"
_SPEC = importlib.util.spec_from_file_location("pv_build_windows", _BUILD_SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_BUILD_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_BUILD_MOD)
audit_bundle_for_secrets = _BUILD_MOD.audit_bundle_for_secrets
verify_release_artifacts = _BUILD_MOD.verify_release_artifacts
write_release_manifest = _BUILD_MOD.write_release_manifest


class _FakeRedisReplayClient:
    def __init__(self) -> None:
        self.keys: set[str] = set()
        self.down = False

    def set(self, key: str, _value: str, ex: int | None = None, nx: bool = False) -> bool:
        _ = ex
        if self.down:
            raise ConnectionError("Redis unavailable")
        if nx and key in self.keys:
            return False
        self.keys.add(key)
        return True


class _DummyProvider(AIProvider):
    def __init__(self, name: str, model: str, configured: bool = True) -> None:
        super().__init__(default_model=model, timeout_seconds=5.0, max_retries=0)
        self.name = name
        self._configured = configured

    def is_configured(self) -> bool:
        return self._configured

    async def _invoke(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        model: str,
        timeout_seconds: float,
    ) -> ProviderResponse:
        _ = (system_prompt, user_prompt, timeout_seconds)
        return ProviderResponse(
            raw_text="{}",
            parsed_json={},
            usage=ProviderUsage(provider_name=self.name, model_name=model),
        )


def test_redis_replay_protection_atomic_and_fail_closed() -> None:
    fake_redis = _FakeRedisReplayClient()
    settings = AppSettings(
        app_env="production",
        jwt_secret_key="p" * 48,
        rate_limit_backend="redis",
        redis_fail_closed_replay=True,
    )
    auth_a = AuthService(settings, redis_client=fake_redis)
    auth_b = AuthService(settings, redis_client=fake_redis)
    future_exp = int(time.time()) + 3600

    # Shared across two independent AuthService instances via Redis
    auth_a.consume_refresh_jti("jti-1234", future_exp)
    with pytest.raises(AuthenticationError, match="already been used"):
        auth_b.consume_refresh_jti("jti-1234", future_exp)

    # Missing JTI is always rejected
    with pytest.raises(AuthenticationError, match="missing required replay identifier"):
        auth_a.consume_refresh_jti(None, future_exp)

    # Redis outage must FAIL CLOSED in redis mode (never silent memory fallback)
    fake_redis.down = True
    with pytest.raises(PracticeVisionError) as exc_info:
        auth_a.consume_refresh_jti("jti-outage", future_exp)
    assert exc_info.value.code == "SERVICE_UNAVAILABLE"
    assert exc_info.value.details.get("reason") == "replay_store_unavailable"


def test_provider_registry_allowlist_and_disabled_providers() -> None:
    nvidia = _DummyProvider("nvidia", "nvidia/nemotron-3.5-bolt-e4b", configured=True)
    gemini = _DummyProvider("gemini", "gemini-3-flash-preview", configured=True)
    registry = ProviderRegistry(
        [nvidia, gemini],
        default_provider="nvidia",
        allowed_models={"nvidia/nemotron-3.5-bolt-e4b", "gemini-3-flash-preview"},
        disabled_providers={"nvidia"},
    )

    assert registry.configured_providers() == ["gemini"]
    with pytest.raises(ProviderError, match="disabled by administrator policy"):
        registry.select("nvidia")
    # Default fallback skips disabled nvidia and selects gemini
    selected = registry.select(None)
    assert selected.name == "gemini"

    assert registry.validate_model(gemini, None) == "gemini-3-flash-preview"
    with pytest.raises(ProviderError, match="not permitted by administrator configuration"):
        registry.validate_model(gemini, "unapproved-expensive-model")


def test_bundle_secret_audit_and_release_manifest(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist"
    ai_dir = dist_dir / "PracticeVisionAI"
    web_dir = dist_dir / "PracticeVisionWeb"
    ai_dir.mkdir(parents=True)
    web_dir.mkdir(parents=True)

    (ai_dir / "PracticeVisionAI.exe").write_bytes(b"MZ-dummy-desktop-binary")
    (web_dir / "PracticeVisionWeb.exe").write_bytes(b"MZ-dummy-web-binary")
    (ai_dir / ".env.example").write_text("NVIDIA_API_KEY=\n", encoding="utf-8")

    assert audit_bundle_for_secrets(dist_dir) == []
    manifest_path = write_release_manifest(dist_dir)
    assert (dist_dir / "SHA256SUMS.txt").is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["authenticode_signed"] is False
    assert len(manifest["artifacts"]) == 2
    assert verify_release_artifacts(dist_dir) is True

    # Introduce forbidden artifacts & secret literal and confirm audit blocks release
    (ai_dir / ".env").write_text("NVIDIA_API_KEY=nvapi-1234567890abcdef12345\n", encoding="utf-8")
    findings = audit_bundle_for_secrets(dist_dir)
    assert any(".env" in msg for msg in findings)
    assert verify_release_artifacts(dist_dir) is False


def test_bootstrap_admin_one_time_and_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_url = f"sqlite:///{(tmp_path / 'admin_boot.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("JWT_SECRET_KEY", "z" * 48)
    # Clear cached settings so monkeypatched DATABASE_URL applies cleanly
    from practicevision.core.config import get_settings

    get_settings.cache_clear()
    try:
        # 1. Initial admin bootstrap succeeds
        rc1 = run_admin_bootstrap(
            [
                "--username",
                "ops_admin",
                "--email",
                "ops_admin@example.com",
                "--password",
                "InitialStrongPass123!",
            ]
        )
        assert rc1 == 0

        # 2. Repeated bootstrap is refused cleanly
        rc_dup = run_admin_bootstrap(
            [
                "--username",
                "second_admin",
                "--email",
                "second@example.com",
                "--password",
                "AnotherStrongPass123!",
            ]
        )
        assert rc_dup == 1

        # 3. Simulate suspended admin and require --confirm-recovery
        engine = create_db_engine(db_url)
        factory = create_session_factory(engine)
        with factory() as db:
            admin = UserRepository(db).get_by_username("ops_admin")
            assert admin is not None
            admin.is_active = False
            db.commit()

        rc_no_confirm = run_admin_bootstrap(
            [
                "--recover",
                "--username",
                "ops_admin",
                "--password",
                "RecoveredPass12345!",
            ]
        )
        assert rc_no_confirm == 1

        rc_rec = run_admin_bootstrap(
            [
                "--recover",
                "--confirm-recovery",
                "--username",
                "ops_admin",
                "--password",
                "RecoveredPass12345!",
            ]
        )
        assert rc_rec == 0

        with factory() as db:
            restored = UserRepository(db).get_by_username("ops_admin")
            assert restored is not None
            assert restored.is_active is True
            assert AuthService.verify_password("RecoveredPass12345!", restored.password_hash)
            events = [
                row.event_type
                for row in db.query(ActivationAuditEvent).order_by(ActivationAuditEvent.id.asc())
            ]
            assert "admin_bootstrapped" in events
            assert "admin_recovered" in events
        engine.dispose()
    finally:
        get_settings.cache_clear()
        _ = sys.version_info
