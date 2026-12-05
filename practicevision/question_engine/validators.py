"""Structural validators for parsed questions."""

from __future__ import annotations

from practicevision.question_engine.schemas import ParsedQuestion


def validate_parsed_question(
    question: ParsedQuestion,
    *,
    confidence_threshold: float = 0.75,
) -> ParsedQuestion:
    """Validate parsed question completeness and flag low-confidence or anomalous extractions."""
    warnings = list(question.warnings)
    needs_review = question.needs_human_review

    if not question.stem.strip():
        warnings.append("Question stem is empty. Please review or enter the question text.")
        needs_review = True

    if question.ocr_confidence < confidence_threshold:
        warnings.append(
            f"OCR confidence ({question.ocr_confidence:.2f}) is below threshold "
            f"({confidence_threshold:.2f}). Verify text before requesting explanation."
        )
        needs_review = True

    if len(question.options) == 1:
        warnings.append(
            "Only 1 option was detected. If this is an MCQ, check whether options "
            "were cropped or misread."
        )
        needs_review = True

    if question.options:
        labels = [opt.label.upper() for opt in question.options]
        if len(labels) != len(set(labels)):
            warnings.append("Duplicate option labels detected; please verify option segmentation.")
            needs_review = True

        # Detect gaps in alphabetic option sequences (e.g., A, C, D missing B)
        if all(len(lbl) == 1 and "A" <= lbl <= "F" for lbl in labels):
            ords = sorted(ord(lbl) for lbl in labels)
            expected = list(range(ord("A"), ords[-1] + 1))
            missing = [chr(code) for code in expected if code not in ords]
            if missing:
                warnings.append(
                    f"Option sequence has missing label(s): {', '.join(missing)}. "
                    "No missing options were invented."
                )
                needs_review = True

        empty_opts = [opt.label for opt in question.options if not opt.text.strip()]
        if empty_opts:
            warnings.append(f"Empty option text for label(s): {', '.join(empty_opts)}.")
            needs_review = True

    # Deduplicate warnings while preserving order
    deduped_warnings = list(dict.fromkeys(warnings))
    return question.model_copy(
        update={
            "warnings": deduped_warnings,
            "needs_human_review": needs_review,
        }
    )
