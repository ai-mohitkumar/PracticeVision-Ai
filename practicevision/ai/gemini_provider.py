"""Google Gemini async provider implementation using structured JSON outputs."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import httpx

from practicevision.ai.pricing import estimate_cost_usd
from practicevision.ai.provider import (
    AIProvider,
    ProviderResponse,
    ProviderUsage,
    parse_json_object,
)
from practicevision.core.exceptions import ProviderError


class GeminiProvider(AIProvider):
    """Async Google Gemini REST provider with header-based API key authentication."""

    name = "gemini"

    def __init__(
        self,
        *,
        api_key: str,
        default_model: str = "gemini-3-flash-preview",
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
        pricing_table: Mapping[str, Mapping[str, float]] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(
            default_model=default_model,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
        )
        self._api_key = api_key.strip()
        self._base_url = base_url.rstrip("/")
        self._pricing_table = pricing_table or {}
        self._transport = transport

    def is_configured(self) -> bool:
        return bool(self._api_key)

    async def _invoke(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        model: str,
        timeout_seconds: float,
    ) -> ProviderResponse:
        url = f"{self._base_url}/models/{model}:generateContent"
        headers = {
            "x-goog-api-key": self._api_key,
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
            },
        }

        try:
            async with httpx.AsyncClient(
                timeout=timeout_seconds,
                transport=self._transport,
            ) as client:
                resp = await client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise ProviderError(
                f"Gemini request timed out: {exc}",
                retryable=True,
                details={"provider": self.name, "model": model},
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"Gemini network error: {exc}",
                retryable=True,
                details={"provider": self.name, "model": model},
            ) from exc

        if resp.status_code in (429, 500, 502, 503, 504):
            raise ProviderError(
                f"Gemini transient HTTP {resp.status_code}.",
                retryable=True,
                details={"status_code": resp.status_code},
            )
        if resp.status_code >= 400:
            raise ProviderError(
                f"Gemini returned HTTP {resp.status_code}.",
                retryable=False,
                details={"status_code": resp.status_code},
            )

        data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            raise ProviderError("Gemini response contained no candidates.", retryable=False)

        parts = candidates[0].get("content", {}).get("parts") or []
        raw_text = "".join(str(part.get("text", "")) for part in parts)
        finish_reason = candidates[0].get("finishReason")
        parsed_json = parse_json_object(raw_text)

        usage_meta = data.get("usageMetadata") or {}
        in_tok = int(usage_meta.get("promptTokenCount", 0))
        out_tok = int(usage_meta.get("candidatesTokenCount", 0))
        tot_tok = int(usage_meta.get("totalTokenCount", in_tok + out_tok))
        cost = estimate_cost_usd(
            model_name=model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            pricing_table=self._pricing_table,
        )

        return ProviderResponse(
            raw_text=raw_text,
            parsed_json=parsed_json,
            finish_reason=finish_reason,
            usage=ProviderUsage(
                provider_name=self.name,
                model_name=model,
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=tot_tok,
                estimated_cost_usd=cost,
            ),
        )
