"""Abstract base adapter and configurable layout template models."""

from __future__ import annotations

from abc import ABC, abstractmethod

from pydantic import BaseModel, Field

from practicevision.question_engine.parser import parse_question_text
from practicevision.question_engine.schemas import ParsedQuestion


class RegionOfInterest(BaseModel):
    """Normalized [0..1] or pixel region within an authorized practice screenshot."""

    name: str
    x1_ratio: float = Field(ge=0.0, le=1.0)
    y1_ratio: float = Field(ge=0.0, le=1.0)
    x2_ratio: float = Field(ge=0.0, le=1.0)
    y2_ratio: float = Field(ge=0.0, le=1.0)

    def to_pixel_box(self, width: int, height: int) -> tuple[int, int, int, int]:
        """Convert normalized ratios into pixel (x1, y1, x2, y2) bounds."""
        return (
            int(round(self.x1_ratio * width)),
            int(round(self.y1_ratio * height)),
            int(round(self.x2_ratio * width)),
            int(round(self.y2_ratio * height)),
        )


class OCRConfig(BaseModel):
    """Adapter-specific OCR tuning parameters."""

    preferred_engine: str = "auto"
    language: str = "en"
    confidence_threshold: float = Field(default=0.75, ge=0.0, le=1.0)
    enable_two_column_split: bool = True


class AdapterMatch(BaseModel):
    """Result of evaluating whether an adapter matches a practice screenshot."""

    adapter_name: str
    display_name: str
    confidence: float = Field(ge=0.0, le=1.0)
    matched_signals: list[str] = Field(default_factory=list)


class AdapterConfidenceReport(BaseModel):
    """Combined adapter layout + OCR confidence report."""

    adapter_name: str
    layout_confidence: float = Field(ge=0.0, le=1.0)
    ocr_confidence: float = Field(ge=0.0, le=1.0)
    combined_confidence: float = Field(ge=0.0, le=1.0)
    fallback_recommended: bool = False
    notes: str = ""


class LayoutTemplate(BaseModel):
    """Configurable template describing non-binding layout hints for an adapter."""

    name: str
    display_name: str
    header_keywords: list[str] = Field(default_factory=list)
    regions: list[RegionOfInterest] = Field(default_factory=list)
    noise_line_patterns: list[str] = Field(default_factory=list)


class BaseAdapter(ABC):
    """Abstract interface for authorized practice assessment layout adapters."""

    name: str
    display_name: str

    @abstractmethod
    def identify_layout(
        self,
        *,
        image_width: int,
        image_height: int,
        sample_text: str = "",
    ) -> AdapterMatch:
        """Identify how strongly this adapter matches the screenshot layout."""

    @abstractmethod
    def extract_question_regions(
        self,
        *,
        image_width: int,
        image_height: int,
    ) -> list[RegionOfInterest]:
        """Return candidate question regions; falls back safely when layouts shift."""

    @abstractmethod
    def get_ocr_config(self) -> OCRConfig:
        """Return OCR configuration tailored to this assessment layout."""

    @abstractmethod
    def normalize_question(
        self,
        raw_text: str,
        *,
        ocr_confidence: float,
    ) -> ParsedQuestion:
        """Strip known practice UI chrome and parse text into a ParsedQuestion."""

    @abstractmethod
    def report_confidence(
        self,
        *,
        layout_confidence: float,
        ocr_confidence: float,
    ) -> AdapterConfidenceReport:
        """Report combined layout/OCR confidence and whether generic fallback is advised."""

    def _strip_noise_lines(self, text: str, patterns: list[str]) -> str:
        if not patterns:
            return text
        import re

        compiled = [re.compile(pat, re.IGNORECASE) for pat in patterns]
        kept = [
            line
            for line in text.splitlines()
            if not any(pat.search(line.strip()) for pat in compiled)
        ]
        return "\n".join(kept).strip()

    def _default_parse(
        self,
        cleaned_text: str,
        *,
        raw_ocr_text: str,
        ocr_confidence: float,
        threshold: float,
    ) -> ParsedQuestion:
        return parse_question_text(
            cleaned_text,
            raw_ocr_text=raw_ocr_text,
            ocr_confidence=ocr_confidence,
            adapter_name=self.name,
            confidence_threshold=threshold,
        )
