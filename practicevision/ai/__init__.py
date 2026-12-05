"""Provider-independent AI abstraction, explanation, verification, and benchmarking."""

from practicevision.ai.explanation import ExplanationService, PracticeExplanation
from practicevision.ai.factory import (
    ProviderBenchmarkEntry,
    benchmark_providers,
    build_provider_registry,
)
from practicevision.ai.gemini_provider import GeminiProvider
from practicevision.ai.huggingface_provider import HuggingFaceProvider
from practicevision.ai.openai_provider import OpenAIProvider
from practicevision.ai.pricing import estimate_cost_usd
from practicevision.ai.provider import AIProvider, ProviderRegistry, ProviderResponse, ProviderUsage
from practicevision.ai.verification import VerificationResult, VerificationService

__all__ = [
    "AIProvider",
    "ExplanationService",
    "GeminiProvider",
    "HuggingFaceProvider",
    "OpenAIProvider",
    "PracticeExplanation",
    "ProviderBenchmarkEntry",
    "ProviderRegistry",
    "ProviderResponse",
    "ProviderUsage",
    "VerificationResult",
    "VerificationService",
    "benchmark_providers",
    "build_provider_registry",
    "estimate_cost_usd",
]
