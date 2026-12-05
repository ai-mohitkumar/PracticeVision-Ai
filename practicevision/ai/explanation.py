"""Practice explanation service with structured validation and abstention."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from practicevision.ai.prompt_templates import build_explanation_prompts
from practicevision.ai.provider import ProviderRegistry, ProviderUsage
from practicevision.core.exceptions import ProviderError
from practicevision.question_engine.schemas import ParsedQuestion, QuestionOption, QuestionType


class McqStructuredResponse(BaseModel):
    """Structured MCQ explanation payload."""

    question: str
    detected_options: list[QuestionOption] = Field(default_factory=list)
    selected_answer: str | None = None
    explanation: str = ""
    relevant_concepts: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    needs_human_review: bool = False


class CodingStructuredResponse(BaseModel):
    """Structured coding solution payload."""

    problem_statement: str
    constraints: list[str] = Field(default_factory=list)
    algorithm: str = ""
    complexity: str = ""
    generated_code: str = ""
    language: str = "python"
    explanation: str = ""
    test_cases: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    needs_human_review: bool = False


class _AIExplanationPayload(BaseModel):
    """Strict schema validated against raw AI JSON output."""

    relevant_concepts: list[str] = Field(default_factory=list)
    explanation: str = ""
    solution_steps: list[str] = Field(default_factory=list)
    final_answer: str | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    uncertainty_notes: list[str] = Field(default_factory=list)
    abstained: bool = False
    abstention_reason: str | None = None
    coding_solution: dict[str, Any] | None = None


class PracticeExplanation(BaseModel):
    """Complete structured explanation response returned to backend/desktop callers."""

    recognized_question: str
    question_mode: Literal["mcq", "coding", "general"] = "general"
    relevant_concepts: list[str] = Field(default_factory=list)
    explanation: str = ""
    solution_steps: list[str] = Field(default_factory=list)
    final_answer: str | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    uncertainty_notes: list[str] = Field(default_factory=list)
    abstained: bool = False
    abstention_reason: str | None = None
    verification_notes: list[str] = Field(default_factory=list)
    provider_name: str
    model_name: str
    usage: ProviderUsage | None = None
    mcq_result: McqStructuredResponse | None = None
    coding_result: CodingStructuredResponse | None = None


class ExplanationService:
    """Generates validated practice explanations with confidence-based abstention."""

    def __init__(
        self,
        registry: ProviderRegistry,
        *,
        ocr_confidence_threshold: float = 0.75,
        ai_abstention_threshold: float = 0.45,
    ) -> None:
        self._registry = registry
        self._ocr_threshold = ocr_confidence_threshold
        self._ai_threshold = ai_abstention_threshold

    def _abstention_check(self, question: ParsedQuestion) -> str | None:
        if not question.stem.strip():
            return "Question stem is empty; please provide or correct the question text."
        if question.ocr_confidence < self._ocr_threshold:
            return (
                f"OCR confidence ({question.ocr_confidence:.2f}) is below threshold "
                f"({self._ocr_threshold:.2f}). Please review and correct OCR text first."
            )
        if question.needs_human_review:
            reasons = "; ".join(question.warnings) or "Question requires manual verification."
            return f"Question flagged for human review: {reasons}"
        return None

    async def explain(
        self,
        question: ParsedQuestion,
        *,
        provider_name: str | None = None,
        model: str | None = None,
        force: bool = False,
    ) -> PracticeExplanation:
        """Generate a structured explanation or abstain cleanly on ambiguous input."""
        abstention_reason = None if force else self._abstention_check(question)
        if abstention_reason is not None:
            return PracticeExplanation(
                recognized_question=question.stem,
                explanation=(
                    "Explanation withheld until question ambiguity or OCR issues are resolved."
                ),
                confidence=0.0,
                uncertainty_notes=list(question.warnings),
                abstained=True,
                abstention_reason=abstention_reason,
                verification_notes=["Abstained prior to AI inference."],
                provider_name=provider_name or "none",
                model_name=model or "none",
            )

        provider = self._registry.select(provider_name)
        selected_model = self._registry.validate_model(provider, model)
        system_prompt, user_prompt = build_explanation_prompts(question)
        response = await provider.generate_structured(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            model=selected_model,
        )

        try:
            payload = _AIExplanationPayload.model_validate(response.parsed_json)
        except ValidationError as exc:
            raise ProviderError(
                f"Provider '{provider.name}' output failed explanation schema validation: {exc}",
                retryable=False,
                details={"provider": provider.name},
            ) from exc

        abstained = payload.abstained or payload.confidence < self._ai_threshold
        abstention_msg = payload.abstention_reason
        if abstained and not abstention_msg:
            abstention_msg = (
                f"AI confidence ({payload.confidence:.2f}) is below abstention threshold "
                f"({self._ai_threshold:.2f})."
            )

        is_coding = question.question_type == QuestionType.CODING
        is_mcq = question.is_mcq or question.question_type == QuestionType.MCQ
        question_mode: Literal["mcq", "coding", "general"] = (
            "coding" if is_coding else ("mcq" if is_mcq else "general")
        )

        mcq_result: McqStructuredResponse | None = None
        coding_result: CodingStructuredResponse | None = None

        if is_coding:
            if payload.coding_solution is not None:
                try:
                    raw_coding = dict(payload.coding_solution)
                    raw_coding.setdefault("problem_statement", question.stem)
                    raw_coding.setdefault("explanation", payload.explanation)
                    raw_coding.setdefault("confidence", payload.confidence)
                    raw_coding.setdefault(
                        "needs_human_review", abstained or question.needs_human_review
                    )
                    coding_result = CodingStructuredResponse.model_validate(raw_coding)
                except ValidationError as exc:
                    raise ProviderError(
                        f"Provider '{provider.name}' output failed coding schema validation: {exc}",
                        retryable=False,
                        details={"provider": provider.name},
                    ) from exc
            else:
                coding_result = CodingStructuredResponse(
                    problem_statement=question.stem,
                    constraints=[],
                    algorithm="\n".join(payload.solution_steps),
                    complexity="",
                    generated_code="" if abstained else (payload.final_answer or ""),
                    language="python",
                    explanation=payload.explanation,
                    test_cases=[],
                    confidence=payload.confidence,
                    needs_human_review=abstained or question.needs_human_review,
                )
        elif is_mcq:
            mcq_result = McqStructuredResponse(
                question=question.stem,
                detected_options=list(question.options),
                selected_answer=None if abstained else payload.final_answer,
                explanation=payload.explanation,
                relevant_concepts=list(payload.relevant_concepts),
                confidence=payload.confidence,
                needs_human_review=abstained or question.needs_human_review,
            )

        return PracticeExplanation(
            recognized_question=question.stem,
            question_mode=question_mode,
            relevant_concepts=payload.relevant_concepts,
            explanation=payload.explanation,
            solution_steps=payload.solution_steps,
            final_answer=None if abstained else payload.final_answer,
            confidence=payload.confidence,
            uncertainty_notes=payload.uncertainty_notes,
            abstained=abstained,
            abstention_reason=abstention_msg,
            verification_notes=[
                "Pending independent verification." if not abstained else "Abstained."
            ],
            provider_name=response.usage.provider_name,
            model_name=response.usage.model_name,
            usage=response.usage,
            mcq_result=mcq_result,
            coding_result=coding_result,
        )
