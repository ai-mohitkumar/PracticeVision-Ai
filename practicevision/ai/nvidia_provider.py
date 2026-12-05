"""NVIDIA NIM async provider implementation using OpenAI-compatible Chat Completions."""

from __future__ import annotations

from collections.abc import Mapping

import httpx

from practicevision.ai.openai_provider import OpenAIProvider


class NvidiaProvider(OpenAIProvider):
    """Async NVIDIA NIM provider using Bearer API key authentication."""

    name = "nvidia"
    _provider_label = "NVIDIA"

    def __init__(
        self,
        *,
        api_key: str,
        default_model: str = "nvidia/nemotron-3.5-bolt-e4b",
        base_url: str = "https://integrate.api.nvidia.com/v1",
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
        pricing_table: Mapping[str, Mapping[str, float]] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(
            api_key=api_key,
            default_model=default_model,
            base_url=base_url,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
            pricing_table=pricing_table,
            transport=transport,
        )
