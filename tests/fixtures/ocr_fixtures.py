"""Realistic synthetic screenshot and OCR fixtures for automated tests."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from practicevision.vision.ocr_engine import BaseOCREngine
from practicevision.vision.reading_order import OCRBlock


def create_practice_screenshot(
    dest: Path,
    *,
    width: int = 1000,
    height: int = 620,
    dark_mode: bool = False,
    two_column: bool = False,
) -> Path:
    """Create a synthetic practice assessment screenshot image for tests."""
    bg = (24, 28, 36) if dark_mode else (255, 255, 255)
    fg = (235, 240, 245) if dark_mode else (20, 20, 20)
    img = Image.new("RGB", (width, height), bg)
    draw = ImageDraw.Draw(img)

    if two_column:
        draw.text((40, 40), "Passage: Cloud services scale dynamically.", fill=fg)
        draw.text((40, 90), "Line two of left column.", fill=fg)
        draw.text((560, 40), "Q1. What does elasticity mean?", fill=fg)
        draw.text((560, 90), "(A) Fixed capacity", fill=fg)
        draw.text((560, 130), "(B) Auto scaling", fill=fg)
    else:
        draw.text((40, 40), "Hitbullseye Mock Test | Save & Next", fill=fg)
        draw.text((40, 100), "Q1. A train travels 120 km in 2 hours. Find its speed.", fill=fg)
        draw.text((40, 160), "(A) 40 km/h", fill=fg)
        draw.text((40, 200), "(B) 50 km/h", fill=fg)
        draw.text((40, 240), "(C) 60 km/h", fill=fg)
        draw.text((40, 280), "(D) 70 km/h", fill=fg)

    img.save(dest)
    return dest


class StubOCREngine(BaseOCREngine):
    """Deterministic OCR engine fixture returning preconfigured OCR blocks."""

    name = "stub_ocr"

    def __init__(self, blocks: list[OCRBlock], *, available: bool = True) -> None:
        self._blocks = blocks
        self._available = available

    def is_available(self) -> bool:
        return self._available

    def extract(self, image: np.ndarray, *, lang: str = "en") -> list[OCRBlock]:
        return list(self._blocks)
