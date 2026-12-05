"""Pydantic schemas for parsed practice questions."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field


class QuestionType(StrEnum):
    """Supported practice question categories."""

    MCQ = "mcq"
    NUMERICAL_APTITUDE = "numerical_aptitude"
    LOGICAL_REASONING = "logical_reasoning"
    VERBAL_REASONING = "verbal_reasoning"
    DATA_INTERPRETATION = "data_interpretation"
    CODING = "coding"
    UNKNOWN = "unknown"


class QuestionOption(BaseModel):
    """A single recognized answer option without fabricating missing choices."""

    label: str = Field(min_length=1, max_length=8)
    text: str = Field(default="")


class ParsedQuestion(BaseModel):
    """Structured question representation preserving source OCR text and confidence."""

    question_type: QuestionType = QuestionType.UNKNOWN
    question_number: str | None = None
    context_or_passage: str | None = None
    stem: str = ""
    options: list[QuestionOption] = Field(default_factory=list)
    code_snippet: str | None = None
    raw_ocr_text: str = ""
    corrected_text: str = ""
    ocr_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    adapter_name: str = "generic_practice"
    warnings: list[str] = Field(default_factory=list)
    needs_human_review: bool = False

    @property
    def is_mcq(self) -> bool:
        """True when at least two answer choices were explicitly recognized."""
        return len(self.options) >= 2
