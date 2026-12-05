"""Provider-independent async AI abstraction, retry/timeout policy, and registry."""

from __future__ import annotations

import asyncio
import json
import re
import time
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import BaseModel, Field

from practicevision.core.exceptions import ProviderError
from practicevision.core.logging import get_logger

logger = get_logger("ai.provider")

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.DOTALL)


class ProviderUsage(BaseModel):
    """Token, latency, and cost metrics returned by an AI provider invocation."""

    provider_name: str
    model_name: str
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    latency_ms: float = Field(default=0.0, ge=0.0)


class ProviderResponse(BaseModel):
    """Typed structured output response from an AI provider."""

    raw_text: str
    parsed_json: dict[str, Any]
    usage: ProviderUsage
    finish_reason: str | None = None


def parse_json_object(raw_text: str) -> dict[str, Any]:
    """Parse a JSON object from raw provider output, stripping markdown code fences if present."""
    stripped = raw_text.strip()
    if not stripped:
        raise ProviderError("AI provider returned an empty response.", retryable=False)

    candidate = stripped
    fence_match = _JSON_FENCE_RE.search(stripped)
    if fence_match:
        candidate = fence_match.group(1).strip()
    elif not candidate.startswith("{"):
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start != -1 and end > start:
            candidate = candidate[start : end + 1]

    try:
        loaded = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise ProviderError(
            f"AI provider returned malformed JSON: {exc}",
            retryable=False,
            details={"raw_preview": stripped[:200]},
        ) from exc

    if not isinstance(loaded, dict):
        raise ProviderError(
            "AI provider JSON response must be an object.",
            retryable=False,
            details={"received_type": type(loaded).__name__},
        )
    return loaded


class AIProvider(ABC):
    """Abstract async interface for AI explanation and verification providers."""

    name: str

    def __init__(
        self,
        *,
        default_model: str,
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
    ) -> None:
        self.default_model = default_model
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries

    @abstractmethod
    def is_configured(self) -> bool:
        """Return True when required credentials or local runtime settings are present."""

    @abstractmethod
    async def _invoke(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        model: str,
        timeout_seconds: float,
    ) -> ProviderResponse:
        """Execute a single provider call and return a ProviderResponse."""

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        model: str | None = None,
        timeout_seconds: float | None = None,
    ) -> ProviderResponse:
        """Execute structured JSON inference with timeout and retry policies."""
        if not self.is_configured():
            raise ProviderError(
                f"AI provider '{self.name}' is not configured.",
                retryable=False,
                details={"provider": self.name},
            )

        selected_model = model or self.default_model
        effective_timeout = timeout_seconds or self.timeout_seconds
        return await self._execute_with_retries(
            lambda: self._invoke(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                model=selected_model,
                timeout_seconds=effective_timeout,
            ),
            timeout_seconds=effective_timeout,
            model=selected_model,
        )

    async def _execute_with_retries(
        self,
        fn: Callable[[], Awaitable[ProviderResponse]],
        *,
        timeout_seconds: float,
        model: str,
    ) -> ProviderResponse:
        last_error: ProviderError | None = None
        for attempt in range(self.max_retries + 1):
            started = time.perf_counter()
            try:
                response = await asyncio.wait_for(fn(), timeout=timeout_seconds)
                elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
                if response.usage.latency_ms == 0.0:
                    response = response.model_copy(
                        update={
                            "usage": response.usage.model_copy(update={"latency_ms": elapsed_ms})
                        }
                    )
                return response
            except TimeoutError as exc:
                last_error = ProviderError(
                    f"Provider '{self.name}' timed out after {timeout_seconds:.1f}s.",
                    retryable=True,
                    details={"provider": self.name, "model": model, "attempt": attempt + 1},
                )
                logger.warning(
                    "Timeout calling provider=%s model=%s attempt=%d/%d",
                    self.name,
                    model,
                    attempt + 1,
                    self.max_retries + 1,
                )
                if attempt >= self.max_retries:
                    raise last_error from exc
            except ProviderError as exc:
                last_error = exc
                if not exc.retryable or attempt >= self.max_retries:
                    raise
                logger.warning(
                    "Retryable error from provider=%s attempt=%d/%d: %s",
                    self.name,
                    attempt + 1,
                    self.max_retries + 1,
                    exc.message,
                )

            backoff = min(2.0**attempt * 0.25, 4.0)
            await asyncio.sleep(backoff)

        assert last_error is not None
        raise last_error


class ProviderRegistry:
    """Registry managing configured AI providers, allowlists, and selection."""

    def __init__(
        self,
        providers: list[AIProvider] | None = None,
        *,
        default_provider: str = "openai",
        allowed_models: set[str] | None = None,
        disabled_providers: set[str] | None = None,
    ) -> None:
        self._providers: dict[str, AIProvider] = {p.name: p for p in (providers or [])}
        self._default_provider = default_provider
        self._allowed_models: set[str] | None = set(allowed_models) if allowed_models else None
        self._disabled_providers: set[str] = {
            p.strip().lower() for p in (disabled_providers or set()) if p.strip()
        }

    def register(self, provider: AIProvider) -> None:
        """Register or replace an AI provider implementation."""
        self._providers[provider.name] = provider

    def list_providers(self) -> list[str]:
        """Return all registered provider names."""
        return list(self._providers.keys())

    def configured_providers(self) -> list[str]:
        """Return names of enabled providers currently configured for inference."""
        return [
            name
            for name, p in self._providers.items()
            if name.lower() not in self._disabled_providers and p.is_configured()
        ]

    def get(self, name: str) -> AIProvider:
        """Retrieve a provider by name or raise ProviderError."""
        if name not in self._providers:
            raise ProviderError(
                f"Unknown AI provider '{name}'.",
                retryable=False,
                details={"available": list(self._providers.keys())},
            )
        return self._providers[name]

    def validate_model(self, provider: AIProvider, model: str | None = None) -> str:
        """Resolve and validate the target model against the administrator allowlist."""
        selected = (model or provider.default_model).strip()
        if self._allowed_models is not None and selected not in self._allowed_models:
            raise ProviderError(
                f"Model '{selected}' is not permitted by administrator configuration.",
                retryable=False,
                details={"provider": provider.name, "model": selected},
            )
        return selected

    def select(self, preferred: str | None = None) -> AIProvider:
        """Select a requested provider or fall back to the configured default."""
        target = preferred or self._default_provider
        provider = self.get(target)
        if target.lower() in self._disabled_providers:
            if preferred is not None:
                raise ProviderError(
                    f"AI provider '{target}' is disabled by administrator policy.",
                    retryable=False,
                    details={"provider": target, "disabled": True},
                )
        elif provider.is_configured():
            return provider

        # Only auto-fallback when caller didn't explicitly demand a specific unconfigured provider
        if preferred is None:
            for candidate in self._providers.values():
                if (
                    candidate.name.lower() not in self._disabled_providers
                    and candidate.is_configured()
                ):
                    logger.info(
                        "Default provider '%s' unavailable; falling back to '%s'.",
                        target,
                        candidate.name,
                    )
                    return candidate

        raise ProviderError(
            f"AI provider '{target}' is not configured or is disabled. "
            "Provide its API key or select another provider.",
            retryable=False,
            details={"provider": target, "configured": self.configured_providers()},
        )
