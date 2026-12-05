"""Phase 9 real-environment validation script (never logs or exposes API keys)."""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw

from practicevision.ai.explanation import ExplanationService
from practicevision.ai.factory import build_provider_registry
from practicevision.core.config import AppSettings
from practicevision.question_engine.parser import parse_question_text
from practicevision.vision.ocr_engine import OCRPipeline
from practicevision.vision.preprocessing import preprocess_image
from practicevision.vision.text_detection import detect_text_regions


def _build_sample_image(path: Path) -> Path:
    img = Image.new("RGB", (1200, 700), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text(
        (60, 60), "Q1. A car travels 150 km in 3 hours. What is its speed?", fill=(15, 15, 15)
    )
    draw.text((60, 120), "(A) 40 km/h", fill=(15, 15, 15))
    draw.text((60, 160), "(B) 50 km/h", fill=(15, 15, 15))
    draw.text((60, 200), "(C) 60 km/h", fill=(15, 15, 15))
    draw.text((60, 240), "(D) 75 km/h", fill=(15, 15, 15))
    img.save(path)
    return path


async def main() -> None:
    settings = AppSettings()
    pipeline = OCRPipeline(
        confidence_threshold=settings.ocr_confidence_threshold,
        max_upload_bytes=settings.max_upload_bytes,
    )
    print("Available local OCR engines:", pipeline.available_engines())

    with tempfile.TemporaryDirectory() as tmp:
        sample_img = _build_sample_image(Path(tmp) / "sample_q1.png")
        tracemalloc.start()
        t0 = time.perf_counter()
        prep = preprocess_image(sample_img)
        regions = detect_text_regions(prep.grayscale)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        print(
            f"Vision preprocess+detect: latency_ms={elapsed_ms}, "
            f"peak_memory_mb={peak_bytes / (1024 * 1024):.2f}, regions={len(regions)}"
        )

        if pipeline.available_engines():
            t_ocr = time.perf_counter()
            ocr_res = pipeline.run_on_image(sample_img)
            print(
                f"Live OCR ({ocr_res.engine_name}): latency_ms={(time.perf_counter() - t_ocr) * 1000:.1f}, "
                f"mean_conf={ocr_res.confidence.mean_confidence:.2f}"
            )
        else:
            print("Live OCR skipped: no OCR backend installed in environment.")

    registry = build_provider_registry(settings)
    print("Configured AI providers:", registry.configured_providers())
    print(
        "Credential flags (boolean only):",
        {
            "NVIDIA_API_KEY": bool(settings.nvidia_api_key),
            "OPENAI_API_KEY": bool(settings.openai_api_key),
            "GEMINI_API_KEY": bool(settings.gemini_api_key or os.environ.get("GEMINI_API_KEY")),
            "HUGGINGFACE_API_KEY": bool(settings.huggingface_api_key),
        },
    )

    sample_q = parse_question_text(
        "Q1. A car travels 150 km in 3 hours. What is its speed.\n(A) 40 km/h\n(B) 50 km/h"
    )
    svc = ExplanationService(registry)
    for name in registry.configured_providers():
        try:
            t1 = time.perf_counter()
            exp = await svc.explain(sample_q, provider_name=name)
            print(
                f"Provider={name}: ok=True latency_ms={(time.perf_counter() - t1) * 1000:.1f} "
                f"answer={exp.final_answer} cost_usd={exp.usage.estimated_cost_usd if exp.usage else 0.0}"
            )
        except Exception as exc:
            print(f"Provider={name}: ok=False error={type(exc).__name__}: {exc}")


if __name__ == "__main__":
    asyncio.run(main())
