"""Text region and column detection using OpenCV morphological analysis."""

from __future__ import annotations

import cv2
import numpy as np
from pydantic import BaseModel, Field


class DetectedRegion(BaseModel):
    """Bounding box for a candidate text block or column."""

    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    column_index: int = Field(default=0, ge=0)
    area: int = Field(default=0, ge=0)

    @property
    def x2(self) -> int:
        return self.x + self.width

    @property
    def y2(self) -> int:
        return self.y + self.height


def detect_column_split_x(gray_image: np.ndarray) -> int | None:
    """Detect whether an image has a strong two-column vertical whitespace gutter."""
    height, width = gray_image.shape[:2]
    if width < 600:
        return None

    _, binary = cv2.threshold(gray_image, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    col_sums = np.sum(binary > 0, axis=0)

    start_x = int(width * 0.35)
    end_x = int(width * 0.65)
    center_profile = col_sums[start_x:end_x]
    if center_profile.size == 0:
        return None

    # A gutter is a contiguous band of at least 18px with near-zero foreground pixels
    gutter_mask = center_profile <= max(2, int(height * 0.005))
    run_start: int | None = None
    best_run: tuple[int, int] | None = None

    for idx, is_empty in enumerate(gutter_mask):
        if is_empty and run_start is None:
            run_start = idx
        elif not is_empty and run_start is not None:
            if best_run is None or (idx - run_start) > (best_run[1] - best_run[0]):
                best_run = (run_start, idx)
            run_start = None
    if run_start is not None:
        idx = len(gutter_mask)
        if best_run is None or (idx - run_start) > (best_run[1] - best_run[0]):
            best_run = (run_start, idx)

    if best_run is None or (best_run[1] - best_run[0]) < 18:
        return None

    split_x = start_x + (best_run[0] + best_run[1]) // 2
    left_density = float(np.sum(col_sums[:split_x] > 0))
    right_density = float(np.sum(col_sums[split_x:] > 0))
    if left_density < width * 0.05 or right_density < width * 0.05:
        return None

    return split_x


def detect_text_regions(
    gray_image: np.ndarray,
    *,
    min_width: int = 24,
    min_height: int = 12,
) -> list[DetectedRegion]:
    """Locate candidate text regions via adaptive threshold and morphological dilation."""
    if gray_image.ndim != 2:
        raise ValueError("detect_text_regions expects a 2D grayscale image.")

    height, width = gray_image.shape[:2]
    binary = cv2.adaptiveThreshold(
        gray_image,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY_INV,
        25,
        11,
    )

    kernel_w = max(15, width // 45)
    kernel_h = max(3, height // 180)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (kernel_w, kernel_h))
    dilated = cv2.dilate(binary, kernel, iterations=1)

    contours, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    split_x = detect_column_split_x(gray_image)

    regions: list[DetectedRegion] = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if w < min_width or h < min_height:
            continue
        # Ignore full-frame border artifacts
        if w > width * 0.98 and h > height * 0.98:
            continue
        center_x = x + w // 2
        col_idx = 1 if (split_x is not None and center_x >= split_x) else 0
        regions.append(
            DetectedRegion(
                x=x,
                y=y,
                width=w,
                height=h,
                column_index=col_idx,
                area=w * h,
            )
        )

    regions.sort(key=lambda r: (r.column_index, r.y, r.x))
    return regions
