"""Integration tests for activation concurrency, refresh replay, revocation delay, and quotas."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient

from practicevision.ai.provider import AIProvider, ProviderRegistry, ProviderResponse, ProviderUsage
from practicevision.backend.main import create_app
from practicevision.backend.services.auth_service import AuthService
from practicevision.core.config import AppSettings
from practicevision.database.repositories import ActivationRepository, UserRepository


class _QuotaStubProvider(AIProvider):
    name = "nvidia"

    def __init__(self, cost_usd: float = 0.03) -> None:
        super().__init__(default_model="nvidia/nemotron-3.5-bolt-e4b", timeout_seconds=5.0)
        self._cost_usd = cost_usd

    def is_configured(self) -> bool:
        return True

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
            parsed_json={
                "relevant_concepts": ["Algebra"],
                "explanation": "Solved deterministically.",
                "solution_steps": ["Step 1"],
                "final_answer": "A",
                "confidence": 0.95,
            },
            usage=ProviderUsage(
                provider_name=self.name,
                model_name=model,
                input_tokens=100,
                output_tokens=50,
                total_tokens=150,
                estimated_cost_usd=self._cost_usd,
            ),
        )


def _create_admin_headers(client: TestClient, app) -> dict[str, str]:  # type: ignore[no-untyped-def]
    with app.state.container.session_factory() as db:
        UserRepository(db).create(
            email="secadmin@example.com",
            username="sec_admin",
            password_hash=AuthService.hash_password("AdminSecret123!"),
            role="admin",
        )
        db.commit()
    resp = client.post(
        "/api/v1/auth/login",
        json={"username_or_email": "sec_admin", "password": "AdminSecret123!"},
    )
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_concurrent_activation_redemption_respects_device_limit(tmp_path: Path) -> None:
    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'conc_act.db').as_posix()}",
        jwt_secret_key="phase17-concurrency-secret-key-32chars",
        rate_limit_backend="memory",
        rate_limit_requests_per_minute=500,
    )
    app = create_app(settings, init_schema=True)

    with TestClient(app) as client:
        admin_headers = _create_admin_headers(client, app)
        issued = client.post(
            "/api/v1/admin/licenses",
            headers=admin_headers,
            json={"label": "Concurrent Test Key", "max_devices": 2, "expires_in_days": 30},
        )
        assert issued.status_code == 201
        raw_key = issued.json()["activation_key"]
        lic_id = issued.json()["license"]["id"]

        def _attempt_redeem(idx: int) -> int:
            dev_id = f"{idx:02d}" + ("c" * 62)
            r = client.post(
                "/api/v1/activation/redeem",
                json={"activation_key": raw_key, "device_id": dev_id, "device_label": f"VM-{idx}"},
            )
            return r.status_code

        with ThreadPoolExecutor(max_workers=6) as pool:
            statuses = list(pool.map(_attempt_redeem, range(6)))

        assert statuses.count(200) == 2
        assert statuses.count(400) == 4

        with app.state.container.session_factory() as db:
            active_devices = ActivationRepository(db).list_active_devices(lic_id)
            assert len(active_devices) == 2


def test_refresh_replay_and_immediate_revocation_propagation(tmp_path: Path) -> None:
    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'replay_rev.db').as_posix()}",
        jwt_secret_key="phase17-replay-revocation-secret-32chars",
        rate_limit_backend="memory",
        rate_limit_requests_per_minute=200,
    )
    app = create_app(settings, init_schema=True)

    with TestClient(app) as client:
        # 1. User refresh token replay blocked
        reg = client.post(
            "/api/v1/auth/register",
            json={
                "email": "replay@example.com",
                "username": "replay_user",
                "password": "Password123!",
            },
        )
        assert reg.status_code == 201
        user_refresh = reg.json()["refresh_token"]

        ref1 = client.post("/api/v1/auth/refresh", json={"refresh_token": user_refresh})
        assert ref1.status_code == 200
        ref2 = client.post("/api/v1/auth/refresh", json={"refresh_token": user_refresh})
        assert ref2.status_code == 401
        assert ref2.json()["error"]["details"]["reason"] == "replayed"

        # 2. Activation refresh replay blocked + instant revocation propagation
        admin_headers = _create_admin_headers(client, app)
        issued = client.post(
            "/api/v1/admin/licenses",
            headers=admin_headers,
            json={"label": "Revoke Delay Key", "max_devices": 2, "expires_in_days": 30},
        )
        raw_key = issued.json()["activation_key"]
        lic_id = issued.json()["license"]["id"]
        dev_id = "d" * 64

        act = client.post(
            "/api/v1/activation/redeem",
            json={"activation_key": raw_key, "device_id": dev_id, "device_label": "Workstation"},
        )
        assert act.status_code == 200
        act_tok = act.json()["activation_token"]
        act_ref = act.json()["refresh_token"]

        act_ref_ok = client.post(
            "/api/v1/activation/refresh",
            json={"refresh_token": act_ref, "device_id": dev_id},
        )
        assert act_ref_ok.status_code == 200
        latest_ref = act_ref_ok.json()["refresh_token"]
        act_ref_replay = client.post(
            "/api/v1/activation/refresh",
            json={"refresh_token": act_ref, "device_id": dev_id},
        )
        assert act_ref_replay.status_code == 401
        assert act_ref_replay.json()["error"]["details"]["reason"] == "replayed"

        # Revoke license and measure immediate propagation on validate and refresh
        t0 = time.perf_counter()
        rev = client.post(f"/api/v1/admin/licenses/{lic_id}/revoke", headers=admin_headers)
        assert rev.status_code == 200
        val_after = client.post(
            "/api/v1/activation/validate",
            json={"activation_token": act_tok, "device_id": dev_id},
        )
        ref_after = client.post(
            "/api/v1/activation/refresh",
            json={"refresh_token": latest_ref, "device_id": dev_id},
        )
        propagation_ms = (time.perf_counter() - t0) * 1000.0
        assert val_after.status_code == 403
        assert val_after.json()["error"]["details"]["reason"] == "revoked"
        assert ref_after.status_code == 403
        assert ref_after.json()["error"]["details"]["reason"] == "revoked"
        assert propagation_ms < 2000.0


def test_user_ai_daily_quota_monthly_budget_and_model_allowlist(tmp_path: Path) -> None:
    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'quotas.db').as_posix()}",
        jwt_secret_key="phase17-quota-budget-secret-key-32chars",
        rate_limit_backend="memory",
        rate_limit_requests_per_minute=200,
        ai_allowed_models="nvidia/nemotron-3.5-bolt-e4b",
        user_daily_ai_request_limit=2,
        user_monthly_budget_usd=0.05,
        daily_cost_alert_usd=0.02,
    )
    registry = ProviderRegistry(
        [_QuotaStubProvider(cost_usd=0.03)],
        default_provider="nvidia",
        allowed_models=settings.allowed_ai_model_set,
    )
    app = create_app(settings, provider_registry=registry, init_schema=True)

    question_payload = {
        "stem": "Solve 3x = 9.",
        "question_type": "numerical_aptitude",
        "is_mcq": False,
        "options": [],
        "ocr_confidence": 0.96,
        "needs_human_review": False,
        "adapter_name": "generic_practice",
    }

    with TestClient(app) as client:
        reg = client.post(
            "/api/v1/auth/register",
            json={"email": "q@example.com", "username": "quota_user", "password": "Password123!"},
        )
        assert reg.status_code == 201
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

        # Disallowed model is blocked cleanly
        bad_model = client.post(
            "/api/v1/practice/explain",
            headers=headers,
            json={"question": question_payload, "model": "rogue-model-99"},
        )
        assert bad_model.status_code == 502

        # 2 allowed calls succeed (hits both daily request cap 2 and monthly budget 0.05)
        r1 = client.post(
            "/api/v1/practice/explain", headers=headers, json={"question": question_payload}
        )
        assert r1.status_code == 200
        r2 = client.post(
            "/api/v1/practice/explain", headers=headers, json={"question": question_payload}
        )
        assert r2.status_code == 200
        r3 = client.post(
            "/api/v1/practice/explain", headers=headers, json={"question": question_payload}
        )
        assert r3.status_code == 429
        assert r3.json()["error"]["code"] == "QUOTA_EXCEEDED"
        assert "Daily AI request quota" in r3.json()["error"]["message"]

        # Verify monthly budget cap independently when daily request limit is higher
        settings_budget = AppSettings(
            app_env="test",
            database_url=f"sqlite:///{(tmp_path / 'budget.db').as_posix()}",
            jwt_secret_key="phase17-budget-cap-secret-key-32chars",
            rate_limit_backend="memory",
            rate_limit_requests_per_minute=200,
            ai_allowed_models="nvidia/nemotron-3.5-bolt-e4b",
            user_daily_ai_request_limit=50,
            user_monthly_budget_usd=0.05,
        )
        app_budget = create_app(
            settings_budget,
            provider_registry=ProviderRegistry(
                [_QuotaStubProvider(cost_usd=0.06)],
                default_provider="nvidia",
                allowed_models=settings_budget.allowed_ai_model_set,
            ),
            init_schema=True,
        )
        with TestClient(app_budget) as b_client:
            b_reg = b_client.post(
                "/api/v1/auth/register",
                json={
                    "email": "b@example.com",
                    "username": "budget_user",
                    "password": "Password123!",
                },
            )
            b_headers = {"Authorization": f"Bearer {b_reg.json()['access_token']}"}
            assert (
                b_client.post(
                    "/api/v1/practice/explain",
                    headers=b_headers,
                    json={"question": question_payload},
                ).status_code
                == 200
            )
            b_over = b_client.post(
                "/api/v1/practice/explain",
                headers=b_headers,
                json={"question": question_payload},
            )
            assert b_over.status_code == 429
            assert b_over.json()["error"]["code"] == "QUOTA_EXCEEDED"
            assert "Monthly estimated AI budget" in b_over.json()["error"]["message"]
