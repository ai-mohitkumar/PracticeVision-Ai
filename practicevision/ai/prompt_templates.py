"""Prompt templates for structured practice explanations and independent verification."""

from __future__ import annotations

from practicevision.question_engine.schemas import ParsedQuestion, QuestionType


def format_question_for_prompt(question: ParsedQuestion) -> str:
    """Render a ParsedQuestion deterministically for AI prompt consumption."""
    lines: list[str] = [f"Question Type: {question.question_type.value}"]
    if question.question_number:
        lines.append(f"Question Number: {question.question_number}")
    if question.context_or_passage:
        lines.append(f"Context/Passage:\n{question.context_or_passage}")
    lines.append(f"Stem:\n{question.stem}")
    if question.code_snippet:
        lines.append(f"Code Snippet:\n```\n{question.code_snippet}\n```")
    if question.options:
        lines.append("Options:")
        for opt in question.options:
            lines.append(f"({opt.label}) {opt.text}")
    else:
        lines.append("Options: None recognized")
    lines.append(f"OCR Confidence: {question.ocr_confidence:.2f}")
    if question.warnings:
        lines.append("Parser Warnings: " + "; ".join(question.warnings))
    return "\n".join(lines)


EXPLANATION_SYSTEM_PROMPT = (
    "You are PracticeVision AI, an educational practice-question tutor. "
    "Analyze ONLY the authorized practice question provided. "
    "Respond strictly with a single valid JSON object matching these exact keys:\n"
    "{\n"
    '  "relevant_concepts": ["string", ...],\n'
    '  "explanation": "clear conceptual explanation",\n'
    '  "solution_steps": ["step 1", "step 2", ...],\n'
    '  "final_answer": "concise final answer or option label, or null if abstaining",\n'
    '  "confidence": 0.0 to 1.0,\n'
    '  "uncertainty_notes": ["string", ...],\n'
    '  "abstained": false,\n'
    '  "abstention_reason": null or "string"\n'
    "}\n"
    "If the question is ambiguous, missing crucial numbers/options, or contradictory, "
    'set "abstained": true, "final_answer": null, and explain why in "abstention_reason".'
)


CODING_EXTENSION_PROMPT = (
    '\nFor coding questions, also include a "coding_solution" object with:\n'
    "{\n"
    '  "problem_statement": "concise problem summary",\n'
    '  "constraints": ["constraint 1", ...],\n'
    '  "algorithm": "approach description",\n'
    '  "complexity": "Time: O(...), Space: O(...)",\n'
    '  "generated_code": "complete clean source code",\n'
    '  "language": "python",\n'
    '  "test_cases": ["input -> expected output", ...]\n'
    "}"
)


def build_explanation_prompts(question: ParsedQuestion) -> tuple[str, str]:
    """Return (system_prompt, user_prompt) for practice question explanation."""
    system_prompt = EXPLANATION_SYSTEM_PROMPT
    if question.question_type == QuestionType.CODING:
        system_prompt += CODING_EXTENSION_PROMPT
    user_prompt = (
        "Provide a clear educational explanation and step-by-step solution for this "
        "practice question:\n\n"
        f"{format_question_for_prompt(question)}"
    )
    return system_prompt, user_prompt


VERIFICATION_SYSTEM_PROMPT = (
    "You are an independent answer verifier for educational practice questions. "
    "Check whether the proposed answer and solution steps logically and mathematically "
    "follow from the question without inventing missing data. "
    "Respond strictly with a single valid JSON object matching these exact keys:\n"
    "{\n"
    '  "is_verified": true or false,\n'
    '  "confidence": 0.0 to 1.0,\n'
    '  "detected_errors": ["string", ...],\n'
    '  "verification_notes": ["string", ...],\n'
    '  "suggested_correction": null or "string"\n'
    "}"
)


def build_verification_prompts(
    *,
    question: ParsedQuestion,
    proposed_answer: str | None,
    explanation_text: str,
    solution_steps: list[str],
) -> tuple[str, str]:
    """Return (system_prompt, user_prompt) for independent verification."""
    steps_block = "\n".join(f"- {step}" for step in solution_steps) or "(none provided)"
    user_prompt = (
        "Verify the following practice solution independently.\n\n"
        f"=== QUESTION ===\n{format_question_for_prompt(question)}\n\n"
        f"=== PROPOSED SOLUTION ===\n"
        f"Proposed Answer: {proposed_answer or '(none)'}\n"
        f"Explanation: {explanation_text}\n"
        f"Steps:\n{steps_block}"
    )
    return VERIFICATION_SYSTEM_PROMPT, user_prompt
