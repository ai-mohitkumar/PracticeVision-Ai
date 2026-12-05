"""Independent verification service for practice explanations and answers."""

from __future__ import annotations

from pydantic import BaseModel, Field, ValidationError

from practicevision.ai.prompt_templates import build_verification_prompts
from practicevision.ai.provider import ProviderRegistry, ProviderUsage
from practicevision.core.exceptions import ProviderError
from practicevision.question_engine.schemas import ParsedQuestion


class _AIVerificationPayload(BaseModel):
    """Strict schema validated against verification AI JSON output."""

    is_verified: bool
    confidence: float = Field(ge=0.0, le=1.0)
    detected_errors: list[str] = Field(default_factory=list)
    verification_notes: list[str] = Field(default_factory=list)
    suggested_correction: str | None = None


class VerificationResult(BaseModel):
    """Outcome of independent verification on a proposed practice solution."""

    is_verified: bool
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    detected_errors: list[str] = Field(default_factory=list)
    verification_notes: list[str] = Field(default_factory=list)
    suggested_correction: str | None = None
    provider_name: str
    model_name: str
    usage: ProviderUsage | None = None


class VerificationService:
    """Checks proposed answers against parsed question structure and AI verification."""

    def __init__(self, registry: ProviderRegistry) -> None:
        self._registry = registry

    async def verify(
        self,
        *,
        question: ParsedQuestion,
        proposed_answer: str | None,
        explanation_text: str,
        solution_steps: list[str],
        provider_name: str | None = None,
        model: str | None = None,
    ) -> VerificationResult:
        """Independently verify a practice answer and detect inconsistencies."""
        deterministic_errors: list[str] = []
        if not question.stem.strip():
            deterministic_errors.append("Question stem is empty.")
        if question.is_mcq and proposed_answer:
            valid_labels = {opt.label.upper() for opt in question.options}
            stripped = proposed_answer.strip().upper()
            # If answer looks like a bare option label (e.g., "E" or "(E)"), check membership
            cleaned_label = stripped.strip("()[] ")
            if (
                len(cleaned_label) == 1
                and cleaned_label.isalpha()
                and cleaned_label not in valid_labels
            ):
                deterministic_errors.append(
                    f"Proposed option label '{cleaned_label}' is not among recognized options "
                    f"{sorted(valid_labels)}."
                )

        if deterministic_errors:
            return VerificationResult(
                is_verified=False,
                confidence=0.0,
                detected_errors=deterministic_errors,
                verification_notes=["Failed deterministic structural verification."],
                provider_name=provider_name or "deterministic",
                model_name=model or "structural-check",
            )

        provider = self._registry.select(provider_name)
        selected_model = self._registry.validate_model(provider, model)
        system_prompt, user_prompt = build_verification_prompts(
            question=question,
            proposed_answer=proposed_answer,
            explanation_text=explanation_text,
            solution_steps=solution_steps,
        )
        response = await provider.generate_structured(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            model=selected_model,
        )

        try:
            payload = _AIVerificationPayload.model_validate(response.parsed_json)
        except ValidationError as exc:
            raise ProviderError(
                f"Provider '{provider.name}' output failed verification schema validation: {exc}",
                retryable=False,
                details={"provider": provider.name},
            ) from exc

        return VerificationResult(
            is_verified=payload.is_verified and not payload.detected_errors,
            confidence=payload.confidence,
            detected_errors=payload.detected_errors,
            verification_notes=payload.verification_notes,
            suggested_correction=payload.suggested_correction,
            provider_name=response.usage.provider_name,
            model_name=response.usage.model_name,
            usage=response.usage,
        )
