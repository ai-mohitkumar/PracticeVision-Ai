"""Rule-based and keyword-driven classifier for practice questions."""

from __future__ import annotations

import re

from practicevision.question_engine.schemas import QuestionOption, QuestionType

_CODING_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(def |class |import |from |return |print\(|lambda )\b"),
    re.compile(r"\b(public static|int main|#include|std::|System\.out|console\.log)\b"),
    re.compile(
        r"\b(time complexity|space complexity|big-?o|linked list|binary tree|array|algorithm)\b",
        re.I,
    ),
    re.compile(r"[{};]\s*$", re.M),
)

_DI_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(table|bar graph|pie chart|line graph|histogram|chart below|study the following data|"
        r"following table|percentage distribution|sales in|production of)\b",
        re.I,
    ),
    re.compile(r"(\|\s*\w+.*\|)|(\b\d{4}\s+\d+\s+\d+\b)"),
)

_VERBAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(synonym|antonym|idiom|phrase|fill in the blank|grammatically correct|"
        r"spotting errors|nearest in meaning|opposite in meaning|reading comprehension|"
        r"choose the word|best expresses)\b",
        re.I,
    ),
)

_LOGICAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(syllogism|statements?:|conclusions?:|blood relation|seating arrangement|"
        r"coding-decoding|odd one out|next in the series|complete the series|"
        r"all\s+\w+\s+are\s+\w+|some\s+\w+\s+are\s+\w+|north|south|east|west)\b",
        re.I,
    ),
)

_NUMERICAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(calculate|find the value|simplify|solve for|profit|loss|simple interest|"
        r"compound interest|speed|distance|upstream|downstream|probability|permutation|"
        r"combination|average|percentage|ratio|lcm|hcf|remainder|divisible)\b",
        re.I,
    ),
    re.compile(r"[=+\-*/%^]|√|\bx\^2\b"),
)


def classify_question(text: str, options: list[QuestionOption]) -> QuestionType:
    """Classify a practice question without mutating or inventing content."""
    stripped = text.strip()
    if not stripped:
        return QuestionType.UNKNOWN

    if (
        sum(1 for p in _CODING_PATTERNS if p.search(stripped)) >= 2
        or "def " in stripped
        or "#include" in stripped
    ):
        return QuestionType.CODING

    if any(p.search(stripped) for p in _DI_PATTERNS):
        return QuestionType.DATA_INTERPRETATION

    if any(p.search(stripped) for p in _VERBAL_PATTERNS):
        return QuestionType.VERBAL_REASONING

    if any(p.search(stripped) for p in _LOGICAL_PATTERNS):
        return QuestionType.LOGICAL_REASONING

    if any(p.search(stripped) for p in _NUMERICAL_PATTERNS):
        return QuestionType.NUMERICAL_APTITUDE

    if len(options) >= 2:
        return QuestionType.MCQ

    return QuestionType.UNKNOWN
