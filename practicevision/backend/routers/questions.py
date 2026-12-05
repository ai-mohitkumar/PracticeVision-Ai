"""Question parsing routes reusing existing adapters and question_engine."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from practicevision.adapters.registry import AdapterRegistry
from practicevision.backend.dependencies import AppContainer, get_container, get_current_user
from practicevision.backend.models.schemas import ParseQuestionRequest
from practicevision.database.models import User
from practicevision.question_engine.parser import parse_question_text
from practicevision.question_engine.schemas import ParsedQuestion

router = APIRouter(prefix="/questions", tags=["Questions"])
_adapter_registry = AdapterRegistry()


@router.post(
    "/parse",
    response_model=ParsedQuestion,
    summary="Parse OCR or corrected practice text into a structured ParsedQuestion",
)
def parse_question(
    body: ParseQuestionRequest,
    _user: User = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> ParsedQuestion:
    available_adapters = {a.name for a in _adapter_registry.list_adapters()}
    if body.adapter_name in available_adapters:
        adapter = _adapter_registry.get(body.adapter_name)
        parsed = adapter.normalize_question(
            body.text,
            ocr_confidence=body.ocr_confidence,
        )
        if body.raw_ocr_text is not None:
            return parsed.model_copy(update={"raw_ocr_text": body.raw_ocr_text})
        return parsed

    return parse_question_text(
        body.text,
        raw_ocr_text=body.raw_ocr_text,
        ocr_confidence=body.ocr_confidence,
        adapter_name=body.adapter_name,
        confidence_threshold=container.settings.ocr_confidence_threshold,
    )
