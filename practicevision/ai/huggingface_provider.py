"""Modular Hugging Face provider supporting hosted Inference API and lazy local Transformers."""

from __future__ import annotations

import asyncio
import importlib.util
from collections.abc import Mapping
from typing import Any, Literal

import httpx

from practicevision.ai.pricing import estimate_cost_usd
from practicevision.ai.provider import (
    AIProvider,
    ProviderResponse,
    ProviderUsage,
    parse_json_object,
)
from practicevision.core.exceptions import ProviderError
from practicevision.core.logging import get_logger

logger = get_logger("ai.huggingface")


class HuggingFaceProvider(AIProvider):
    """Hugging Face provider supporting hosted router API and lazy local Transformers execution.

    Models are NEVER downloaded or loaded at initialization/startup. Local model weights are
    only loaded lazily upon the first local inference request.
    """

    name = "huggingface"

    def __init__(
        self,
        *,
        api_key: str = "",
        default_model: str = "Qwen/Qwen2.5-7B-Instruct",
        model_revision: str | None = None,
        mode: Literal["hosted", "local", "auto"] = "hosted",
        device: Literal["auto", "cpu", "cuda"] = "auto",
        base_url: str = "https://router.huggingface.co/v1",
        max_new_tokens: int = 1024,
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
        self._revision = model_revision
        self._mode = mode
        self._device = device
        self._base_url = base_url.rstrip("/")
        self._max_new_tokens = max_new_tokens
        self._pricing_table = pricing_table or {}
        self._transport = transport

        # Lazy cache keyed by (model_id, revision, resolved_device)
        self._local_cache: dict[tuple[str, str | None, str], tuple[Any, Any]] = {}

    @staticmethod
    def is_local_runtime_available() -> bool:
        """Return True if transformers and torch are installed without loading any model."""
        return (
            importlib.util.find_spec("transformers") is not None
            and importlib.util.find_spec("torch") is not None
        )

    def is_configured(self) -> bool:
        if self._mode == "hosted":
            return bool(self._api_key)
        if self._mode == "local":
            return bool(self.default_model) and self.is_local_runtime_available()
        return bool(self._api_key) or (
            bool(self.default_model) and self.is_local_runtime_available()
        )

    async def _invoke(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        model: str,
        timeout_seconds: float,
    ) -> ProviderResponse:
        if self._mode == "hosted":
            return await self._invoke_hosted(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                model=model,
                timeout_seconds=timeout_seconds,
            )

        if self._mode == "local":
            return await self._invoke_local(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                model=model,
            )

        # mode == "auto": prefer hosted when API key is configured, gracefully fall back to local
        if self._api_key:
            try:
                return await self._invoke_hosted(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    model=model,
                    timeout_seconds=timeout_seconds,
                )
            except ProviderError as exc:
                if not self.is_local_runtime_available():
                    raise
                logger.warning(
                    "Hosted Hugging Face call failed (%s); falling back to local runtime.",
                    exc.message,
                )

        return await self._invoke_local(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            model=model,
        )

    async def _invoke_hosted(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        model: str,
        timeout_seconds: float,
    ) -> ProviderResponse:
        if not self._api_key:
            raise ProviderError(
                "Hugging Face API key is not configured for hosted inference.",
                retryable=False,
            )

        model_ref = f"{model}@{self._revision}" if self._revision else model
        url = f"{self._base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": model_ref,
            "temperature": 0.1,
            "max_tokens": self._max_new_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }

        try:
            async with httpx.AsyncClient(
                timeout=timeout_seconds,
                transport=self._transport,
            ) as client:
                resp = await client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise ProviderError(
                f"Hugging Face hosted request timed out: {exc}",
                retryable=True,
                details={"provider": self.name, "model": model_ref},
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"Hugging Face network error: {exc}",
                retryable=True,
                details={"provider": self.name, "model": model_ref},
            ) from exc

        if resp.status_code in (429, 500, 502, 503, 504):
            raise ProviderError(
                f"Hugging Face transient HTTP {resp.status_code}.",
                retryable=True,
                details={"status_code": resp.status_code},
            )
        if resp.status_code >= 400:
            raise ProviderError(
                f"Hugging Face returned HTTP {resp.status_code}.",
                retryable=False,
                details={"status_code": resp.status_code},
            )

        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            raise ProviderError("Hugging Face response contained no choices.", retryable=False)

        raw_text = str(choices[0].get("message", {}).get("content", ""))
        finish_reason = choices[0].get("finish_reason")
        parsed_json = parse_json_object(raw_text)

        usage_raw = data.get("usage") or {}
        in_tok = int(usage_raw.get("prompt_tokens", 0))
        out_tok = int(usage_raw.get("completion_tokens", 0))
        tot_tok = int(usage_raw.get("total_tokens", in_tok + out_tok))
        cost = estimate_cost_usd(
            model_name=model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            pricing_table=self._pricing_table,
            fallback_key="huggingface-hosted",
        )

        return ProviderResponse(
            raw_text=raw_text,
            parsed_json=parsed_json,
            finish_reason=finish_reason,
            usage=ProviderUsage(
                provider_name=self.name,
                model_name=model_ref,
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=tot_tok,
                estimated_cost_usd=cost,
            ),
        )

    def _resolve_device(self, torch_mod: Any) -> str:
        if self._device == "cuda":
            if not torch_mod.cuda.is_available():
                logger.warning("CUDA requested for Hugging Face local mode, falling back to CPU.")
                return "cpu"
            return "cuda"
        if self._device == "cpu":
            return "cpu"
        return "cuda" if torch_mod.cuda.is_available() else "cpu"

    def _load_local_model(self, model: str) -> tuple[Any, Any, Any, str]:
        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer
        except ImportError as exc:
            raise ProviderError(
                "Local Hugging Face inference requires `transformers` and `torch` installed.",
                retryable=False,
            ) from exc

        resolved_device = self._resolve_device(torch)
        cache_key = (model, self._revision, resolved_device)
        if cache_key not in self._local_cache:
            logger.info(
                "Lazy-loading local Hugging Face model=%s revision=%s device=%s",
                model,
                self._revision or "default",
                resolved_device,
            )
            dtype = torch.float16 if resolved_device == "cuda" else torch.float32
            tokenizer = AutoTokenizer.from_pretrained(model, revision=self._revision)
            hf_model = AutoModelForCausalLM.from_pretrained(
                model,
                revision=self._revision,
                torch_dtype=dtype,
                low_cpu_mem_usage=True,
            )
            hf_model.to(resolved_device)
            hf_model.eval()
            self._local_cache[cache_key] = (tokenizer, hf_model)

        tokenizer, hf_model = self._local_cache[cache_key]
        return tokenizer, hf_model, torch, resolved_device

    def _run_local_sync(
        self, *, system_prompt: str, user_prompt: str, model: str
    ) -> ProviderResponse:
        tokenizer, hf_model, torch, resolved_device = self._load_local_model(model)

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        if hasattr(tokenizer, "apply_chat_template"):
            prompt_text = tokenizer.apply_chat_template(
                messages,
                tokenize=False,
                add_generation_prompt=True,
            )
        else:
            prompt_text = f"{system_prompt}\n\n{user_prompt}\n"

        inputs = tokenizer(prompt_text, return_tensors="pt")
        inputs = {k: v.to(resolved_device) for k, v in inputs.items()}
        input_len = int(inputs["input_ids"].shape[1])

        with torch.no_grad():
            outputs = hf_model.generate(
                **inputs,
                max_new_tokens=self._max_new_tokens,
                do_sample=False,
            )

        generated_ids = outputs[0][input_len:]
        raw_text = str(tokenizer.decode(generated_ids, skip_special_tokens=True))
        parsed_json = parse_json_object(raw_text)
        out_len = int(len(generated_ids))

        return ProviderResponse(
            raw_text=raw_text,
            parsed_json=parsed_json,
            finish_reason="stop",
            usage=ProviderUsage(
                provider_name=self.name,
                model_name=f"{model}@local-{resolved_device}",
                input_tokens=input_len,
                output_tokens=out_len,
                total_tokens=input_len + out_len,
                estimated_cost_usd=0.0,
            ),
        )

    async def _invoke_local(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        model: str,
    ) -> ProviderResponse:
        return await asyncio.to_thread(
            self._run_local_sync,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            model=model,
        )
