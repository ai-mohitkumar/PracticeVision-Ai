"""Unit tests for question parsing, classification, and abstention validation."""

from __future__ import annotations

from practicevision.question_engine.parser import parse_question_text
from practicevision.question_engine.schemas import QuestionType


def test_parse_numerical_mcq_with_inline_options() -> None:
    text = (
        "Q4. A train covers 180 km in 3 hours. Find its speed.\n"
        "(A) 50 km/h (B) 60 km/h (C) 70 km/h (D) 80 km/h"
    )
    parsed = parse_question_text(text, ocr_confidence=0.94)
    assert parsed.question_number == "4"
    assert parsed.question_type == QuestionType.NUMERICAL_APTITUDE
    assert parsed.is_mcq is True
    assert [o.label for o in parsed.options] == ["A", "B", "C", "D"]
    assert parsed.options[1].text == "60 km/h"
    assert parsed.needs_human_review is False


def test_parse_coding_question_extracts_code_block() -> None:
    text = (
        "Q2. What is the output of the following Python function?\n"
        "```python\n"
        "def solve(nums):\n"
        "    return sum(nums)\n"
        "```"
    )
    parsed = parse_question_text(text, ocr_confidence=0.91)
    assert parsed.question_type == QuestionType.CODING
    assert parsed.code_snippet is not None
    assert "def solve(nums):" in parsed.code_snippet


def test_parse_verbal_logical_and_data_interpretation() -> None:
    verbal = parse_question_text(
        "Q1. Choose the synonym of 'LUCID'.\n(A) Clear\n(B) Vague\n(C) Dark\n(D) Harsh",
        ocr_confidence=0.9,
    )
    assert verbal.question_type == QuestionType.VERBAL_REASONING

    logical = parse_question_text(
        "Statements: All pens are books. Some books are pencils.\n"
        "Conclusions: Some pens are pencils.",
        ocr_confidence=0.9,
    )
    assert logical.question_type == QuestionType.LOGICAL_REASONING

    di = parse_question_text(
        "Study the following table of sales in 2023 and 2024 and find the percentage growth.",
        ocr_confidence=0.9,
    )
    assert di.question_type == QuestionType.DATA_INTERPRETATION


def test_parser_never_invents_missing_options_and_flags_low_confidence() -> None:
    text = "Q7. Identify the missing option case.\n(A) First\n(C) Third\n(D) Fourth"
    parsed = parse_question_text(text, ocr_confidence=0.62)
    assert [o.label for o in parsed.options] == ["A", "C", "D"]
    assert parsed.needs_human_review is True
    assert any("missing label(s): B" in w for w in parsed.warnings)
    assert any("below threshold" in w for w in parsed.warnings)
