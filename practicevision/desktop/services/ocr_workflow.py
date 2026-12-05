"""Desktop workflow service coordinating adapters, OCR extraction, and local session storage."""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field

from practicevision.adapters.base import AdapterConfidenceReport, AdapterMatch
from practicevision.adapters.registry import AdapterRegistry
from practicevision.ai.explanation import PracticeExplanation
from practicevision.ai.verification import VerificationResult
from practicevision.core.config import AppSettings
from practicevision.core.exceptions import AuthenticationError, OCREngineError
from practicevision.core.logging import get_logger
from practicevision.desktop.services.backend_client import (
    BackendAPIClient,
    BackendConnectionError,
)
from practicevision.desktop.services.session_store import (
    ActivationSessionStore,
    DesktopSessionStore,
)
from practicevision.question_engine.parser import parse_question_text
from practicevision.question_engine.schemas import ParsedQuestion, QuestionType
from practicevision.vision.confidence import evaluate_confidence
from practicevision.vision.ocr_engine import OCRPipeline, OCRPipelineResult
from practicevision.vision.preprocessing import ImageMetadata, validate_image_path

logger = get_logger("desktop.services.ocr_workflow")


class OCRWorkflowOutput(BaseModel):
    """Combined output of adapter selection, OCR extraction, and question parsing."""

    ocr_result: OCRPipelineResult
    adapter_match: AdapterMatch
    adapter_confidence: AdapterConfidenceReport
    parsed_question: ParsedQuestion


class PracticeSessionEntry(BaseModel):
    """Privacy-safe local session record (omits screenshot binaries by default)."""

    session_id: str = Field(default_factory=lambda: str(uuid.uuid4())[:8])
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    adapter_name: str
    question_type: str
    stem_preview: str
    ocr_confidence: float
    needs_human_review: bool
    parsed_question: ParsedQuestion
    screenshot_path: str | None = None


class OCRWorkflowService:
    """Orchestrates local screenshot validation, OCR, adapter normalization, and sessions."""

    def __init__(
        self,
        settings: AppSettings,
        *,
        ocr_pipeline: OCRPipeline | None = None,
        adapter_registry: AdapterRegistry | None = None,
        backend_client: BackendAPIClient | None = None,
    ) -> None:
        self._settings = settings
        self._ocr_pipeline = ocr_pipeline or OCRPipeline(
            confidence_threshold=settings.ocr_confidence_threshold,
            max_upload_bytes=settings.max_upload_bytes,
        )
        self._registry = adapter_registry or AdapterRegistry()
        session_store = (
            DesktopSessionStore(settings.desktop_session_path)
            if settings.app_env != "test" or settings.desktop_remember_session
            else None
        )
        activation_store = (
            ActivationSessionStore(settings.desktop_activation_session_path)
            if settings.app_env != "test"
            else None
        )
        self._backend_client = backend_client or BackendAPIClient(
            settings.backend_api_url,
            timeout_seconds=float(settings.ai_request_timeout_seconds),
            session_store=session_store,
            activation_store=activation_store,
            remember_session=settings.desktop_remember_session,
        )

    @property
    def backend_client(self) -> BackendAPIClient:
        return self._backend_client

    @property
    def settings(self) -> AppSettings:
        return self._settings

    @property
    def registry(self) -> AdapterRegistry:
        return self._registry

    def available_ocr_engines(self) -> list[str]:
        """Return list of locally available OCR backends."""
        return self._ocr_pipeline.available_engines()

    def describe_ocr_strategy(self) -> str:
        """Describe effective OCR strategy (local engines vs backend OCR fallback)."""
        local = self.available_ocr_engines()
        if local:
            return f"local:{','.join(local)}"
        if self._settings.ocr_enable_backend_fallback:
            return "backend-ocr-fallback (install Tesseract for offline local OCR)"
        return "unconfigured (install Tesseract OCR or enable backend OCR fallback)"

    def validate_screenshot(self, path: Path | str) -> ImageMetadata:
        """Validate an authorized user-selected screenshot."""
        return validate_image_path(path, max_bytes=self._settings.max_upload_bytes)

    def process_screenshot(
        self,
        image_path: Path | str,
        *,
        preferred_adapter: str = "auto",
        preferred_engine: str = "auto",
    ) -> OCRWorkflowOutput:
        """Run adapter-aware OCR and question parsing on a screenshot."""
        metadata = self.validate_screenshot(image_path)

        if not self.available_ocr_engines():
            if self._settings.ocr_enable_backend_fallback and self._backend_client.is_authenticated:
                self._backend_client.set_base_url(self._settings.backend_api_url)
                remote = self._backend_client.extract_ocr(
                    image_path,
                    adapter_name=preferred_adapter,
                    engine=preferred_engine,
                )
                ocr_res = OCRPipelineResult.model_validate(remote["ocr_result"])
                adapter_match = AdapterMatch.model_validate(remote["adapter_match"])
                parsed_q = ParsedQuestion.model_validate(remote["parsed_question"])
                selected_adapter = self._registry.get(adapter_match.adapter_name)
                adapter_conf = selected_adapter.report_confidence(
                    layout_confidence=adapter_match.confidence,
                    ocr_confidence=ocr_res.confidence.mean_confidence,
                )
                return OCRWorkflowOutput(
                    ocr_result=ocr_res,
                    adapter_match=adapter_match,
                    adapter_confidence=adapter_conf,
                    parsed_question=parsed_q,
                )
            raise OCREngineError(
                "No local OCR engine (Tesseract/PaddleOCR) is installed on this workstation. "
                "Install Tesseract OCR for offline local extraction, or sign in under API Status "
                "to process screenshots securely via the authenticated PracticeVision backend.",
                details={
                    "available_local_engines": [],
                    "backend_ocr_fallback_enabled": self._settings.ocr_enable_backend_fallback,
                },
            )

        # If an explicit non-generic adapter is chosen, use its regions first
        crop_boxes: list[tuple[int, int, int, int]] | None = None
        if preferred_adapter != "auto":
            adapter = self._registry.get(preferred_adapter)
            rois = adapter.extract_question_regions(
                image_width=metadata.width,
                image_height=metadata.height,
            )
            crop_boxes = [roi.to_pixel_box(metadata.width, metadata.height) for roi in rois]

        ocr_result = self._ocr_pipeline.run_on_image(
            image_path,
            preferred_engine=preferred_engine,
            crop_boxes=crop_boxes,
        )

        # Auto-detect best matching adapter using recognized text
        selected_adapter, adapter_match = self._registry.detect_best(
            image_width=metadata.width,
            image_height=metadata.height,
            sample_text=ocr_result.full_text,
            preferred_name=preferred_adapter,
        )

        # Fallback if a chosen adapter's cropped region yielded empty text
        if preferred_adapter != "auto" and not ocr_result.full_text.strip() and crop_boxes:
            logger.warning(
                "Adapter %s region crop yielded empty text; falling back to full-frame OCR.",
                preferred_adapter,
            )
            ocr_result = self._ocr_pipeline.run_on_image(
                image_path,
                preferred_engine=preferred_engine,
                crop_boxes=None,
            )

        parsed_question = selected_adapter.normalize_question(
            ocr_result.full_text,
            ocr_confidence=ocr_result.confidence.mean_confidence,
        )
        adapter_conf = selected_adapter.report_confidence(
            layout_confidence=adapter_match.confidence,
            ocr_confidence=ocr_result.confidence.mean_confidence,
        )

        return OCRWorkflowOutput(
            ocr_result=ocr_result,
            adapter_match=adapter_match,
            adapter_confidence=adapter_conf,
            parsed_question=parsed_question,
        )

    def process_screenshot_queue(
        self,
        image_paths: Sequence[Path | str],
        *,
        preferred_adapter: str = "auto",
        preferred_engine: str = "auto",
        force_question_type: QuestionType | None = None,
    ) -> OCRWorkflowOutput:
        """Run OCR across one or more queued screenshots and stitch multi-part text."""
        paths = [Path(p) for p in image_paths]
        if not paths:
            raise ValueError("At least one screenshot path is required.")

        if len(paths) == 1:
            single = self.process_screenshot(
                paths[0],
                preferred_adapter=preferred_adapter,
                preferred_engine=preferred_engine,
            )
            if force_question_type is not None:
                updated_q = single.parsed_question.model_copy(
                    update={"question_type": force_question_type}
                )
                return single.model_copy(update={"parsed_question": updated_q})
            return single

        outputs = [
            self.process_screenshot(
                path,
                preferred_adapter=preferred_adapter,
                preferred_engine=preferred_engine,
            )
            for path in paths
        ]
        combined_text = "\n\n".join(
            f"--- Screenshot {idx + 1}/{len(outputs)} ---\n{out.ocr_result.full_text.strip()}"
            for idx, out in enumerate(outputs)
        )
        all_blocks = [block for out in outputs for block in out.ocr_result.blocks]
        merged_conf = evaluate_confidence(
            all_blocks,
            threshold=self._settings.ocr_confidence_threshold,
        )
        first = outputs[0]
        warnings = list(dict.fromkeys(w for out in outputs for w in out.ocr_result.warnings))
        merged_ocr = OCRPipelineResult(
            engine_name=first.ocr_result.engine_name,
            full_text=combined_text,
            blocks=first.ocr_result.blocks,
            confidence=merged_conf,
            image_width=first.ocr_result.image_width,
            image_height=first.ocr_result.image_height,
            scale_factor=first.ocr_result.scale_factor,
            warnings=warnings,
        )
        parsed = self.reparse_corrected_text(
            combined_text,
            raw_ocr_text=combined_text,
            ocr_confidence=merged_conf.mean_confidence,
            adapter_name=first.adapter_match.adapter_name,
        )
        if force_question_type is not None:
            parsed = parsed.model_copy(
                update={
                    "question_type": force_question_type,
                    "stem": (
                        combined_text if force_question_type == QuestionType.CODING else parsed.stem
                    ),
                }
            )
        selected_adapter = self._registry.get(first.adapter_match.adapter_name)
        adapter_conf = selected_adapter.report_confidence(
            layout_confidence=first.adapter_match.confidence,
            ocr_confidence=merged_conf.mean_confidence,
        )
        return OCRWorkflowOutput(
            ocr_result=merged_ocr,
            adapter_match=first.adapter_match,
            adapter_confidence=adapter_conf,
            parsed_question=parsed,
        )

    def reparse_corrected_text(
        self,
        corrected_text: str,
        *,
        raw_ocr_text: str,
        ocr_confidence: float,
        adapter_name: str = "generic_practice",
    ) -> ParsedQuestion:
        """Re-parse manually corrected OCR text into an updated ParsedQuestion."""
        if adapter_name in {a.name for a in self._registry.list_adapters()}:
            adapter = self._registry.get(adapter_name)
            parsed = adapter.normalize_question(
                corrected_text,
                ocr_confidence=ocr_confidence,
            )
            return parsed.model_copy(update={"raw_ocr_text": raw_ocr_text})

        return parse_question_text(
            corrected_text,
            raw_ocr_text=raw_ocr_text,
            ocr_confidence=ocr_confidence,
            adapter_name=adapter_name,
            confidence_threshold=self._settings.ocr_confidence_threshold,
        )

    def load_sessions(self) -> list[PracticeSessionEntry]:
        """Load persisted local session summaries if present."""
        path = self._settings.local_sessions_path
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return [PracticeSessionEntry.model_validate(item) for item in data]
        except Exception as exc:
            logger.warning("Failed to load local sessions from %s: %s", path, exc)
            return []

    def save_sessions(self, sessions: list[PracticeSessionEntry]) -> None:
        """Persist local session summaries respecting screenshot privacy settings."""
        path = self._settings.local_sessions_path
        path.parent.mkdir(parents=True, exist_ok=True)
        sanitized: list[dict[str, object]] = []
        for entry in sessions:
            item = entry
            if not self._settings.store_screenshots_by_default:
                item = entry.model_copy(update={"screenshot_path": None})
            sanitized.append(item.model_dump())
        path.write_text(json.dumps(sanitized, indent=2), encoding="utf-8")

    def probe_backend_health(self) -> tuple[bool, str]:
        """Check backend /health endpoint without blocking the UI thread."""
        self._backend_client.set_base_url(self._settings.backend_api_url)
        return self._backend_client.check_health()

    def request_explanation(
        self,
        question: ParsedQuestion,
        *,
        provider: str | None = None,
        model: str | None = None,
        force: bool = False,
    ) -> tuple[str | None, PracticeExplanation, bool]:
        """Call backend AI explanation API or return local prototype abstention when offline.

        Returns (explanation_id, PracticeExplanation, used_backend).
        """
        self._backend_client.set_base_url(self._settings.backend_api_url)
        try:
            exp_id, explanation = self._backend_client.explain_question(
                question,
                provider=provider,
                model=model,
                force=force,
            )
            return exp_id, explanation, True
        except AuthenticationError as exc:
            if exc.details.get("status_code") == 401:
                raise
            online, _ = self.probe_backend_health()
            if online:
                raise
            logger.info("Backend offline (%s); returning local prototype notice", exc.message)
            return (
                None,
                PracticeExplanation(
                    recognized_question=question.stem,
                    explanation=(
                        "Backend API is currently offline (Local Prototype Mode). "
                        "Start the FastAPI backend and sign in under API Status to run "
                        "server-side AI explanations."
                    ),
                    confidence=0.0,
                    abstained=True,
                    abstention_reason="Backend service offline.",
                    verification_notes=["Local prototype mode (no remote AI call made)."],
                    provider_name="local-prototype",
                    model_name="offline",
                ),
                False,
            )
        except BackendConnectionError as exc:
            logger.info("Backend unavailable; returning local prototype notice: %s", exc.message)
            return (
                None,
                PracticeExplanation(
                    recognized_question=question.stem,
                    explanation=(
                        "Backend API is currently offline (Local Prototype Mode). "
                        "Start the FastAPI backend and sign in under API Status to run "
                        "server-side AI explanations."
                    ),
                    confidence=0.0,
                    abstained=True,
                    abstention_reason="Backend service offline.",
                    verification_notes=["Local prototype mode (no remote AI call made)."],
                    provider_name="local-prototype",
                    model_name="offline",
                ),
                False,
            )

    def request_verification(
        self,
        *,
        question: ParsedQuestion,
        explanation: PracticeExplanation,
        explanation_id: str | None = None,
        provider: str | None = None,
    ) -> VerificationResult:
        """Call backend verification API for an existing explanation."""
        self._backend_client.set_base_url(self._settings.backend_api_url)
        return self._backend_client.verify_explanation(
            question=question,
            explanation=explanation,
            explanation_id=explanation_id,
            provider=provider,
        )
