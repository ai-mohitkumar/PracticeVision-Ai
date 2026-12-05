"""OCR engine abstraction supporting PaddleOCR and optional Tesseract fallback."""

from __future__ import annotations

import importlib.util
import os
import shutil
import tempfile
import threading
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from pydantic import BaseModel, Field

from practicevision.core.exceptions import OCREngineError
from practicevision.core.logging import get_logger
from practicevision.vision.confidence import ConfidenceReport, evaluate_confidence
from practicevision.vision.preprocessing import PreprocessedImage, preprocess_image
from practicevision.vision.reading_order import (
    OCRBlock,
    join_blocks_to_text,
    reconstruct_reading_order,
)
from practicevision.vision.text_detection import detect_column_split_x

logger = get_logger("vision.ocr_engine")


class OCRPipelineResult(BaseModel):
    """Complete output of an OCR pipeline run on a practice screenshot."""

    engine_name: str
    full_text: str
    blocks: list[OCRBlock] = Field(default_factory=list)
    confidence: ConfidenceReport
    image_width: int = Field(ge=0)
    image_height: int = Field(ge=0)
    scale_factor: float = Field(default=1.0, gt=0.0)
    warnings: list[str] = Field(default_factory=list)


class BaseOCREngine(ABC):
    """Abstract OCR backend interface for dependency injection and testing."""

    name: str

    @abstractmethod
    def is_available(self) -> bool:
        """Return True when the underlying OCR runtime is ready."""

    @abstractmethod
    def extract(self, image: np.ndarray, *, lang: str = "en") -> list[OCRBlock]:
        """Extract raw OCR blocks from a preprocessed image array."""


_SHARED_PADDLE_CLIENTS: dict[tuple[str, bool, str], Any] = {}
_PADDLE_LOCK = threading.Lock()


class PaddleOCREngine(BaseOCREngine):
    """Primary OCR engine backed by PaddleOCR with shared singleton model reuse."""

    name = "paddleocr"

    def __init__(
        self,
        *,
        use_angle_cls: bool = False,
        lang: str = "en",
        ocr_version: str = "PP-OCRv4",
    ) -> None:
        self._use_angle_cls = use_angle_cls
        self._default_lang = lang
        self._ocr_version = ocr_version

    def is_available(self) -> bool:
        return (
            importlib.util.find_spec("paddleocr") is not None
            and importlib.util.find_spec("paddle") is not None
        )

    def _get_client(self, lang: str) -> Any:
        cache_key = (lang, self._use_angle_cls, self._ocr_version)
        with _PADDLE_LOCK:
            if cache_key in _SHARED_PADDLE_CLIENTS:
                return _SHARED_PADDLE_CLIENTS[cache_key]

            if "PADDLE_PDX_CACHE_HOME" not in os.environ:
                default_cache = Path.home() / ".paddlex"
                try:
                    default_cache.mkdir(parents=True, exist_ok=True)
                    has_models = (default_cache / "official_models").exists()
                except OSError:
                    fallback_cache = Path(tempfile.gettempdir()) / "practicevision_paddlex"
                    fallback_cache.mkdir(parents=True, exist_ok=True)
                    os.environ["PADDLE_PDX_CACHE_HOME"] = str(fallback_cache)
                    has_models = (fallback_cache / "official_models").exists()
            else:
                cache_root = Path(os.environ["PADDLE_PDX_CACHE_HOME"])
                try:
                    has_models = (cache_root / "official_models").exists()
                except OSError:
                    has_models = False

            if has_models:
                os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")

            try:
                from paddleocr import PaddleOCR
            except ImportError as exc:
                raise OCREngineError(
                    "PaddleOCR is not installed. Install `paddleocr` and `paddlepaddle`."
                ) from exc
            try:
                # PaddleOCR 2.x constructor
                client = PaddleOCR(
                    use_angle_cls=self._use_angle_cls,
                    lang=lang,
                    show_log=False,
                )
            except (TypeError, ValueError):
                # PaddleOCR 3.x constructor: mobile PP-OCRv4 + disabled orientation/unwarping/MKLDNN
                client = PaddleOCR(
                    use_doc_orientation_classify=False,
                    use_doc_unwarping=False,
                    use_textline_orientation=self._use_angle_cls,
                    enable_mkldnn=False,
                    ocr_version=self._ocr_version,
                    lang=lang,
                )
            _SHARED_PADDLE_CLIENTS[cache_key] = client
            return client

    def extract(self, image: np.ndarray, *, lang: str = "en") -> list[OCRBlock]:
        client = self._get_client(lang or self._default_lang)
        bgr = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR) if image.ndim == 2 else image
        try:
            if hasattr(client, "predict"):
                raw_result = client.predict(bgr)
            else:
                raw_result = client.ocr(bgr, cls=self._use_angle_cls)
        except Exception as exc:
            raise OCREngineError(f"PaddleOCR inference failed: {exc}") from exc

        blocks: list[OCRBlock] = []
        if not raw_result:
            return blocks

        # PaddleOCR 3.x returns dict-like result objects (rec_texts / rec_scores / dt_polys)
        first = raw_result[0] if isinstance(raw_result, list) else raw_result
        if isinstance(first, dict) or (hasattr(first, "get") and "rec_texts" in first):
            for page in raw_result if isinstance(raw_result, list) else [raw_result]:
                texts = page.get("rec_texts") or []
                scores = page.get("rec_scores") or []
                polys = page.get("dt_polys") or page.get("rec_polys") or []
                for text_val, conf_val, poly in zip(texts, scores, polys, strict=False):
                    text = str(text_val).strip()
                    if not text:
                        continue
                    xs = [int(round(pt[0])) for pt in poly]
                    ys = [int(round(pt[1])) for pt in poly]
                    blocks.append(
                        OCRBlock(
                            text=text,
                            confidence=max(0.0, min(1.0, float(conf_val))),
                            bbox=(min(xs), min(ys), max(xs), max(ys)),
                        )
                    )
            return blocks

        # PaddleOCR 2.x returns nested list [[polygon, (text, confidence)], ...]
        lines = first if isinstance(first, list) else raw_result
        for entry in lines or []:
            if not entry or len(entry) < 2:
                continue
            polygon, text_info = entry[0], entry[1]
            if not text_info or len(text_info) < 2:
                continue
            text = str(text_info[0]).strip()
            conf = float(text_info[1])
            if not text:
                continue
            xs = [int(round(pt[0])) for pt in polygon]
            ys = [int(round(pt[1])) for pt in polygon]
            blocks.append(
                OCRBlock(
                    text=text,
                    confidence=max(0.0, min(1.0, conf)),
                    bbox=(min(xs), min(ys), max(xs), max(ys)),
                )
            )
        return blocks


class TesseractOCREngine(BaseOCREngine):
    """Optional fallback OCR engine backed by pytesseract + Tesseract binary."""

    name = "tesseract"

    def __init__(self, *, tesseract_cmd: str = "") -> None:
        self._tesseract_cmd = tesseract_cmd.strip()

    def _configure_cmd(self) -> Any:
        try:
            import pytesseract
        except ImportError as exc:
            raise OCREngineError(
                "pytesseract is not installed. Install `pytesseract` and Tesseract OCR."
            ) from exc

        if self._tesseract_cmd:
            pytesseract.pytesseract.tesseract_cmd = self._tesseract_cmd
        return pytesseract

    def is_available(self) -> bool:
        try:
            pytesseract = self._configure_cmd()
        except OCREngineError:
            return False

        cmd = pytesseract.pytesseract.tesseract_cmd
        if self._tesseract_cmd:
            return Path(self._tesseract_cmd).exists()
        if shutil.which(cmd):
            return True
        common_win_path = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
        if common_win_path.exists():
            pytesseract.pytesseract.tesseract_cmd = str(common_win_path)
            return True
        return False

    def extract(self, image: np.ndarray, *, lang: str = "en") -> list[OCRBlock]:
        pytesseract = self._configure_cmd()
        tess_lang = "eng" if lang == "en" else lang
        try:
            data = pytesseract.image_to_data(
                image,
                lang=tess_lang,
                config="--psm 6",
                output_type=pytesseract.Output.DICT,
            )
        except Exception as exc:
            raise OCREngineError(f"Tesseract OCR failed: {exc}") from exc

        blocks: list[OCRBlock] = []
        count = len(data.get("text", []))
        for idx in range(count):
            text = str(data["text"][idx]).strip()
            raw_conf = float(data["conf"][idx])
            if not text or raw_conf < 0:
                continue
            x = int(data["left"][idx])
            y = int(data["top"][idx])
            w = max(1, int(data["width"][idx]))
            h = max(1, int(data["height"][idx]))
            blocks.append(
                OCRBlock(
                    text=text,
                    confidence=max(0.0, min(1.0, raw_conf / 100.0)),
                    bbox=(x, y, x + w, y + h),
                )
            )
        return blocks


class OCRPipeline:
    """Coordinates preprocessing, OCR engine fallback, reading order, and confidence."""

    def __init__(
        self,
        *,
        engines: list[BaseOCREngine] | None = None,
        confidence_threshold: float = 0.75,
        max_upload_bytes: int = 10 * 1024 * 1024,
    ) -> None:
        self._engines = engines or [PaddleOCREngine(), TesseractOCREngine()]
        self._confidence_threshold = confidence_threshold
        self._max_upload_bytes = max_upload_bytes

    def available_engines(self) -> list[str]:
        """Return names of currently available OCR engines."""
        return [engine.name for engine in self._engines if engine.is_available()]

    def _select_engine(self, preferred: str = "auto") -> BaseOCREngine:
        if preferred != "auto":
            for engine in self._engines:
                if engine.name == preferred and engine.is_available():
                    return engine
        for engine in self._engines:
            if engine.is_available():
                return engine
        raise OCREngineError(
            "No OCR engine is available. Install `paddleocr` + `paddlepaddle`, "
            "or install Tesseract OCR with `pytesseract`.",
            details={"configured_engines": [e.name for e in self._engines]},
        )

    def run_on_image(
        self,
        image_path: Path | str,
        *,
        preferred_engine: str = "auto",
        lang: str = "en",
        crop_boxes: list[tuple[int, int, int, int]] | None = None,
    ) -> OCRPipelineResult:
        """Validate, preprocess, run OCR, reconstruct reading order, and score confidence."""
        preprocessed: PreprocessedImage = preprocess_image(
            image_path,
            max_bytes=self._max_upload_bytes,
        )
        engine = self._select_engine(preferred=preferred_engine)
        logger.info(
            "Running OCR using engine=%s on %s", engine.name, preprocessed.metadata.path.name
        )

        warnings: list[str] = []
        raw_blocks: list[OCRBlock] = []
        img_h, img_w = preprocessed.enhanced.shape[:2]

        if crop_boxes:
            for x1, y1, x2, y2 in crop_boxes:
                sx1 = max(0, int(round(x1 * preprocessed.scale_factor)))
                sy1 = max(0, int(round(y1 * preprocessed.scale_factor)))
                sx2 = min(img_w, int(round(x2 * preprocessed.scale_factor)))
                sy2 = min(img_h, int(round(y2 * preprocessed.scale_factor)))
                if sx2 <= sx1 or sy2 <= sy1:
                    continue
                crop = preprocessed.enhanced[sy1:sy2, sx1:sx2]
                crop_blocks = engine.extract(crop, lang=lang)
                for blk in crop_blocks:
                    bx1, by1, bx2, by2 = blk.bbox
                    raw_blocks.append(
                        blk.model_copy(
                            update={"bbox": (bx1 + sx1, by1 + sy1, bx2 + sx1, by2 + sy1)}
                        )
                    )
        else:
            raw_blocks = engine.extract(preprocessed.enhanced, lang=lang)

        split_x = detect_column_split_x(preprocessed.grayscale)
        ordered_blocks = reconstruct_reading_order(
            raw_blocks,
            image_width=img_w,
            split_x=split_x,
        )
        full_text = join_blocks_to_text(ordered_blocks)
        confidence = evaluate_confidence(ordered_blocks, threshold=self._confidence_threshold)
        if confidence.requires_human_review and confidence.reason:
            warnings.append(confidence.reason)

        return OCRPipelineResult(
            engine_name=engine.name,
            full_text=full_text,
            blocks=ordered_blocks,
            confidence=confidence,
            image_width=preprocessed.metadata.width,
            image_height=preprocessed.metadata.height,
            scale_factor=preprocessed.scale_factor,
            warnings=warnings,
        )
