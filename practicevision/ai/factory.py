"""Factory and benchmark utilities for configuring AI providers from AppSettings."""

from __future__ import annotations

import time
from typing import Any

from pydantic import BaseModel

from practicevision.ai.gemini_provider import GeminiProvider
from practicevision.ai.huggingface_provider import HuggingFaceProvider
from practicevision.ai.nvidia_provider import NvidiaProvider
from practicevision.ai.openai_provider import OpenAIProvider
from practicevision.ai.provider import AIProvider, ProviderRegistry
from practicevision.core.config import DEFAULT_MODEL_PRICING_USD_PER_1M, AppSettings
from practicevision.question_engine.schemas import ParsedQuestion


def build_provider_registry(settings: AppSettings) -> ProviderRegistry:
    """Create a ProviderRegistry wired from environment-backed AppSettings."""
    nvidia_provider = NvidiaProvider(
        api_key=settings.nvidia_api_key,
        default_model=settings.nvidia_model,
        base_url=settings.nvidia_base_url,
        timeout_seconds=float(settings.ai_request_timeout_seconds),
        max_retries=settings.ai_max_retries,
        pricing_table=settings.ai_pricing_per_1m_tokens,
    )
    openai_provider = OpenAIProvider(
        api_key=settings.openai_api_key,
        default_model=settings.openai_model,
        base_url=settings.openai_base_url,
        timeout_seconds=float(settings.ai_request_timeout_seconds),
        max_retries=settings.ai_max_retries,
        pricing_table=settings.ai_pricing_per_1m_tokens,
    )
    gemini_provider = GeminiProvider(
        api_key=settings.gemini_api_key,
        default_model=settings.gemini_model,
        base_url=settings.gemini_base_url,
        timeout_seconds=float(settings.ai_request_timeout_seconds),
        max_retries=settings.ai_max_retries,
        pricing_table=settings.ai_pricing_per_1m_tokens,
    )
    hf_provider = HuggingFaceProvider(
        api_key=settings.huggingface_api_key,
        default_model=settings.huggingface_model,
        model_revision=settings.huggingface_model_revision,
        mode=settings.huggingface_mode,
        device=settings.huggingface_device,
        base_url=settings.huggingface_base_url,
        max_new_tokens=settings.huggingface_max_new_tokens,
        timeout_seconds=float(settings.ai_request_timeout_seconds),
        max_retries=settings.ai_max_retries,
        pricing_table=settings.ai_pricing_per_1m_tokens,
    )
    providers: list[AIProvider] = [
        nvidia_provider,
        openai_provider,
        gemini_provider,
        hf_provider,
    ]
    configured_allowlist = settings.allowed_ai_model_set
    allowed_models = (
        configured_allowlist
        if configured_allowlist
        else ({p.default_model for p in providers} | set(DEFAULT_MODEL_PRICING_USD_PER_1M.keys()))
    )
    return ProviderRegistry(
        providers=providers,
        default_provider=settings.ai_default_provider,
        allowed_models=allowed_models,
        disabled_providers=settings.disabled_provider_set,
    )


class ProviderBenchmarkEntry(BaseModel):
    """Measured latency, token usage, and schema-validity result from benchmarking a provider."""

    provider_name: str
    model_name: str
    succeeded: bool
    latency_ms: float
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    error: str | None = None


async def benchmark_providers(
    providers: list[AIProvider],
    question: ParsedQuestion,
) -> list[ProviderBenchmarkEntry]:
    """Benchmark configured providers empirically rather than assuming accuracy."""
    from practicevision.ai.prompt_templates import build_explanation_prompts

    system_prompt, user_prompt = build_explanation_prompts(question)
    results: list[ProviderBenchmarkEntry] = []
    for provider in providers:
        started = time.perf_counter()
        try:
            resp = await provider.generate_structured(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
            )
            results.append(
                ProviderBenchmarkEntry(
                    provider_name=resp.usage.provider_name,
                    model_name=resp.usage.model_name,
                    succeeded=True,
                    latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
                    total_tokens=resp.usage.total_tokens,
                    estimated_cost_usd=resp.usage.estimated_cost_usd,
                )
            )
        except Exception as exc:
            results.append(
                ProviderBenchmarkEntry(
                    provider_name=provider.name,
                    model_name=provider.default_model,
                    succeeded=False,
                    latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
                    error=str(exc),
                )
            )
    return results


__all__: list[Any] = [
    "ProviderBenchmarkEntry",
    "benchmark_providers",
    "build_provider_registry",
]
