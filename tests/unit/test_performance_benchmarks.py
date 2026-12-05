"""Performance and memory-budget tests for vision preprocessing and question parsing."""

from __future__ import annotations

import time
import tracemalloc
from pathlib import Path

from practicevision.question_engine.parser import parse_question_text
from practicevision.vision.preprocessing import preprocess_image
from practicevision.vision.text_detection import detect_text_regions
from tests.fixtures.ocr_fixtures import create_practice_screenshot


def test_vision_preprocessing_and_parser_latency_budget(tmp_path: Path) -> None:
    img_path = create_practice_screenshot(tmp_path / "perf.png", width=1280, height=720)

    tracemalloc.start()
    t0 = time.perf_counter()
    for _ in range(3):
        prep = preprocess_image(img_path)
        regions = detect_text_regions(prep.grayscale)
        assert len(regions) >= 1
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert elapsed_ms < 5000.0
    assert peak_bytes < 100 * 1024 * 1024

    t_parse = time.perf_counter()
    for _ in range(100):
        parsed = parse_question_text(
            "Q1. Find 20% of 250.\n(A) 40\n(B) 50\n(C) 60\n(D) 70",
            ocr_confidence=0.95,
        )
        assert parsed.is_mcq is True
    parse_ms = (time.perf_counter() - t_parse) * 1000.0
    assert parse_ms < 1000.0
