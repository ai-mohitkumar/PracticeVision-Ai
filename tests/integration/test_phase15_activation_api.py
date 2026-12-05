"""Integration tests for admin activation API, device binding, revocation, and audit log."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from practicevision.backend.main import create_app
from practicevision.backend.services.auth_service import AuthService
from practicevision.core.config import AppSettings
from practicevision.core.logging import redact_sensitive_text
from practicevision.database.models import ActivationLicense
from practicevision.database.repositories import UserRepository


def _create_user_and_token(
    app,
    *,
    email: str,
    username: str,
    password: str,
    role: str,
) -> dict[str, str]:
    container = app.state.container
    with container.session_factory() as db:
        repo = UserRepository(db)
        user = repo.create(
            email=email,
            username=username,
            password_hash=AuthService.hash_password(password),
            role=role,
        )
        db.commit()
        token, _ = container.auth_service.create_access_token(
            user_id=user.id,
            username=user.username,
            role=user.role,
        )
    return {"Authorization": f"Bearer {token}"}


def test_admin_activation_lifecycle_device_limit_revocation_and_audit(tmp_path: Path) -> None:
    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'act.db').as_posix()}",
        jwt_secret_key="phase15-activation-test-secret-key-32-chars",
        rate_limit_backend="memory",
        rate_limit_requests_per_minute=200,
    )
    app = create_app(settings, init_schema=True)
    with TestClient(app) as client:
        user_headers = _create_user_and_token(
            app,
            email="student@example.com",
            username="student_u",
            password="Password123!",
            role="user",
        )
        admin_headers = _create_user_and_token(
            app,
            email="admin@example.com",
            username="admin_u",
            password="AdminPassword123!",
            role="admin",
        )

        # Standard users must not access admin activation routes
        forbidden = client.post(
            "/api/v1/admin/activations",
            headers=user_headers,
            json={"label": "Unauthorized", "max_devices": 1},
        )
        assert forbidden.status_code == 403
        assert client.get("/api/v1/admin/activations", headers=user_headers).status_code == 403

        # Admin creates activation license
        issued = client.post(
            "/api/v1/admin/activations",
            headers=admin_headers,
            json={
                "label": "Cohort Lab A",
                "max_devices": 1,
                "expires_in_days": 30,
                "assigned_username": "student_u",
            },
        )
        assert issued.status_code == 201
        issued_json = issued.json()
        raw_key = issued_json["activation_key"]
        lic_id = issued_json["license"]["id"]
        assert raw_key.startswith("PV-")
        assert "[REDACTED_ACTIVATION_KEY]" in redact_sensitive_text(f"key={raw_key}")

        # Admin listings never expose raw key or PBKDF2 hash
        listed = client.get("/api/v1/admin/activations", headers=admin_headers)
        assert listed.status_code == 200
        assert raw_key not in listed.text
        assert listed.json()[0]["key_prefix"] == raw_key[:8]

        # Invalid key rejected
        bad_act = client.post(
            "/api/v1/activation/activate",
            json={
                "activation_key": "PV-000000-000000-000000",
                "device_id": "a" * 64,
                "device_label": "Bad Device",
            },
        )
        assert bad_act.status_code == 401

        # First valid device activates successfully
        dev1 = "1" * 64
        act1 = client.post(
            "/api/v1/activation/activate",
            json={
                "activation_key": raw_key,
                "device_id": dev1,
                "device_label": "Windows Workstation 1",
            },
        )
        assert act1.status_code == 200
        act1_data = act1.json()
        assert act1_data["activated"] is True
        assert act1_data["active_device_count"] == 1
        assert act1_data["max_devices"] == 1

        # Second device blocked at device limit=1
        dev2 = "2" * 64
        act2 = client.post(
            "/api/v1/activation/activate",
            json={
                "activation_key": raw_key,
                "device_id": dev2,
                "device_label": "Windows Workstation 2",
            },
        )
        assert act2.status_code == 400
        assert act2.json()["error"]["code"] == "DEVICE_LIMIT_REACHED"

        # Validate & refresh work for dev1
        val1 = client.post(
            "/api/v1/activation/validate",
            json={"activation_token": act1_data["activation_token"], "device_id": dev1},
        )
        assert val1.status_code == 200
        ref1 = client.post(
            "/api/v1/activation/refresh",
            json={"refresh_token": act1_data["refresh_token"], "device_id": dev1},
        )
        assert ref1.status_code == 200

        # Admin raises device limit -> dev2 can now activate
        limit_up = client.patch(
            f"/api/v1/admin/activations/{lic_id}/device-limit",
            headers=admin_headers,
            json={"max_devices": 2},
        )
        assert limit_up.status_code == 200
        assert limit_up.json()["max_devices"] == 2

        act2_ok = client.post(
            "/api/v1/activation/activate",
            json={
                "activation_key": raw_key,
                "device_id": dev2,
                "device_label": "Windows Workstation 2",
            },
        )
        assert act2_ok.status_code == 200
        assert act2_ok.json()["active_device_count"] == 2

        # Deactivating dev2 frees slot
        deact2 = client.post(
            "/api/v1/activation/deactivate",
            json={"activation_token": act2_ok.json()["activation_token"], "device_id": dev2},
        )
        assert deact2.status_code == 200
        assert deact2.json()["deactivated"] is True

        # Admin revocation blocks live validation
        revoked = client.post(
            f"/api/v1/admin/activations/{lic_id}/revoke",
            headers=admin_headers,
            json={"reason": "Cohort ended"},
        )
        assert revoked.status_code == 200
        assert revoked.json()["status"] == "revoked"

        val_revoked = client.post(
            "/api/v1/activation/validate",
            json={"activation_token": ref1.json()["activation_token"], "device_id": dev1},
        )
        assert val_revoked.status_code == 403
        assert val_revoked.json()["error"]["details"]["reason"] == "revoked"

        # Renew restores active status; expiration rejects until renewed
        renewed = client.post(
            f"/api/v1/admin/activations/{lic_id}/renew",
            headers=admin_headers,
            json={"expires_in_days": 60, "max_devices": 3},
        )
        assert renewed.status_code == 200
        assert renewed.json()["status"] == "active"

        # Force DB expiration to test expired rejection
        with app.state.container.session_factory() as db:
            row = db.get(ActivationLicense, lic_id)
            assert row is not None
            row.expires_at = datetime.now(UTC) - timedelta(minutes=5)
            db.commit()

        val_exp = client.post(
            "/api/v1/activation/validate",
            json={"activation_token": ref1.json()["activation_token"], "device_id": dev1},
        )
        assert val_exp.status_code == 403
        assert val_exp.json()["error"]["details"]["reason"] == "expired"

        # Audit events captured all lifecycle transitions without raw key leakage
        audits = client.get(
            f"/api/v1/admin/activations/audit-events?license_id={lic_id}",
            headers=admin_headers,
        )
        assert audits.status_code == 200
        event_types = {e["event_type"] for e in audits.json()}
        assert {"issued", "activated", "validated", "revoked", "renewed"}.issubset(event_types)
        assert raw_key not in audits.text


def test_activation_rate_limit_enforced(tmp_path: Path) -> None:
    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'act_rl.db').as_posix()}",
        jwt_secret_key="phase15-activation-rl-secret-key-32-chars",
        rate_limit_backend="memory",
        rate_limit_requests_per_minute=2,
    )
    app = create_app(settings, init_schema=True)
    with TestClient(app) as client:
        for _ in range(2):
            client.post(
                "/api/v1/activation/activate",
                json={
                    "activation_key": "PV-000000-000000-000000",
                    "device_id": "9" * 64,
                    "device_label": "RL Device",
                },
            )
        limited = client.post(
            "/api/v1/activation/activate",
            json={
                "activation_key": "PV-000000-000000-000000",
                "device_id": "9" * 64,
                "device_label": "RL Device",
            },
        )
        assert limited.status_code == 429
        assert "Retry-After" in limited.headers
