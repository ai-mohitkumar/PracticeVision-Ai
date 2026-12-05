"""OCR confidence scoring and human-review abstention assessment."""

from __future__ import annotations

from pydantic import BaseModel, Field

from practicevision.vision.reading_order import OCRBlock


class ConfidenceReport(BaseModel):
    """Summary of OCR extraction confidence and whether human review is required."""

    mean_confidence: float = Field(ge=0.0, le=1.0)
    min_confidence: float = Field(ge=0.0, le=1.0)
    block_count: int = Field(ge=0)
    low_confidence_count: int = Field(ge=0)
    low_confidence_snippets: list[str] = Field(default_factory=list)
    threshold: float = Field(default=0.75, ge=0.0, le=1.0)
    requires_human_review: bool = False
    reason: str = ""


def evaluate_confidence(
    blocks: list[OCRBlock],
    *,
    threshold: float = 0.75,
) -> ConfidenceReport:
    """Compute weighted confidence metrics and decide if human correction is advised."""
    if not blocks:
        return ConfidenceReport(
            mean_confidence=0.0,
            min_confidence=0.0,
            block_count=0,
            low_confidence_count=0,
            threshold=threshold,
            requires_human_review=True,
            reason="No text blocks were recognized from the image.",
        )

    total_chars = sum(max(1, len(b.text.strip())) for b in blocks)
    weighted_sum = sum(b.confidence * max(1, len(b.text.strip())) for b in blocks)
    mean_conf = round(weighted_sum / total_chars, 4)
    min_conf = round(min(b.confidence for b in blocks), 4)

    low_blocks = [b for b in blocks if b.confidence < threshold]
    low_snippets = [b.text.strip() for b in low_blocks[:5] if b.text.strip()]

    requires_review = mean_conf < threshold or len(low_blocks) > max(1, len(blocks) // 3)
    reason = ""
    if mean_conf < threshold:
        reason = (
            f"Mean OCR confidence ({mean_conf:.2f}) is below threshold ({threshold:.2f}). "
            "Please review and correct the extracted text."
        )
    elif requires_review:
        reason = (
            f"{len(low_blocks)} of {len(blocks)} text segments have low confidence "
            f"(< {threshold:.2f}). Please verify highlighted lines."
        )

    return ConfidenceReport(
        mean_confidence=mean_conf,
        min_confidence=min_conf,
        block_count=len(blocks),
        low_confidence_count=len(low_blocks),
        low_confidence_snippets=low_snippets,
        threshold=threshold,
        requires_human_review=requires_review,
        reason=reason,
    )
