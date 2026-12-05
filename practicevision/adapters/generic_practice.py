"""Generic fallback practice adapter for arbitrary authorized screenshots."""

from __future__ import annotations

from practicevision.adapters.base import (
    AdapterConfidenceReport,
    AdapterMatch,
    BaseAdapter,
    OCRConfig,
    RegionOfInterest,
)
from practicevision.question_engine.schemas import ParsedQuestion


class GenericPracticeAdapter(BaseAdapter):
    """Default adapter supporting full-frame OCR without layout assumptions."""

    name = "generic_practice"
    display_name = "Generic Practice Screenshot"

    def identify_layout(
        self,
        *,
        image_width: int,
        image_height: int,
        sample_text: str = "",
    ) -> AdapterMatch:
        return AdapterMatch(
            adapter_name=self.name,
            display_name=self.display_name,
            confidence=0.5,
            matched_signals=["universal_fallback"],
        )

    def extract_question_regions(
        self,
        *,
        image_width: int,
        image_height: int,
    ) -> list[RegionOfInterest]:
        return [
            RegionOfInterest(
                name="full_frame",
                x1_ratio=0.0,
                y1_ratio=0.0,
                x2_ratio=1.0,
                y2_ratio=1.0,
            )
        ]

    def get_ocr_config(self) -> OCRConfig:
        return OCRConfig(
            preferred_engine="auto",
            language="en",
            confidence_threshold=0.75,
            enable_two_column_split=True,
        )

    def normalize_question(
        self,
        raw_text: str,
        *,
        ocr_confidence: float,
    ) -> ParsedQuestion:
        return self._default_parse(
            raw_text.strip(),
            raw_ocr_text=raw_text,
            ocr_confidence=ocr_confidence,
            threshold=self.get_ocr_config().confidence_threshold,
        )

    def report_confidence(
        self,
        *,
        layout_confidence: float,
        ocr_confidence: float,
    ) -> AdapterConfidenceReport:
        combined = round(0.25 * layout_confidence + 0.75 * ocr_confidence, 4)
        return AdapterConfidenceReport(
            adapter_name=self.name,
            layout_confidence=layout_confidence,
            ocr_confidence=ocr_confidence,
            combined_confidence=combined,
            fallback_recommended=False,
            notes="Using generic full-frame practice layout.",
        )
