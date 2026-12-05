"""Unit tests for assessment layout adapters and registry fallback."""

from __future__ import annotations

from practicevision.adapters.amcat_practice import AMCATPracticeAdapter
from practicevision.adapters.cocubes_practice import CoCubesPracticeAdapter
from practicevision.adapters.generic_practice import GenericPracticeAdapter
from practicevision.adapters.hitbullseye_practice import HitbullseyePracticeAdapter
from practicevision.adapters.registry import AdapterRegistry


def test_registry_auto_detects_hitbullseye_and_falls_back_to_generic() -> None:
    registry = AdapterRegistry()

    adapter, match = registry.detect_best(
        image_width=1366,
        image_height=768,
        sample_text="Hitbullseye Mock Test\nQuestion Palette\nQ1. Find profit %.\n(A) 10%\n(B) 20%",
    )
    assert adapter.name == "hitbullseye_practice"
    assert match.confidence >= 0.55

    fallback_adapter, fallback_match = registry.detect_best(
        image_width=1024,
        image_height=768,
        sample_text="Q5. What is the synonym of candid?\n(A) Frank\n(B) Shy",
    )
    assert fallback_adapter.name == "generic_practice"
    assert fallback_match.confidence == 0.5


def test_adapters_strip_ui_chrome_and_handle_narrow_crops() -> None:
    hb = HitbullseyePracticeAdapter()
    narrow_regions = hb.extract_question_regions(image_width=640, image_height=480)
    assert len(narrow_regions) == 1
    assert narrow_regions[0].x2_ratio == 1.0

    parsed = hb.normalize_question(
        "Question Palette\nSave & Next\nQ3. Find average of 10 and 20.\n(A) 15\n(B) 25",
        ocr_confidence=0.92,
    )
    assert "Save & Next" not in parsed.stem
    assert parsed.question_number == "3"
    assert len(parsed.options) == 2

    amcat = AMCATPracticeAdapter()
    assert (
        amcat.identify_layout(
            image_width=1280, image_height=720, sample_text="AMCAT Assessment"
        ).confidence
        > 0.5
    )

    cocubes = CoCubesPracticeAdapter()
    assert (
        cocubes.identify_layout(
            image_width=1280, image_height=720, sample_text="CoCubes Compile & Run"
        ).confidence
        > 0.5
    )

    generic = GenericPracticeAdapter()
    rep = generic.report_confidence(layout_confidence=0.5, ocr_confidence=0.9)
    assert rep.fallback_recommended is False
