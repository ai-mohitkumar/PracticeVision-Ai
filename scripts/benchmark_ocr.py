"""Phase 3 live OCR benchmark across 6 synthetic practice screenshot categories."""

from __future__ import annotations

import sys
import tempfile
import time
import tracemalloc
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw, ImageFont

from practicevision.question_engine.parser import parse_question_text
from practicevision.vision.ocr_engine import OCRPipeline


def _load_font(size: int = 24) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    for candidate in (
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\consola.ttf",
    ):
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size=size)
    return ImageFont.load_default()


def _render_lines(
    dest: Path,
    lines: list[tuple[tuple[int, int], str]],
    *,
    size: tuple[int, int] = (1100, 620),
    bg: tuple[int, int, int] = (255, 255, 255),
    fg: tuple[int, int, int] = (20, 20, 20),
    font_size: int = 24,
) -> Path:
    img = Image.new("RGB", size, bg)
    draw = ImageDraw.Draw(img)
    font = _load_font(font_size)
    for pos, text in lines:
        draw.text(pos, text, fill=fg, font=font)
    img.save(dest)
    return dest


def main() -> int:
    pipeline = OCRPipeline()
    engines = pipeline.available_engines()
    print(f"Available OCR engines: {engines}")
    if not engines:
        print("ERROR: No live OCR engine available in environment.")
        return 1

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        cases = [
            (
                "printed_text",
                _render_lines(
                    tmp_dir / "printed.png",
                    [
                        ((40, 40), "Practice Passage: Renewable solar power capacity"),
                        ((40, 85), "expanded significantly across industrial grids."),
                    ],
                ),
                "Practice Passage: Renewable solar power capacity expanded significantly across industrial grids.",
                0,
            ),
            (
                "mcq",
                _render_lines(
                    tmp_dir / "mcq.png",
                    [
                        ((40, 40), "Q1. A train travels 120 km in 2 hours. Find its speed."),
                        ((40, 100), "(A) 40 km/h"),
                        ((40, 145), "(B) 50 km/h"),
                        ((40, 190), "(C) 60 km/h"),
                        ((40, 235), "(D) 70 km/h"),
                    ],
                ),
                "Q1. A train travels 120 km in 2 hours. Find its speed.\n(A) 40 km/h\n(B) 50 km/h\n(C) 60 km/h\n(D) 70 km/h",
                4,
            ),
            (
                "math_expression",
                _render_lines(
                    tmp_dir / "math.png",
                    [
                        ((40, 40), "Q2. Solve 2x + 5 = 17 and compute 25% of 480."),
                        ((40, 100), "(A) x = 6, 120"),
                        ((40, 145), "(B) x = 5, 100"),
                    ],
                ),
                "Q2. Solve 2x + 5 = 17 and compute 25% of 480.\n(A) x = 6, 120\n(B) x = 5, 100",
                2,
            ),
            (
                "multicolumn",
                _render_lines(
                    tmp_dir / "multicolumn.png",
                    [
                        ((40, 40), "Passage: Cloud nodes scale"),
                        ((40, 85), "automatically under load."),
                        ((600, 40), "Q3. What does scaling mean?"),
                        ((600, 95), "(A) Static hardware"),
                        ((600, 140), "(B) Elastic capacity"),
                    ],
                    size=(1200, 500),
                ),
                "Passage: Cloud nodes scale automatically under load.\nQ3. What does scaling mean?\n(A) Static hardware\n(B) Elastic capacity",
                2,
            ),
            (
                "dark_background",
                _render_lines(
                    tmp_dir / "dark.png",
                    [
                        ((40, 40), "Q4. Choose the synonym of LUCID."),
                        ((40, 100), "(A) Clear"),
                        ((40, 145), "(B) Vague"),
                    ],
                    bg=(22, 26, 34),
                    fg=(236, 240, 245),
                ),
                "Q4. Choose the synonym of LUCID.\n(A) Clear\n(B) Vague",
                2,
            ),
            (
                "low_resolution",
                _render_lines(
                    tmp_dir / "lowres.png",
                    [
                        ((20, 20), "Q5. Find the average of 10 and 30."),
                        ((20, 70), "(A) 15"),
                        ((20, 110), "(B) 20"),
                    ],
                    size=(520, 260),
                    font_size=18,
                ),
                "Q5. Find the average of 10 and 30.\n(A) 15\n(B) 20",
                2,
            ),
        ]

        # Measure cold initialization separately from steady-state inference
        from practicevision.vision.ocr_engine import PaddleOCREngine

        t_init = time.perf_counter()
        PaddleOCREngine()._get_client("en")
        init_ms = (time.perf_counter() - t_init) * 1000.0
        print(f"Cold model init: {init_ms:.1f} ms")

        latencies_ms: list[float] = []
        for pass_idx in range(2):
            for name, img_path, expected_text, expected_opts in cases:
                tracemalloc.start()
                t0 = time.perf_counter()
                res = pipeline.run_on_image(img_path)
                parsed = parse_question_text(
                    res.full_text,
                    raw_ocr_text=res.full_text,
                    ocr_confidence=res.confidence.mean_confidence,
                )
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                _, peak_bytes = tracemalloc.get_traced_memory()
                tracemalloc.stop()
                latencies_ms.append(elapsed_ms)

                if pass_idx == 1:
                    norm_exp = " ".join(expected_text.split())
                    norm_got = " ".join(res.full_text.split())
                    char_acc = SequenceMatcher(None, norm_exp, norm_got).ratio()
                    opt_acc = (
                        min(1.0, len(parsed.options) / expected_opts) if expected_opts > 0 else 1.0
                    )
                    stem_ok = bool(parsed.stem.strip())
                    print(
                        f"{name:16s} | engine={res.engine_name} | char_acc={char_acc:.2%} | "
                        f"stem_ok={stem_ok} | opt_acc={opt_acc:.0%} "
                        f"({len(parsed.options)}/{expected_opts}) | "
                        f"conf={res.confidence.mean_confidence:.2f} | latency_ms={elapsed_ms:.1f} | "
                        f"peak_mb={peak_bytes / (1024 * 1024):.2f}"
                    )

        # Region-based OCR benchmark on MCQ
        t_crop = time.perf_counter()
        crop_res = pipeline.run_on_image(cases[1][1], crop_boxes=[(20, 20, 750, 320)])
        crop_ms = (time.perf_counter() - t_crop) * 1000.0

        sorted_lat = sorted(latencies_ms)
        median_ms = sorted_lat[len(sorted_lat) // 2]
        p95_idx = min(len(sorted_lat) - 1, int(0.95 * len(sorted_lat)))
        p95_ms = sorted_lat[p95_idx]
        print(
            f"Summary (n={len(latencies_ms)} synthetic runs): "
            f"median_ms={median_ms:.1f} | p95_ms={p95_ms:.1f} | "
            f"region_crop_ms={crop_ms:.1f} (blocks={len(crop_res.blocks)})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
