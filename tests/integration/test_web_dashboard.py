"""Integration and unit tests for the PracticeVision AI web dashboard and launcher."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from practicevision.backend.main import create_app
from practicevision.backend.routers.web import resolve_web_root
from practicevision.core.config import AppSettings
from practicevision.web_launcher import is_practicevision_running, resolve_web_launcher_settings


def test_web_dashboard_routes_and_security_headers(tmp_path: Path) -> None:
    settings = AppSettings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'web_ui.db').as_posix()}",
        jwt_secret_key="test-web-dashboard-secret-key-32-chars",
        rate_limit_backend="memory",
    )
    app = create_app(settings, init_schema=True)
    with TestClient(app) as client:
        root = client.get("/")
        assert root.status_code == 200
        assert "text/html" in root.headers["content-type"]
        assert "PracticeVision AI" in root.text
        assert "Usage Analytics" in root.text
        assert "User Access &amp; License Management" in root.text
        assert "Content-Security-Policy" in root.headers
        assert "script-src 'self'" in root.headers["Content-Security-Policy"]
        assert root.headers["X-Frame-Options"] == "DENY"
        assert root.headers["X-Content-Type-Options"] == "nosniff"

        redirect = client.get("/app", follow_redirects=False)
        assert redirect.status_code == 307
        assert redirect.headers["location"] == "/"

        css = client.get("/static/styles.css")
        assert css.status_code == 200
        assert "text/css" in css.headers["content-type"]
        assert ".kpi-row" in css.text

        js = client.get("/static/app.js")
        assert js.status_code == 200
        assert "javascript" in js.headers["content-type"]
        assert "/usage/analytics" in js.text
        assert "/admin/overview" in js.text

        missing = client.get("/static/nonexistent.js")
        assert missing.status_code == 404


def test_resolve_web_root_finds_assets() -> None:
    web_root = resolve_web_root()
    assert (web_root / "index.html").is_file()
    assert (web_root / "styles.css").is_file()
    assert (web_root / "app.js").is_file()


def test_web_launcher_health_probe_and_env_resolution(tmp_path: Path, monkeypatch) -> None:
    import os

    env_file = tmp_path / ".env"
    env_file.write_text("APP_NAME=PracticeVision Test Web\n", encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.delenv("APP_NAME", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    try:
        cfg = resolve_web_launcher_settings(env_file=env_file)
        assert cfg.app_name == "PracticeVision Test Web"
    finally:
        os.environ.pop("APP_NAME", None)

    with patch("practicevision.web_launcher.httpx.get") as mock_get:
        mock_get.return_value = httpx.Response(200, json={"status": "ok"})
        assert is_practicevision_running("http://127.0.0.1:8000") is True

        mock_get.side_effect = httpx.ConnectError("connection refused")
        assert is_practicevision_running("http://127.0.0.1:8000") is False
