"""Segmentation and parsing of OCR/corrected text into structured questions."""

from __future__ import annotations

import re

from practicevision.question_engine.classifier import classify_question
from practicevision.question_engine.schemas import ParsedQuestion, QuestionOption, QuestionType
from practicevision.question_engine.validators import validate_parsed_question

_QNUM_RE = re.compile(
    r"^\s*(?:Question\s*(?:No\.?)?\s*|Q\.?\s*)(\d{1,3})\s*[:.)\-]?\s*(.*)$",
    re.IGNORECASE,
)
_LEADING_NUM_RE = re.compile(r"^\s*(\d{1,3})\s*[.)]\s+(.*)$")

_DIRECTIONS_RE = re.compile(
    r"^\s*(?:Directions?|Passage|Context|Read the following)\b.*?"
    r"(?=\n\s*(?:Q\.?\s*\d+|Question\s+\d+|\d+\s*[.)])|\n\n|$)",
    re.IGNORECASE | re.DOTALL,
)

# Matches line-start options like "(A) text", "A) text", "A. text", "[A] text"
_LINE_OPTION_RE = re.compile(
    r"^\s*(?:\(([A-Fa-f1-5])\)|\[([A-Fa-f1-5])\]|([A-Fa-f])\s*[.)]|[1-5]\s*\))\s+(.*)$"
)

# Matches inline options on one line like "(A) 12 (B) 24 (C) 36 (D) 48"
_INLINE_OPTION_RE = re.compile(r"(?:^|\s)(?:\(([A-Fa-f])\)|([A-Fa-f])[.)])\s+")

_CODE_FENCE_RE = re.compile(r"```(?:\w+)?\n(.*?)```", re.DOTALL)


def _extract_inline_options(line: str) -> list[QuestionOption]:
    matches = list(_INLINE_OPTION_RE.finditer(line))
    if len(matches) < 2:
        return []
    # Require the first match to be A or B to reduce false positives in prose
    first_label = (matches[0].group(1) or matches[0].group(2) or "").upper()
    if first_label not in {"A", "B"}:
        return []
    options: list[QuestionOption] = []
    for idx, match in enumerate(matches):
        label = (match.group(1) or match.group(2) or "").upper()
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(line)
        options.append(QuestionOption(label=label, text=line[start:end].strip()))
    return options


def _parse_line_option(line: str) -> QuestionOption | None:
    stripped = line.strip()
    m = re.match(
        r"^(?:\(([A-Fa-f1-5])\)|\[([A-Fa-f1-5])\]|([A-Fa-f])[.)]|([1-5])\))\s*(.*)$", stripped
    )
    if not m:
        return None
    label = next(g for g in m.groups()[:4] if g is not None).upper()
    text = (m.group(5) or "").strip()
    return QuestionOption(label=label, text=text)


def parse_question_text(
    text: str,
    *,
    raw_ocr_text: str | None = None,
    ocr_confidence: float = 1.0,
    adapter_name: str = "generic_practice",
    confidence_threshold: float = 0.75,
) -> ParsedQuestion:
    """Parse OCR or user-corrected text into a validated ParsedQuestion.

    Never fabricates missing stems or missing answer options.
    """
    raw_text = text if raw_ocr_text is None else raw_ocr_text
    corrected_text = text.strip()

    if not corrected_text:
        empty_q = ParsedQuestion(
            question_type=QuestionType.UNKNOWN,
            stem="",
            raw_ocr_text=raw_text,
            corrected_text="",
            ocr_confidence=ocr_confidence,
            adapter_name=adapter_name,
        )
        return validate_parsed_question(empty_q, confidence_threshold=confidence_threshold)

    working = corrected_text
    context_or_passage: str | None = None
    code_snippet: str | None = None

    # Extract fenced code block if explicitly present
    code_match = _CODE_FENCE_RE.search(working)
    if code_match:
        code_snippet = code_match.group(1).strip()
        working = (working[: code_match.start()] + "\n" + working[code_match.end() :]).strip()

    # Extract explicit Directions / Passage header when separated from the question
    dir_match = _DIRECTIONS_RE.match(working)
    if dir_match and len(working) > dir_match.end():
        remainder = working[dir_match.end() :].strip()
        if remainder:
            context_or_passage = dir_match.group(0).strip()
            working = remainder

    lines = [line.rstrip() for line in working.splitlines()]
    stem_lines: list[str] = []
    options: list[QuestionOption] = []
    question_number: str | None = None
    in_options = False

    for line in lines:
        stripped = line.strip()
        if not stripped:
            if not in_options and stem_lines:
                stem_lines.append("")
            continue

        # Check question number on the first non-empty stem line
        if question_number is None and not stem_lines and not in_options:
            q_match = _QNUM_RE.match(stripped) or _LEADING_NUM_RE.match(stripped)
            if q_match:
                question_number = q_match.group(1)
                rest = q_match.group(2).strip()
                if rest:
                    stripped = rest
                else:
                    continue

        # Check inline multi-option lines (e.g. "(A) 10  (B) 20  (C) 30  (D) 40")
        inline_opts = _extract_inline_options(stripped)
        if inline_opts:
            in_options = True
            # Keep any leading text before first option as part of stem
            first_match = _INLINE_OPTION_RE.search(stripped)
            if first_match and first_match.start() > 0:
                prefix = stripped[: first_match.start()].strip()
                if prefix:
                    stem_lines.append(prefix)
            options.extend(inline_opts)
            continue

        single_opt = _parse_line_option(stripped)
        if single_opt is not None:
            in_options = True
            options.append(single_opt)
            continue

        if in_options and options:
            # Continuation line of the previous option
            last = options[-1]
            joined = f"{last.text} {stripped}".strip() if last.text else stripped
            options[-1] = last.model_copy(update={"text": joined})
        else:
            stem_lines.append(stripped)

    stem = "\n".join(stem_lines).strip()
    q_type = classify_question(corrected_text, options)

    # Heuristic un-fenced code snippet extraction for coding questions
    if q_type == QuestionType.CODING and code_snippet is None:
        code_lines = [
            ln
            for ln in stem.splitlines()
            if ln.startswith(("    ", "\t"))
            or re.match(r"^\s*(def |class |#include|int |public |for\s*\(|while\s*\(|return )", ln)
        ]
        if len(code_lines) >= 2:
            code_snippet = "\n".join(code_lines)

    parsed = ParsedQuestion(
        question_type=q_type,
        question_number=question_number,
        context_or_passage=context_or_passage,
        stem=stem,
        options=options,
        code_snippet=code_snippet,
        raw_ocr_text=raw_text,
        corrected_text=corrected_text,
        ocr_confidence=ocr_confidence,
        adapter_name=adapter_name,
    )
    return validate_parsed_question(parsed, confidence_threshold=confidence_threshold)
