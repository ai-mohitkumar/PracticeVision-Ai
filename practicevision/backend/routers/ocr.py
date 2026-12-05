"""Authenticated OCR upload endpoint with strict validation and temp file cleanup."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, UploadFile
from sqlalchemy.orm import Session

from practicevision.adapters.registry import AdapterRegistry
from practicevision.backend.dependencies import (
    AppContainer,
    get_container,
    get_current_user,
    get_db,
)
from practicevision.backend.models.schemas import OCRUploadResponse
from practicevision.core.exceptions import ImageValidationError, PayloadTooLargeError
from practicevision.database.models import User
from practicevision.database.repositories import PracticeRepository, UserRepository
from practicevision.vision.preprocessing import SUPPORTED_IMAGE_EXTENSIONS, validate_image_path

router = APIRouter(tags=["OCR"])
_adapter_registry = AdapterRegistry()

_ALLOWED_MIME_PREFIXES: tuple[str, ...] = (
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/bmp",
    "image/webp",
    "application/octet-stream",
)


@router.post(
    "/ocr",
    response_model=OCRUploadResponse,
    summary="Extract OCR text and parse a practice question from an uploaded screenshot",
)
async def extract_ocr(
    file: UploadFile = File(..., description="Authorized practice screenshot image"),
    adapter_name: str = Form(default="auto", max_length=64),
    engine: Literal["auto", "paddleocr", "tesseract"] = Form(default="auto"),
    lang: str = Form(default="en", max_length=16),
    _current_user: User = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
    db: Session = Depends(get_db),
) -> OCRUploadResponse:
    filename = file.filename or "upload.png"
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_IMAGE_EXTENSIONS:
        raise ImageValidationError(
            f"Unsupported image extension '{suffix}'. "
            f"Supported formats: {sorted(SUPPORTED_IMAGE_EXTENSIONS)}",
            details={"suffix": suffix},
        )

    content_type = (file.content_type or "").lower()
    if content_type and not any(
        content_type.startswith(prefix) for prefix in _ALLOWED_MIME_PREFIXES
    ):
        raise ImageValidationError(
            f"Unsupported content type '{content_type}'.",
            details={"content_type": content_type},
        )

    max_bytes = container.settings.max_upload_bytes
    total_read = 0
    tmp_path: Path | None = None

    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp_file:
            tmp_path = Path(tmp_file.name)
            while True:
                chunk = await file.read(65536)
                if not chunk:
                    break
                total_read += len(chunk)
                if total_read > max_bytes:
                    raise PayloadTooLargeError(
                        f"Uploaded image exceeds maximum limit of {max_bytes} bytes.",
                        details={"max_bytes": max_bytes},
                    )
                tmp_file.write(chunk)

        if total_read == 0:
            raise ImageValidationError("Uploaded image file is empty.")

        metadata = validate_image_path(tmp_path, max_bytes=max_bytes)

        crop_boxes: list[tuple[int, int, int, int]] | None = None
        if adapter_name != "auto":
            adapter = _adapter_registry.get(adapter_name)
            rois = adapter.extract_question_regions(
                image_width=metadata.width,
                image_height=metadata.height,
            )
            crop_boxes = [roi.to_pixel_box(metadata.width, metadata.height) for roi in rois]

        ocr_result = container.ocr_pipeline.run_on_image(
            tmp_path,
            preferred_engine=engine,
            lang=lang,
            crop_boxes=crop_boxes,
        )

        selected_adapter, adapter_match = _adapter_registry.detect_best(
            image_width=metadata.width,
            image_height=metadata.height,
            sample_text=ocr_result.full_text,
            preferred_name=adapter_name,
        )
        if adapter_name != "auto" and not ocr_result.full_text.strip() and crop_boxes:
            ocr_result = container.ocr_pipeline.run_on_image(
                tmp_path,
                preferred_engine=engine,
                lang=lang,
                crop_boxes=None,
            )

        parsed_question = selected_adapter.normalize_question(
            ocr_result.full_text,
            ocr_confidence=ocr_result.confidence.mean_confidence,
        )
        PracticeRepository(db).record_ocr_activity(
            user_id=_current_user.id,
            engine_name=ocr_result.engine_name,
        )
        UserRepository(db).touch_last_active(_current_user.id)

        return OCRUploadResponse(
            ocr_result=ocr_result,
            adapter_match=adapter_match,
            parsed_question=parsed_question,
            screenshot_retained=False,
        )
    finally:
        await file.close()
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
