"""Phase 18 tests for trusted-proxy X-Forwarded-For enforcement and Alembic downgrade roundtrip."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

from practicevision.backend.main import create_app
from practicevision.core.config import AppSettings
from practicevision.database.models import Base
from practicevision.database.session import create_db_engine


@pytest.mark.asyncio
async def test_spoofed_forwarded_for_rejected_when_proxy_untrusted(tmp_path: Path) -> None:
    # 1. Proxy trust disabled: varying X-Forwarded-For must NOT bypass IP rate limiting
    settings_off = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'proxy_off.db').as_posix()}",
        jwt_secret_key="phase18-proxy-off-secret-key-32-chars",
        rate_limit_backend="memory",
        rate_limit_requests_per_minute=2,
        trusted_proxy_headers=False,
    )
    app_off = create_app(settings_off, init_schema=False)
    Base.metadata.create_all(bind=app_off.state.container.engine)
    transport_off = httpx.ASGITransport(app=app_off, client=("127.0.0.1", 50001))

    async with httpx.AsyncClient(transport=transport_off, base_url="http://testserver") as ac:
        r1 = await ac.post(
            "/api/v1/auth/login",
            json={"username_or_email": "nope", "password": "wrongpassword"},
            headers={"X-Forwarded-For": "203.0.113.10"},
        )
        r2 = await ac.post(
            "/api/v1/auth/login",
            json={"username_or_email": "nope", "password": "wrongpassword"},
            headers={"X-Forwarded-For": "203.0.113.11"},
        )
        r3 = await ac.post(
            "/api/v1/auth/login",
            json={"username_or_email": "nope", "password": "wrongpassword"},
            headers={"X-Forwarded-For": "203.0.113.12"},
        )
        assert r1.status_code == 401
        assert r2.status_code == 401
        assert r3.status_code == 429

    # 2. Proxy trust enabled ONLY for 10.99.0.0/16: untrusted 198.51.100.5 peer cannot spoof XFF,
    #    while trusted 10.99.0.2 proxy gets isolated buckets per real client IP.
    settings_on = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'proxy_on.db').as_posix()}",
        jwt_secret_key="phase18-proxy-on-secret-key-32-chars",
        rate_limit_backend="memory",
        rate_limit_requests_per_minute=1,
        trusted_proxy_headers=True,
        trusted_proxy_cidrs="10.99.0.0/16",
    )
    app_on = create_app(settings_on, init_schema=False)
    Base.metadata.create_all(bind=app_on.state.container.engine)

    untrusted_peer = httpx.ASGITransport(app=app_on, client=("198.51.100.5", 50002))
    async with httpx.AsyncClient(transport=untrusted_peer, base_url="http://testserver") as ac:
        assert (
            await ac.post(
                "/api/v1/auth/login",
                json={"username_or_email": "nope", "password": "wrongpassword"},
                headers={"X-Forwarded-For": "203.0.113.21"},
            )
        ).status_code == 401
        # Spoofed header ignored; hits rate limit on peer 198.51.100.5
        assert (
            await ac.post(
                "/api/v1/auth/login",
                json={"username_or_email": "nope", "password": "wrongpassword"},
                headers={"X-Forwarded-For": "203.0.113.22"},
            )
        ).status_code == 429

    trusted_peer = httpx.ASGITransport(app=app_on, client=("10.99.0.2", 50003))
    async with httpx.AsyncClient(transport=trusted_peer, base_url="http://testserver") as ac:
        # Distinct real client IPs from trusted proxy get independent rate-limit buckets
        assert (
            await ac.post(
                "/api/v1/auth/login",
                json={"username_or_email": "nope", "password": "wrongpassword"},
                headers={"X-Forwarded-For": "203.0.113.31"},
            )
        ).status_code == 401
        assert (
            await ac.post(
                "/api/v1/auth/login",
                json={"username_or_email": "nope", "password": "wrongpassword"},
                headers={"X-Forwarded-For": "203.0.113.32"},
            )
        ).status_code == 401
        # Repeating same forwarded client IP trips limit
        assert (
            await ac.post(
                "/api/v1/auth/login",
                json={"username_or_email": "nope", "password": "wrongpassword"},
                headers={"X-Forwarded-For": "203.0.113.32"},
            )
        ).status_code == 429


def test_alembic_upgrade_downgrade_roundtrip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "alembic_roundtrip.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)

    repo_root = Path(__file__).resolve().parents[2]
    alembic_cfg = Config(str(repo_root / "alembic.ini"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(alembic_cfg, "head")
    engine = create_db_engine(db_url)
    try:
        cols_head = {c["name"] for c in inspect(engine).get_columns("activation_licenses")}
        assert "notes" in cols_head
        assert "last_validated_at" in cols_head
    finally:
        engine.dispose()

    command.downgrade(alembic_cfg, "0002_activation_licensing")
    engine_down = create_db_engine(db_url)
    try:
        cols_down = {c["name"] for c in inspect(engine_down).get_columns("activation_licenses")}
        assert "notes" not in cols_down
        assert "last_validated_at" not in cols_down
    finally:
        engine_down.dispose()

    command.upgrade(alembic_cfg, "head")
    engine_reup = create_db_engine(db_url)
    try:
        cols_reup = {c["name"] for c in inspect(engine_reup).get_columns("activation_licenses")}
        assert "notes" in cols_reup
        assert "last_validated_at" in cols_reup
    finally:
        engine_reup.dispose()
