"""Unit tests for vision validation, preprocessing, reading order, and OCR pipeline."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from practicevision.core.exceptions import ImageValidationError, OCREngineError
from practicevision.vision.confidence import evaluate_confidence
from practicevision.vision.ocr_engine import (
    _SHARED_PADDLE_CLIENTS,
    OCRPipeline,
    PaddleOCREngine,
)
from practicevision.vision.preprocessing import (
    estimate_image_noise,
    preprocess_image,
    validate_image_path,
)
from practicevision.vision.reading_order import (
    OCRBlock,
    join_blocks_to_text,
    reconstruct_reading_order,
)
from practicevision.vision.text_detection import detect_column_split_x, detect_text_regions
from tests.fixtures.ocr_fixtures import StubOCREngine, create_practice_screenshot


def test_validate_image_rejects_missing_and_invalid(tmp_path: Path) -> None:
    with pytest.raises(ImageValidationError):
        validate_image_path(tmp_path / "missing.png")

    bad_ext = tmp_path / "notes.txt"
    bad_ext.write_text("hello", encoding="utf-8")
    with pytest.raises(ImageValidationError):
        validate_image_path(bad_ext)

    tiny = tmp_path / "tiny.png"
    Image.new("RGB", (10, 10), (255, 255, 255)).save(tiny)
    with pytest.raises(ImageValidationError):
        validate_image_path(tiny)


def test_preprocess_handles_dark_mode_and_rgba(tmp_path: Path) -> None:
    rgba_path = tmp_path / "rgba_dark.png"
    create_practice_screenshot(rgba_path, width=600, height=400, dark_mode=True)

    result = preprocess_image(rgba_path, target_min_width=1200)
    assert result.scale_factor == pytest.approx(2.0, abs=0.05)
    assert result.enhanced.shape[1] == 1200
    # Dark-mode screenshot should be inverted so background mean is bright
    assert float(np.mean(result.grayscale)) > 128.0


def test_detect_text_regions_and_two_column_split(tmp_path: Path) -> None:
    two_col_path = tmp_path / "two_col.png"
    create_practice_screenshot(two_col_path, width=1000, height=400, two_column=True)
    prep = preprocess_image(two_col_path, target_min_width=1000)

    split_x = detect_column_split_x(prep.grayscale)
    assert split_x is not None
    assert 350 <= split_x <= 650

    regions = detect_text_regions(prep.grayscale)
    assert len(regions) >= 2


def test_reading_order_reconstructs_columns_and_lines() -> None:
    blocks = [
        OCRBlock(text="Right Col Q1", confidence=0.95, bbox=(550, 40, 720, 70)),
        OCRBlock(text="Left Col Line 2", confidence=0.94, bbox=(40, 100, 240, 130)),
        OCRBlock(text="Left Col Line 1", confidence=0.96, bbox=(40, 40, 240, 70)),
        OCRBlock(text="(A) 42", confidence=0.92, bbox=(550, 100, 650, 130)),
    ]
    ordered = reconstruct_reading_order(blocks, image_width=1000, split_x=500)
    texts = [b.text for b in ordered]
    assert texts == ["Left Col Line 1", "Left Col Line 2", "Right Col Q1", "(A) 42"]

    joined = join_blocks_to_text(ordered)
    assert "Left Col Line 1\nLeft Col Line 2" in joined
    assert "Right Col Q1" in joined


def test_confidence_report_flags_low_confidence() -> None:
    blocks = [
        OCRBlock(text="Find x", confidence=0.60, bbox=(10, 10, 80, 30)),
        OCRBlock(text="(A) 5", confidence=0.65, bbox=(10, 40, 80, 60)),
    ]
    report = evaluate_confidence(blocks, threshold=0.75)
    assert report.requires_human_review is True
    assert report.low_confidence_count == 2
    assert report.mean_confidence < 0.75


def test_ocr_pipeline_with_stub_and_no_available_engine(tmp_path: Path) -> None:
    img_path = create_practice_screenshot(tmp_path / "sample.png")
    stub = StubOCREngine(
        [
            OCRBlock(text="Q1. What is 2 + 2?", confidence=0.96, bbox=(40, 40, 300, 70)),
            OCRBlock(text="(A) 3", confidence=0.95, bbox=(40, 90, 120, 115)),
            OCRBlock(text="(B) 4", confidence=0.97, bbox=(40, 130, 120, 155)),
        ]
    )
    pipeline = OCRPipeline(engines=[stub])
    result = pipeline.run_on_image(img_path)
    assert result.engine_name == "stub_ocr"
    assert "(B) 4" in result.full_text
    assert result.confidence.requires_human_review is False

    unavailable_pipeline = OCRPipeline(engines=[StubOCREngine([], available=False)])
    with pytest.raises(OCREngineError):
        unavailable_pipeline.run_on_image(img_path)


def test_adaptive_denoise_skips_clean_and_denoises_noisy_images(tmp_path: Path) -> None:
    clean_path = create_practice_screenshot(tmp_path / "clean.png", width=1000, height=700)
    noisy_path = tmp_path / "noisy.png"

    clean_arr = cv2.imread(str(clean_path), cv2.IMREAD_GRAYSCALE)
    assert clean_arr is not None
    assert estimate_image_noise(clean_arr) <= 6.0

    # Inject deterministic high-frequency speckle noise to exceed noise threshold
    rng = np.random.default_rng(42)
    noise = rng.integers(-45, 46, size=clean_arr.shape, dtype=np.int16)
    noisy_arr = np.clip(clean_arr.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    Image.fromarray(noisy_arr).convert("RGB").save(noisy_path)
    assert estimate_image_noise(noisy_arr) > 6.0

    clean_adaptive = preprocess_image(clean_path, denoise=True, adaptive_denoise=True)
    clean_no_denoise = preprocess_image(clean_path, denoise=False, adaptive_denoise=True)
    assert np.array_equal(clean_adaptive.enhanced, clean_no_denoise.enhanced)

    noisy_adaptive = preprocess_image(noisy_path, denoise=True, adaptive_denoise=True)
    noisy_no_denoise = preprocess_image(noisy_path, denoise=False, adaptive_denoise=True)
    assert not np.array_equal(noisy_adaptive.enhanced, noisy_no_denoise.enhanced)


def test_paddle_engine_reuses_shared_client_across_instances(monkeypatch) -> None:
    init_calls = 0

    class _FakePaddleClient:
        def predict(self, bgr: np.ndarray) -> list[dict[str, object]]:
            return [
                {
                    "rec_texts": ["Q1. Sample question"],
                    "rec_scores": [0.95],
                    "dt_polys": [[[10, 10], [200, 10], [200, 35], [10, 35]]],
                }
            ]

    class _FakePaddleOCR:
        def __init__(self, **kwargs: object) -> None:
            nonlocal init_calls
            init_calls += 1
            self.kwargs = kwargs

        def predict(self, bgr: np.ndarray) -> list[dict[str, object]]:
            return _FakePaddleClient().predict(bgr)

    fake_module = types.ModuleType("paddleocr")
    fake_module.PaddleOCR = _FakePaddleOCR  # type: ignore[attr-defined]

    saved_clients = dict(_SHARED_PADDLE_CLIENTS)
    _SHARED_PADDLE_CLIENTS.clear()
    try:
        monkeypatch.setitem(sys.modules, "paddleocr", fake_module)
        engine_a = PaddleOCREngine()
        engine_b = PaddleOCREngine()
        sample_img = np.full((80, 240, 3), 255, dtype=np.uint8)

        blocks_a = engine_a.extract(sample_img)
        blocks_b = engine_b.extract(sample_img)

        assert init_calls == 1
        assert len(blocks_a) == 1 and blocks_a[0].text == "Q1. Sample question"
        assert len(blocks_b) == 1 and blocks_b[0].text == "Q1. Sample question"
    finally:
        _SHARED_PADDLE_CLIENTS.clear()
        _SHARED_PADDLE_CLIENTS.update(saved_clients)


def test_ocr_pipeline_crop_boxes_offsets_coordinates(tmp_path: Path) -> None:
    img_path = create_practice_screenshot(tmp_path / "crop_sample.png", width=1000, height=700)
    captured_shapes: list[tuple[int, ...]] = []

    class _ShapeCapturingStub(StubOCREngine):
        def extract(self, image: np.ndarray, *, lang: str = "en") -> list[OCRBlock]:
            captured_shapes.append(image.shape)
            return super().extract(image, lang=lang)

    stub = _ShapeCapturingStub(
        [OCRBlock(text="(A) 60 km/h", confidence=0.94, bbox=(10, 15, 140, 40))]
    )
    pipeline = OCRPipeline(engines=[stub])
    result = pipeline.run_on_image(img_path, crop_boxes=[(100, 120, 400, 260)])

    assert captured_shapes == [(140, 300)]
    assert result.blocks[0].bbox == (110, 135, 240, 160)
    assert "(A) 60 km/h" in result.full_text
