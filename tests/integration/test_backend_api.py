"""Integration tests for FastAPI v1 endpoints, auth, authorization, rate limits, and validation."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import jwt
from fastapi.testclient import TestClient

from practicevision.ai.gemini_provider import GeminiProvider
from practicevision.ai.openai_provider import OpenAIProvider
from practicevision.ai.provider import ProviderRegistry
from practicevision.backend.main import create_app
from practicevision.core.config import AppSettings


def _make_test_client(
    tmp_path: Path,
    *,
    rate_limit: int = 60,
    max_payload_bytes: int = 1_048_576,
) -> tuple[TestClient, AppSettings]:
    ai_explain_json = json.dumps(
        {
            "relevant_concepts": ["Speed = Distance / Time"],
            "explanation": "120 km / 2 h = 60 km/h.",
            "solution_steps": ["Divide 120 by 2."],
            "final_answer": "B",
            "confidence": 0.94,
            "uncertainty_notes": [],
            "abstained": False,
            "abstention_reason": None,
        }
    )
    ai_verify_json = json.dumps(
        {
            "is_verified": True,
            "confidence": 0.96,
            "detected_errors": [],
            "verification_notes": ["Consistent arithmetic."],
            "suggested_correction": None,
        }
    )

    def _openai_handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        sys_msg = body["messages"][0]["content"]
        content = ai_verify_json if "independent answer verifier" in sys_msg else ai_explain_json
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 60, "completion_tokens": 30, "total_tokens": 90},
            },
        )

    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'api_test.db').as_posix()}",
        jwt_secret_key="test-only-random-signing-secret-with-32-plus-chars",
        rate_limit_requests_per_minute=rate_limit,
        max_json_payload_bytes=max_payload_bytes,
    )
    registry = ProviderRegistry(
        providers=[
            OpenAIProvider(api_key="sk-mock", transport=httpx.MockTransport(_openai_handler)),
            GeminiProvider(api_key=""),
        ],
        default_provider="openai",
    )
    app = create_app(settings, provider_registry=registry, init_schema=True)
    return TestClient(app), settings


def _register_and_token(client: TestClient, email: str, username: str) -> str:
    resp = client.post(
        "/api/v1/auth/register",
        json={"email": email, "username": username, "password": "StrongPassword123!"},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert "password" not in json.dumps(data).lower()
    return str(data["access_token"])


def test_full_api_workflow_auth_parse_explain_verify_usage_and_sessions(tmp_path: Path) -> None:
    client, _ = _make_test_client(tmp_path)
    with client:
        # 1. Public health and readiness
        health = client.get("/api/v1/health")
        assert health.status_code == 200
        assert health.json()["configured_providers"] == ["openai"]
        assert "X-Request-ID" in health.headers

        ready = client.get("/api/v1/ready")
        assert ready.status_code == 200
        assert ready.json()["database"] == "ok"

        # 2. Protected endpoints reject unauthenticated calls
        assert client.get("/api/v1/usage").status_code == 401

        # 3. Register + login
        token_a = _register_and_token(client, "alice@example.com", "alice")
        login = client.post(
            "/api/v1/auth/login",
            json={"username_or_email": "alice", "password": "StrongPassword123!"},
        )
        assert login.status_code == 200
        headers_a = {"Authorization": f"Bearer {token_a}"}

        # 4. Parse question
        parse_resp = client.post(
            "/api/v1/questions/parse",
            headers=headers_a,
            json={
                "text": "Q1. A train travels 120 km in 2 hours. Find its speed.\n(A) 40 km/h\n(B) 60 km/h",
                "ocr_confidence": 0.92,
                "adapter_name": "generic_practice",
            },
        )
        assert parse_resp.status_code == 200
        parsed_q = parse_resp.json()
        assert parsed_q["question_type"] == "numerical_aptitude"

        # 5. Explain & persist
        explain_resp = client.post(
            "/api/v1/practice/explain",
            headers=headers_a,
            json={"question": parsed_q, "session_title": "Speed Mock"},
        )
        assert explain_resp.status_code == 200
        exp_data = explain_resp.json()
        assert exp_data["explanation"]["final_answer"] == "B"
        session_id = exp_data["session_id"]
        explanation_id = exp_data["explanation_id"]

        # 6. Independent verification
        verify_resp = client.post(
            "/api/v1/practice/verify",
            headers=headers_a,
            json={
                "question": parsed_q,
                "proposed_answer": "B",
                "explanation_text": exp_data["explanation"]["explanation"],
                "solution_steps": exp_data["explanation"]["solution_steps"],
                "explanation_id": explanation_id,
            },
        )
        assert verify_resp.status_code == 200
        assert verify_resp.json()["verification"]["is_verified"] is True

        # 7. Usage tracking reflects both explain + verify calls
        usage_resp = client.get("/api/v1/usage", headers=headers_a)
        assert usage_resp.status_code == 200
        assert usage_resp.json()["total_requests"] == 2
        assert usage_resp.json()["total_tokens"] == 180
        assert len(usage_resp.json()["by_model"]) == 1
        assert usage_resp.json()["by_model"][0]["provider_name"] == "openai"

        # 8. Authorization isolation: User B cannot delete User A's session
        token_b = _register_and_token(client, "bob@example.com", "bob")
        headers_b = {"Authorization": f"Bearer {token_b}"}
        forbidden = client.delete(f"/api/v1/sessions/{session_id}", headers=headers_b)
        assert forbidden.status_code == 403

        # 9. User A lists and deletes own session
        sessions_resp = client.get("/api/v1/sessions", headers=headers_a)
        assert sessions_resp.status_code == 200
        assert len(sessions_resp.json()) == 1
        assert sessions_resp.json()[0]["screenshot_stored"] is False

        del_resp = client.delete(f"/api/v1/sessions/{session_id}", headers=headers_a)
        assert del_resp.status_code == 200
        assert client.get("/api/v1/sessions", headers=headers_a).json() == []


def test_expired_jwt_rate_limit_and_payload_limits(tmp_path: Path) -> None:
    client, settings = _make_test_client(tmp_path, rate_limit=3, max_payload_bytes=1024)
    with client:
        # Expired JWT returns 401
        expired_token = jwt.encode(
            {
                "sub": "user-1",
                "username": "alice",
                "role": "user",
                "exp": int((datetime.now(UTC) - timedelta(minutes=5)).timestamp()),
            },
            settings.jwt_secret_key,
            algorithm=settings.jwt_algorithm,
        )
        exp_resp = client.get(
            "/api/v1/usage",
            headers={"Authorization": f"Bearer {expired_token}"},
        )
        assert exp_resp.status_code == 401

        # Oversized payload returns 413
        big_resp = client.post(
            "/api/v1/auth/login",
            json={"username_or_email": "alice", "password": "x" * 1200},
        )
        assert big_resp.status_code == 413

        # Rate limit (3/min) triggers 429 on 4th request
        assert client.get("/api/v1/health").status_code == 200
        # Public /auth/login checks rate limit
        for _ in range(3):
            client.post(
                "/api/v1/auth/login",
                json={"username_or_email": "nobody", "password": "bad"},
            )
        limited = client.post(
            "/api/v1/auth/login",
            json={"username_or_email": "nobody", "password": "bad"},
        )
        assert limited.status_code == 429
        assert "Retry-After" in limited.headers


def test_refresh_token_rotation_and_replay_rejection(tmp_path: Path) -> None:
    client, _settings = _make_test_client(tmp_path, rate_limit=20, max_payload_bytes=65536)
    with client:
        reg = client.post(
            "/api/v1/auth/register",
            json={
                "email": "replay@example.com",
                "username": "replay_user",
                "password": "StrongPassword123!",
            },
        )
        assert reg.status_code == 201
        refresh_1 = reg.json()["refresh_token"]
        assert refresh_1

        rot_1 = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
        assert rot_1.status_code == 200
        refresh_2 = rot_1.json()["refresh_token"]
        assert refresh_2 != refresh_1

        # Replaying refresh_1 must be rejected as 401 replayed
        replay = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
        assert replay.status_code == 401
        assert replay.json()["error"]["details"].get("reason") == "replayed"

        # New rotated refresh_2 still works
        rot_2 = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_2})
        assert rot_2.status_code == 200
