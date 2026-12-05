"""Tests for Admin SaaS Console APIs, RBAC, analytics, license lifecycle, and web authority."""

from __future__ import annotations

import io
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from practicevision.ai.provider import AIProvider, ProviderRegistry, ProviderResponse, ProviderUsage
from practicevision.backend.main import create_app
from practicevision.backend.services.auth_service import AuthService
from practicevision.core.config import AppSettings
from practicevision.database.repositories import UserRepository
from practicevision.vision.confidence import ConfidenceReport
from practicevision.vision.ocr_engine import OCRPipeline, OCRPipelineResult
from practicevision.vision.reading_order import OCRBlock
from practicevision.web_launcher import _validate_or_activate_web_session


class _StubOCRPipeline(OCRPipeline):
    def __init__(self) -> None:
        super().__init__(confidence_threshold=0.75)

    def available_engines(self) -> list[str]:
        return ["stub_ocr"]

    def run_on_image(self, image_path: Path | str, **_kwargs) -> OCRPipelineResult:
        txt = "Q1. 2 + 2 = ?\nA) 3\nB) 4"
        return OCRPipelineResult(
            engine_name="stub_ocr",
            full_text=txt,
            blocks=[OCRBlock(text=txt, confidence=0.95, bbox=(10, 10, 200, 100))],
            confidence=ConfidenceReport(
                mean_confidence=0.95,
                min_confidence=0.95,
                block_count=1,
                low_confidence_count=0,
            ),
            image_width=300,
            image_height=150,
        )


class _StubProvider(AIProvider):
    name = "nvidia"

    def __init__(self) -> None:
        super().__init__(default_model="nvidia/nemotron-3.5-bolt-e4b", timeout_seconds=5.0)

    def is_configured(self) -> bool:
        return True

    async def _invoke(self, *, system_prompt, user_prompt, model, timeout_seconds):
        return ProviderResponse(
            raw_text="{}",
            parsed_json={
                "relevant_concepts": ["Arithmetic"],
                "explanation": "2 + 2 = 4",
                "solution_steps": ["Add 2 and 2"],
                "final_answer": "B",
                "confidence": 0.98,
            },
            usage=ProviderUsage(
                provider_name=self.name,
                model_name=model,
                input_tokens=20,
                output_tokens=15,
                total_tokens=35,
                estimated_cost_usd=0.0,
            ),
        )


def _sample_png_bytes() -> bytes:
    img = Image.new("RGB", (300, 150), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((20, 40), "Q1. 2 + 2 = ?", fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_rbac_role_escalation_blocked_and_admin_console_workflow(tmp_path: Path) -> None:
    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'admin_console.db').as_posix()}",
        jwt_secret_key="phase16-admin-console-secret-key-32-chars",
        rate_limit_backend="memory",
        rate_limit_requests_per_minute=200,
    )
    registry = ProviderRegistry([_StubProvider()], default_provider="nvidia")
    app = create_app(
        settings,
        provider_registry=registry,
        ocr_pipeline=_StubOCRPipeline(),
        init_schema=True,
    )

    with TestClient(app) as client:
        # 1. Public registration cannot grant ADMIN role even if attempted
        reg_resp = client.post(
            "/api/v1/auth/register",
            json={
                "email": "student1@example.com",
                "username": "student1",
                "password": "Password123!",
                "role": "admin",
            },
        )
        assert reg_resp.status_code == 201
        assert reg_resp.json()["user"]["role"] == "user"
        user_tok = reg_resp.json()["access_token"]
        user_headers = {"Authorization": f"Bearer {user_tok}"}

        # Second isolated user
        reg2 = client.post(
            "/api/v1/auth/register",
            json={
                "email": "student2@example.com",
                "username": "student2",
                "password": "Password123!",
            },
        )
        assert reg2.status_code == 201
        user2_id = reg2.json()["user"]["id"]

        # Create real admin directly in backend DB + login to test admin_login audit
        with app.state.container.session_factory() as db:
            UserRepository(db).create(
                email="boss@example.com",
                username="boss_admin",
                password_hash=AuthService.hash_password("AdminPass123!"),
                role="admin",
            )
            db.commit()

        admin_login = client.post(
            "/api/v1/auth/login",
            json={"username_or_email": "boss_admin", "password": "AdminPass123!"},
        )
        assert admin_login.status_code == 200
        assert admin_login.json()["user"]["role"] == "admin"
        admin_tok = admin_login.json()["access_token"]
        admin_headers = {"Authorization": f"Bearer {admin_tok}"}

        # 2. Non-admin access to admin endpoints is rejected & audited
        assert client.get("/api/v1/admin/overview", headers=user_headers).status_code == 403
        assert client.get("/api/v1/admin/users", headers=user_headers).status_code == 403
        assert client.get("/api/v1/admin/licenses", headers=user_headers).status_code == 403
        assert client.get("/api/v1/admin/audit-logs", headers=user_headers).status_code == 403

        # 3. User OCR + AI analytics isolation
        ocr_up = client.post(
            "/api/v1/ocr",
            headers=user_headers,
            files={"file": ("q.png", _sample_png_bytes(), "image/png")},
        )
        assert ocr_up.status_code == 200
        parsed_q = ocr_up.json()["parsed_question"]

        exp_resp = client.post(
            "/api/v1/practice/explain",
            headers=user_headers,
            json={"question": parsed_q},
        )
        assert exp_resp.status_code == 200

        u1_analytics = client.get("/api/v1/usage/analytics?days=7", headers=user_headers).json()
        assert u1_analytics["total_ocr_requests"] == 1
        assert u1_analytics["total_ai_requests"] == 1
        assert u1_analytics["total_tokens"] == 35
        assert len(u1_analytics["daily_activity"]) == 7

        u2_headers = {"Authorization": f"Bearer {reg2.json()['access_token']}"}
        u2_analytics = client.get("/api/v1/usage/analytics?days=7", headers=u2_headers).json()
        assert u2_analytics["total_requests"] == 0

        # 4. Admin creates licenses (active & unused, plus suspended)
        lic_create = client.post(
            "/api/v1/admin/licenses",
            headers=admin_headers,
            json={
                "label": "Student1 Workstation",
                "max_devices": 2,
                "expires_in_days": 30,
                "status": "active",
                "notes": "Spring cohort",
                "assigned_username": "student1",
            },
        )
        assert lic_create.status_code == 201
        raw_key = lic_create.json()["activation_key"]
        lic_id = lic_create.json()["license"]["id"]
        assert lic_create.json()["license"]["notes"] == "Spring cohort"

        # Assigned license visible in student1 /my-licenses (without secret key)
        my_lics = client.get("/api/v1/activation/my-licenses", headers=user_headers)
        assert my_lics.status_code == 200
        assert len(my_lics.json()) == 1
        assert raw_key not in my_lics.text

        # Filter unused licenses before redemption
        unused_page = client.get(
            "/api/v1/admin/licenses?status=unused",
            headers=admin_headers,
        ).json()
        assert unused_page["total"] == 1

        # 5. Redeem via /activation/redeem + share DB authority with web_launcher
        dev_a = "a" * 64
        redeem = client.post(
            "/api/v1/activation/redeem",
            json={
                "activation_key": raw_key,
                "device_id": dev_a,
                "device_label": "Desktop EXE",
            },
        )
        assert redeem.status_code == 200
        assert redeem.json()["active_device_count"] == 1

        # Web launcher shares exact same backend license authority
        assert (
            _validate_or_activate_web_session(
                app,
                settings,
                provided_key=raw_key,
                interactive=False,
            )
            is True
        )

        # Suspend, validate fails -> Restore, validate succeeds -> Expire -> Renew -> Reset Devices -> Revoke
        assert (
            client.post(
                f"/api/v1/admin/licenses/{lic_id}/suspend",
                headers=admin_headers,
            ).json()["status"]
            == "suspended"
        )
        val_susp = client.post(
            "/api/v1/activation/validate",
            json={"activation_token": redeem.json()["activation_token"], "device_id": dev_a},
        )
        assert val_susp.status_code == 403
        assert val_susp.json()["error"]["details"]["reason"] == "suspended"

        assert (
            client.post(
                f"/api/v1/admin/licenses/{lic_id}/restore",
                headers=admin_headers,
            ).json()["status"]
            == "active"
        )
        assert (
            client.post(
                f"/api/v1/admin/licenses/{lic_id}/expire",
                headers=admin_headers,
            ).json()["status"]
            == "expired"
        )
        assert (
            client.post(
                f"/api/v1/admin/licenses/{lic_id}/renew",
                headers=admin_headers,
                json={"expires_in_days": 60},
            ).json()["status"]
            == "active"
        )
        reset_res = client.post(
            f"/api/v1/admin/licenses/{lic_id}/reset-devices",
            headers=admin_headers,
        )
        assert reset_res.status_code == 200
        assert reset_res.json()["active_device_count"] == 0

        # 6. Admin Users search, suspend, restore, and overview metrics
        users_page = client.get(
            "/api/v1/admin/users?search=student1&role=user",
            headers=admin_headers,
        ).json()
        assert users_page["total"] == 1
        s1_id = users_page["items"][0]["id"]
        assert users_page["items"][0]["total_tokens"] == 35

        assert (
            client.post(f"/api/v1/admin/users/{s1_id}/suspend", headers=admin_headers).status_code
            == 200
        )
        blocked_login = client.post(
            "/api/v1/auth/login",
            json={"username_or_email": "student1", "password": "Password123!"},
        )
        assert blocked_login.status_code == 403

        assert (
            client.post(f"/api/v1/admin/users/{s1_id}/restore", headers=admin_headers).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/admin/users/{user2_id}/reset-devices", headers=admin_headers
            ).status_code
            == 200
        )

        overview = client.get("/api/v1/admin/overview?days=7", headers=admin_headers).json()
        assert overview["total_users"] == 3
        assert overview["active_users"] == 3
        assert overview["active_licenses"] == 1
        assert overview["total_ocr_requests"] == 1
        assert overview["total_ai_requests"] == 1
        assert overview["total_tokens"] == 35

        # Audit log records admin actions, denials, and never leaks raw key
        audits = client.get(
            "/api/v1/admin/audit-logs?page=1&page_size=50", headers=admin_headers
        ).json()
        events = {e["event_type"] for e in audits["items"]}
        assert {
            "admin_login",
            "admin_auth_denied",
            "issued",
            "activated",
            "suspended",
            "restored",
            "expired",
            "renewed",
            "device_reset",
            "user_suspended",
            "user_restored",
        }.issubset(events)
        assert raw_key not in str(audits)
