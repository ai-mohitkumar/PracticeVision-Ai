"""Template-based adapter for AMCAT authorized practice mock screenshots."""

from __future__ import annotations

from practicevision.adapters.base import (
    AdapterConfidenceReport,
    AdapterMatch,
    BaseAdapter,
    LayoutTemplate,
    OCRConfig,
    RegionOfInterest,
)
from practicevision.question_engine.schemas import ParsedQuestion

DEFAULT_AMCAT_TEMPLATE = LayoutTemplate(
    name="amcat_practice",
    display_name="AMCAT Practice Mock",
    header_keywords=["amcat", "aspiring minds", "next question", "answered", "not visited"],
    regions=[
        RegionOfInterest(
            name="main_question_area",
            x1_ratio=0.04,
            y1_ratio=0.12,
            x2_ratio=0.82,
            y2_ratio=0.88,
        )
    ],
    noise_line_patterns=[
        r"^(?:next\s+question|previous\s+question|reset|finish\s+test)$",
        r"^(?:remaining\s+time|question\s+\d+\s+of\s+\d+)$",
    ],
)


class AMCATPracticeAdapter(BaseAdapter):
    """Adapter for user-provided AMCAT practice mock screenshots."""

    name = "amcat_practice"
    display_name = "AMCAT Practice Mock"

    def __init__(self, template: LayoutTemplate | None = None) -> None:
        self._template = template or DEFAULT_AMCAT_TEMPLATE

    def identify_layout(
        self,
        *,
        image_width: int,
        image_height: int,
        sample_text: str = "",
    ) -> AdapterMatch:
        lower = sample_text.lower()
        signals = [kw for kw in self._template.header_keywords if kw in lower]
        confidence = min(0.95, 0.35 + 0.2 * len(signals)) if signals else 0.15
        return AdapterMatch(
            adapter_name=self.name,
            display_name=self.display_name,
            confidence=confidence,
            matched_signals=signals,
        )

    def extract_question_regions(
        self,
        *,
        image_width: int,
        image_height: int,
    ) -> list[RegionOfInterest]:
        if image_width < 900:
            return [
                RegionOfInterest(
                    name="cropped_fallback",
                    x1_ratio=0.0,
                    y1_ratio=0.0,
                    x2_ratio=1.0,
                    y2_ratio=1.0,
                )
            ]
        return list(self._template.regions)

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
        cleaned = self._strip_noise_lines(raw_text, self._template.noise_line_patterns)
        return self._default_parse(
            cleaned or raw_text,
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
        combined = round(0.3 * layout_confidence + 0.7 * ocr_confidence, 4)
        fallback = layout_confidence < 0.45
        return AdapterConfidenceReport(
            adapter_name=self.name,
            layout_confidence=layout_confidence,
            ocr_confidence=ocr_confidence,
            combined_confidence=combined,
            fallback_recommended=fallback,
            notes=(
                "Layout signals weak; generic full-frame fallback recommended."
                if fallback
                else "Matched AMCAT practice layout template."
            ),
        )
