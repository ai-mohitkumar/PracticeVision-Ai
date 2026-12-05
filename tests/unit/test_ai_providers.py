"""Unit tests for AI providers, Hugging Face integration, timeouts, retries, and abstention."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from practicevision.ai.explanation import ExplanationService
from practicevision.ai.factory import benchmark_providers, build_provider_registry
from practicevision.ai.gemini_provider import GeminiProvider
from practicevision.ai.huggingface_provider import HuggingFaceProvider
from practicevision.ai.nvidia_provider import NvidiaProvider
from practicevision.ai.openai_provider import OpenAIProvider
from practicevision.ai.pricing import estimate_cost_usd
from practicevision.ai.provider import AIProvider, ProviderRegistry, ProviderResponse, ProviderUsage
from practicevision.ai.verification import VerificationService
from practicevision.core.config import DEFAULT_MODEL_PRICING_USD_PER_1M, AppSettings
from practicevision.core.exceptions import ProviderError
from practicevision.question_engine.schemas import ParsedQuestion, QuestionOption, QuestionType


class _MockSlowProvider(AIProvider):
    name = "slow_mock"

    def __init__(self, *, sleep_s: float, timeout_seconds: float, max_retries: int = 1) -> None:
        super().__init__(
            default_model="slow-1",
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
        )
        self._sleep_s = sleep_s
        self.calls = 0

    def is_configured(self) -> bool:
        return True

    async def _invoke(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        model: str,
        timeout_seconds: float,
    ) -> ProviderResponse:
        self.calls += 1
        await asyncio.sleep(self._sleep_s)
        return ProviderResponse(
            raw_text="{}",
            parsed_json={},
            usage=ProviderUsage(provider_name=self.name, model_name=model),
        )


def _sample_question(*, ocr_confidence: float = 0.95, needs_review: bool = False) -> ParsedQuestion:
    return ParsedQuestion(
        question_type=QuestionType.NUMERICAL_APTITUDE,
        question_number="1",
        stem="A train travels 120 km in 2 hours. Find its speed.",
        options=[
            QuestionOption(label="A", text="40 km/h"),
            QuestionOption(label="B", text="60 km/h"),
        ],
        raw_ocr_text="Q1...",
        corrected_text="Q1...",
        ocr_confidence=ocr_confidence,
        needs_human_review=needs_review,
        warnings=["Low OCR confidence"] if needs_review else [],
    )


@pytest.mark.asyncio
async def test_openai_gemini_and_huggingface_providers_with_mock_transports() -> None:
    pricing = {
        "gpt-4o-mini": {"input": 0.15, "output": 0.60},
        "gemini-3-flash-preview": {"input": 0.15, "output": 0.60},
        "gemini-2.5-flash-lite": {"input": 0.10, "output": 0.40},
        "gemini-2.5-flash": {"input": 0.15, "output": 0.60},
        "huggingface-hosted": {"input": 0.0, "output": 0.0},
    }
    valid_json_payload = json.dumps(
        {
            "relevant_concepts": ["Speed = Distance / Time"],
            "explanation": "Divide 120 km by 2 hours to obtain 60 km/h.",
            "solution_steps": ["Speed = 120 / 2", "Speed = 60 km/h"],
            "final_answer": "B",
            "confidence": 0.95,
            "uncertainty_notes": [],
            "abstained": False,
            "abstention_reason": None,
        }
    )

    openai_transport = httpx.MockTransport(
        lambda req: httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": valid_json_payload}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            },
        )
    )
    gemini_transport = httpx.MockTransport(
        lambda req: httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": [{"text": valid_json_payload}]}, "finishReason": "STOP"}
                ],
                "usageMetadata": {
                    "promptTokenCount": 90,
                    "candidatesTokenCount": 40,
                    "totalTokenCount": 130,
                },
            },
        )
    )
    hf_transport = httpx.MockTransport(
        lambda req: httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": valid_json_payload}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 45, "total_tokens": 125},
            },
        )
    )

    openai_p = OpenAIProvider(
        api_key="sk-test",
        pricing_table=pricing,
        transport=openai_transport,
    )
    gemini_p = GeminiProvider(
        api_key="gm-test",
        pricing_table=pricing,
        transport=gemini_transport,
    )
    hf_p = HuggingFaceProvider(
        api_key="hf-test",
        default_model="Qwen/Qwen2.5-7B-Instruct",
        model_revision="rev123",
        mode="hosted",
        pricing_table=pricing,
        transport=hf_transport,
    )

    registry = ProviderRegistry([openai_p, gemini_p, hf_p], default_provider="openai")
    svc = ExplanationService(registry)

    exp_openai = await svc.explain(_sample_question(), provider_name="openai")
    assert exp_openai.final_answer == "B"
    assert exp_openai.usage is not None
    assert exp_openai.usage.total_tokens == 150
    assert exp_openai.usage.estimated_cost_usd == pytest.approx(
        estimate_cost_usd(
            model_name="gpt-4o-mini",
            input_tokens=100,
            output_tokens=50,
            pricing_table=pricing,
        )
    )

    exp_gemini = await svc.explain(_sample_question(), provider_name="gemini")
    assert exp_gemini.provider_name == "gemini"
    assert exp_gemini.final_answer == "B"

    exp_hf = await svc.explain(_sample_question(), provider_name="huggingface")
    assert exp_hf.provider_name == "huggingface"
    assert exp_hf.model_name == "Qwen/Qwen2.5-7B-Instruct@rev123"

    bench = await benchmark_providers([openai_p, gemini_p, hf_p], _sample_question())
    assert len(bench) == 3
    assert all(entry.succeeded for entry in bench)


@pytest.mark.asyncio
async def test_provider_selection_fallback_and_unconfigured_error() -> None:
    unconfigured = OpenAIProvider(api_key="")
    configured = GeminiProvider(
        api_key="gm-test",
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={})),
    )
    reg = ProviderRegistry([unconfigured, configured], default_provider="openai")
    assert reg.select(None).name == "gemini"

    with pytest.raises(ProviderError):
        reg.select("openai")


@pytest.mark.asyncio
async def test_provider_timeout_and_retry_behavior() -> None:
    slow = _MockSlowProvider(sleep_s=0.15, timeout_seconds=0.03, max_retries=1)
    with pytest.raises(ProviderError, match="timed out"):
        await slow.generate_structured(system_prompt="s", user_prompt="u")
    assert slow.calls == 2

    # Transient 503 retries once then succeeds
    attempts = {"n": 0}

    def _flaky_handler(req: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(503, json={"error": "busy"})
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "relevant_concepts": ["Arithmetic"],
                                    "explanation": "60 km/h",
                                    "solution_steps": ["120/2 = 60"],
                                    "final_answer": "B",
                                    "confidence": 0.9,
                                }
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
            },
        )

    flaky = OpenAIProvider(
        api_key="sk-test",
        max_retries=1,
        transport=httpx.MockTransport(_flaky_handler),
    )
    resp = await flaky.generate_structured(system_prompt="s", user_prompt="u")
    assert resp.parsed_json["final_answer"] == "B"
    assert attempts["n"] == 2


@pytest.mark.asyncio
async def test_invalid_ai_output_and_abstention_on_ambiguous_question() -> None:
    bad_json_provider = OpenAIProvider(
        api_key="sk-test",
        max_retries=0,
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={"choices": [{"message": {"content": "not valid json"}}]},
            )
        ),
    )
    reg = ProviderRegistry([bad_json_provider], default_provider="openai")
    svc = ExplanationService(reg)

    # Low OCR confidence abstains BEFORE calling provider
    abstained = await svc.explain(_sample_question(ocr_confidence=0.40, needs_review=True))
    assert abstained.abstained is True
    assert abstained.final_answer is None

    # Malformed JSON from provider raises explicit ProviderError
    with pytest.raises(ProviderError, match="malformed JSON"):
        await svc.explain(_sample_question())


@pytest.mark.asyncio
async def test_huggingface_local_mode_never_loads_on_init_and_fails_gracefully(monkeypatch) -> None:
    # Ensure local mode reports unavailable cleanly if transformers/torch are absent
    monkeypatch.setattr(
        HuggingFaceProvider, "is_local_runtime_available", staticmethod(lambda: False)
    )
    hf_local = HuggingFaceProvider(
        default_model="Qwen/Qwen2.5-0.5B-Instruct",
        mode="local",
        device="cpu",
    )
    assert hf_local.is_configured() is False
    assert hf_local._local_cache == {}

    # Hosted fails and local runtime absent -> raises clear ProviderError
    hf_auto = HuggingFaceProvider(
        api_key="hf-test",
        mode="auto",
        max_retries=0,
        transport=httpx.MockTransport(lambda req: httpx.Response(401, json={"error": "bad key"})),
    )
    with pytest.raises(ProviderError):
        await hf_auto.generate_structured(system_prompt="s", user_prompt="u")


@pytest.mark.asyncio
async def test_verification_catches_invalid_mcq_option_deterministically() -> None:
    reg = ProviderRegistry([], default_provider="openai")
    verifier = VerificationService(reg)
    result = await verifier.verify(
        question=_sample_question(),
        proposed_answer="D",
        explanation_text="Chose D",
        solution_steps=["Step 1"],
    )
    assert result.is_verified is False
    assert any("not among recognized options" in err for err in result.detected_errors)


@pytest.mark.asyncio
async def test_gemini_valid_structured_response_and_cost_tracking() -> None:
    payload = {
        "relevant_concepts": ["Kinematics"],
        "explanation": "Speed is 120 / 2 = 60 km/h.",
        "solution_steps": ["120 / 2 = 60"],
        "final_answer": "C",
        "confidence": 0.96,
        "uncertainty_notes": [],
        "abstained": False,
        "abstention_reason": None,
    }

    def _handler(req: httpx.Request) -> httpx.Response:
        assert req.headers["x-goog-api-key"] == "gem-test-key"
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {"parts": [{"text": json.dumps(payload)}]},
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 1000,
                    "candidatesTokenCount": 500,
                    "totalTokenCount": 1500,
                },
            },
        )

    provider = GeminiProvider(
        api_key="gem-test-key",
        default_model="gemini-3-flash-preview",
        pricing_table=DEFAULT_MODEL_PRICING_USD_PER_1M,
        transport=httpx.MockTransport(_handler),
    )
    resp = await provider.generate_structured(system_prompt="sys", user_prompt="user")
    assert resp.parsed_json["final_answer"] == "C"
    assert resp.usage.input_tokens == 1000
    assert resp.usage.output_tokens == 500
    assert resp.usage.total_tokens == 1500
    assert resp.usage.estimated_cost_usd == pytest.approx(0.00045)


@pytest.mark.asyncio
async def test_gemini_empty_candidates_and_malformed_json_raise_explicit_errors() -> None:
    empty_provider = GeminiProvider(
        api_key="gem-test-key",
        max_retries=0,
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"candidates": []})),
    )
    with pytest.raises(ProviderError, match="no candidates"):
        await empty_provider.generate_structured(system_prompt="s", user_prompt="u")

    blank_text_provider = GeminiProvider(
        api_key="gem-test-key",
        max_retries=0,
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={"candidates": [{"content": {"parts": [{"text": "   "}]}}]},
            )
        ),
    )
    with pytest.raises(ProviderError):
        await blank_text_provider.generate_structured(system_prompt="s", user_prompt="u")

    bad_json_provider = GeminiProvider(
        api_key="gem-test-key",
        max_retries=0,
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={"candidates": [{"content": {"parts": [{"text": "not valid json"}]}}]},
            )
        ),
    )
    with pytest.raises(ProviderError, match="malformed JSON"):
        await bad_json_provider.generate_structured(system_prompt="s", user_prompt="u")


@pytest.mark.asyncio
async def test_gemini_retries_429_5xx_and_timeout_then_succeeds_or_fails(monkeypatch) -> None:
    async def _fast_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)

    attempts = 0

    def _transient_then_ok(req: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, json={"error": {"message": "Rate limit"}})
        if attempts == 2:
            return httpx.Response(503, json={"error": {"message": "Overloaded"}})
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": '{"answer": "ok"}'}]}}]},
        )

    recovering = GeminiProvider(
        api_key="gem-test-key",
        max_retries=2,
        transport=httpx.MockTransport(_transient_then_ok),
    )
    ok_resp = await recovering.generate_structured(system_prompt="s", user_prompt="u")
    assert ok_resp.parsed_json == {"answer": "ok"}
    assert attempts == 3

    always_503 = GeminiProvider(
        api_key="gem-test-key",
        max_retries=1,
        transport=httpx.MockTransport(lambda req: httpx.Response(503, json={"error": "down"})),
    )
    with pytest.raises(ProviderError, match="HTTP 503") as exc_503:
        await always_503.generate_structured(system_prompt="s", user_prompt="u")
    assert exc_503.value.retryable is True

    def _timeout_handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("simulated read timeout", request=req)

    timed_out = GeminiProvider(
        api_key="gem-test-key",
        max_retries=1,
        timeout_seconds=1.0,
        transport=httpx.MockTransport(_timeout_handler),
    )
    with pytest.raises(ProviderError, match="timed out"):
        await timed_out.generate_structured(system_prompt="s", user_prompt="u")


@pytest.mark.asyncio
async def test_explanation_low_confidence_abstention_and_verification_disagreement() -> None:
    low_conf_json = json.dumps(
        {
            "relevant_concepts": ["Arithmetic"],
            "explanation": "Unclear due to missing operator.",
            "solution_steps": ["Cannot be sure"],
            "final_answer": "B",
            "confidence": 0.30,
            "uncertainty_notes": ["Ambiguous digit"],
            "abstained": False,
            "abstention_reason": None,
        }
    )
    low_conf_gemini = GeminiProvider(
        api_key="gem-test-key",
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={"candidates": [{"content": {"parts": [{"text": low_conf_json}]}}]},
            )
        ),
    )
    explainer = ExplanationService(
        ProviderRegistry([low_conf_gemini], default_provider="gemini"),
        ai_abstention_threshold=0.45,
    )
    explained = await explainer.explain(_sample_question())
    assert explained.abstained is True
    assert explained.final_answer is None
    assert explained.abstention_reason is not None

    disagree_json = json.dumps(
        {
            "is_verified": False,
            "confidence": 0.88,
            "detected_errors": ["Arithmetic sign error in step 2"],
            "verification_notes": ["Recomputed answer differs."],
            "suggested_correction": "Use Option A instead.",
        }
    )
    disagree_gemini = GeminiProvider(
        api_key="gem-test-key",
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={"candidates": [{"content": {"parts": [{"text": disagree_json}]}}]},
            )
        ),
    )
    verifier = VerificationService(ProviderRegistry([disagree_gemini], default_provider="gemini"))
    verified = await verifier.verify(
        question=_sample_question(),
        proposed_answer="B",
        explanation_text="Chose B",
        solution_steps=["Step 1"],
    )
    assert verified.is_verified is False
    assert verified.detected_errors == ["Arithmetic sign error in step 2"]
    assert verified.suggested_correction == "Use Option A instead."


@pytest.mark.asyncio
async def test_nvidia_provider_structured_output_registry_and_retries(monkeypatch) -> None:
    async def _fast_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)

    attempts = 0
    captured_urls: list[str] = []
    captured_auth: list[str] = []

    def _nvidia_handler(req: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        captured_urls.append(str(req.url))
        captured_auth.append(req.headers.get("authorization", ""))
        if attempts == 1:
            return httpx.Response(429, json={"error": "rate limit"})
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "relevant_concepts": ["Percentages"],
                                    "explanation": "20% of 150 is 30.",
                                    "solution_steps": ["0.20 * 150 = 30"],
                                    "final_answer": "A",
                                    "confidence": 0.94,
                                    "uncertainty_notes": [],
                                    "abstained": False,
                                    "abstention_reason": None,
                                }
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 90, "completion_tokens": 35, "total_tokens": 125},
            },
        )

    nvidia_p = NvidiaProvider(
        api_key="nvapi-test-key-value-1234567890",
        max_retries=1,
        transport=httpx.MockTransport(_nvidia_handler),
    )
    resp = await nvidia_p.generate_structured(system_prompt="sys", user_prompt="user")
    assert attempts == 2
    assert captured_urls[-1] == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert captured_auth[-1] == "Bearer nvapi-test-key-value-1234567890"
    assert resp.parsed_json["final_answer"] == "A"
    assert resp.usage.provider_name == "nvidia"
    assert resp.usage.total_tokens == 125

    settings = AppSettings(
        app_env="test",
        nvidia_api_key="nvapi-configured-key-1234567890",
    )
    registry = build_provider_registry(settings)
    assert registry.select(None).name == "nvidia"
    assert "nvidia" in registry.configured_providers()
