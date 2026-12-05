"""Application settings loaded from environment variables and .env files."""

import ipaddress
import os
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_MODEL_PRICING_USD_PER_1M: dict[str, dict[str, float]] = {
    "gpt-4o-mini": {"input": 0.15, "output": 0.60},
    "gpt-4o": {"input": 2.50, "output": 10.00},
    "gemini-3-flash-preview": {"input": 0.15, "output": 0.60},
    "gemini-2.5-flash-lite": {"input": 0.10, "output": 0.40},
    "gemini-2.5-flash": {"input": 0.15, "output": 0.60},
    "gemini-flash-latest": {"input": 0.15, "output": 0.60},
    "gemini-2.5-pro": {"input": 1.25, "output": 10.00},
    "nvidia/nemotron-3.5-bolt-e4b": {"input": 0.0, "output": 0.0},
    "nvidia/nemotron-3.5-lightning-30b-a3b": {"input": 0.0, "output": 0.0},
    "huggingface-hosted": {"input": 0.0, "output": 0.0},
    "huggingface-local": {"input": 0.0, "output": 0.0},
}


class AppSettings(BaseSettings):
    """Typed application settings with safe privacy-first defaults."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_env: Literal["development", "staging", "production", "test"] = "development"
    app_name: str = "PracticeVision AI"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_json: bool = False
    redact_logs: bool = True

    # Privacy & Retention
    store_screenshots_by_default: bool = False
    screenshot_retention_hours: int = Field(default=24, ge=0, le=720)
    record_retention_days: int = Field(default=30, ge=1, le=3650)
    max_upload_size_mb: int = Field(default=10, ge=1, le=50)
    max_json_payload_bytes: int = Field(default=1_048_576, ge=1024, le=20_971_520)

    # OCR Settings
    ocr_primary_engine: Literal["paddleocr", "tesseract", "auto"] = "auto"
    ocr_enable_tesseract_fallback: bool = True
    ocr_enable_backend_fallback: bool = True
    ocr_confidence_threshold: float = Field(default=0.75, ge=0.0, le=1.0)
    tesseract_cmd: str = ""

    # Desktop Client
    desktop_theme: Literal["dark", "light"] = "dark"
    backend_api_url: str = "http://127.0.0.1:8000/api/v1"
    local_sessions_path: Path = Path("data/local_sessions.json")
    desktop_remember_session: bool = False
    desktop_session_path: Path = Path("data/auth_session.dpapi")
    desktop_activation_session_path: Path = Path("data/activation_session.dpapi")
    desktop_access_key_path: Path = Path("data/access_key.json")

    # Backend Security & Auth
    jwt_secret_key: str = ""
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = Field(default=30, ge=5, le=1440)
    rate_limit_requests_per_minute: int = Field(default=60, ge=1, le=10000)
    cors_origins: str = "http://127.0.0.1:8000,https://localhost:8443"
    trusted_proxy_headers: bool = False
    trusted_proxy_cidrs: str = "127.0.0.1/32,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"

    # Database & Cache
    database_url: str = "sqlite:///./practicevision.db"
    db_pool_size: int = Field(default=10, ge=1, le=100)
    db_max_overflow: int = Field(default=20, ge=0, le=200)
    db_pool_timeout_seconds: int = Field(default=30, ge=1, le=300)
    db_pool_recycle_seconds: int = Field(default=1800, ge=60, le=86400)
    redis_url: str = "redis://localhost:6379/0"
    rate_limit_backend: Literal["auto", "redis", "memory"] = "auto"
    redis_fail_closed_replay: bool = True
    celery_broker_url: str = "redis://localhost:6379/1"
    celery_result_backend: str = "redis://localhost:6379/2"

    # AI Providers (server-side only) & Quotas
    ai_default_provider: str = "nvidia"
    ai_allowed_models: str = ""
    ai_disabled_providers: str = ""
    user_daily_ai_request_limit: int = Field(default=0, ge=0, le=100_000)
    user_monthly_budget_usd: float = Field(default=0.0, ge=0.0, le=10_000.0)
    daily_cost_alert_usd: float = Field(default=0.0, ge=0.0, le=100_000.0)
    ai_request_timeout_seconds: int = Field(default=30, ge=1, le=180)
    ai_max_retries: int = Field(default=2, ge=0, le=5)
    ai_confidence_abstention_threshold: float = Field(default=0.45, ge=0.0, le=1.0)
    ai_pricing_per_1m_tokens: dict[str, dict[str, float]] = Field(
        default_factory=lambda: {k: dict(v) for k, v in DEFAULT_MODEL_PRICING_USD_PER_1M.items()}
    )

    # NVIDIA NIM
    nvidia_api_key: str = ""
    nvidia_model: str = "nvidia/nemotron-3.5-bolt-e4b"
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"

    # OpenAI
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str = "https://api.openai.com/v1"

    # Gemini
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3-flash-preview"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"

    # Hugging Face
    huggingface_api_key: str = ""
    huggingface_model: str = "Qwen/Qwen2.5-7B-Instruct"
    huggingface_model_revision: str | None = None
    huggingface_mode: Literal["hosted", "local", "auto"] = "hosted"
    huggingface_device: Literal["auto", "cpu", "cuda"] = "auto"
    huggingface_base_url: str = "https://router.huggingface.co/v1"
    huggingface_max_new_tokens: int = Field(default=1024, ge=64, le=4096)

    @property
    def max_upload_bytes(self) -> int:
        """Maximum allowed image upload size in bytes."""
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def cors_origin_list(self) -> list[str]:
        """Return explicit trusted CORS origins (never wildcard)."""
        return [
            origin.strip()
            for origin in self.cors_origins.split(",")
            if origin.strip() and origin.strip() != "*"
        ]

    @property
    def allowed_ai_model_set(self) -> set[str]:
        """Return explicit AI model allowlist when configured (empty means provider defaults)."""
        return {m.strip() for m in self.ai_allowed_models.split(",") if m.strip()}

    @property
    def disabled_provider_set(self) -> set[str]:
        """Return lowercase provider names disabled by operator configuration."""
        return {p.strip().lower() for p in self.ai_disabled_providers.split(",") if p.strip()}

    @property
    def trusted_proxy_networks(
        self,
    ) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
        """Parse trusted reverse-proxy CIDR blocks for X-Forwarded-For validation."""
        networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        for raw in self.trusted_proxy_cidrs.split(","):
            item = raw.strip()
            if not item:
                continue
            try:
                networks.append(ipaddress.ip_network(item, strict=False))
            except ValueError:
                continue
        return networks


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    """Return cached application settings instance."""
    return AppSettings()


def resolve_user_data_dir(app_name: str = "PracticeVisionAI") -> Path:
    """Return a writable user data directory, falling back to temp on restricted profiles."""
    primary = Path(os.environ.get("LOCALAPPDATA", Path.home())) / app_name
    for candidate in (primary, Path(tempfile.gettempdir()) / app_name):
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            (candidate / ".env").exists()
            return candidate
        except OSError:
            continue
    return Path.cwd()
