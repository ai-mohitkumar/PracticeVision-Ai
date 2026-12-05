"""Image validation, normalization, denoising, and contrast enhancement."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, UnidentifiedImageError

from practicevision.core.exceptions import ImageValidationError

SUPPORTED_IMAGE_EXTENSIONS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".webp"})
MAX_IMAGE_PIXELS: int = 25_000_000
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS


@dataclass(frozen=True, slots=True)
class ImageMetadata:
    """Metadata extracted during image validation."""

    path: Path
    width: int
    height: int
    image_format: str
    size_bytes: int
    sha256: str


@dataclass(slots=True)
class PreprocessedImage:
    """Container holding original and preprocessed image arrays."""

    metadata: ImageMetadata
    rgb: np.ndarray
    grayscale: np.ndarray
    denoised: np.ndarray
    enhanced: np.ndarray
    scale_factor: float = 1.0


def validate_image_path(path: Path | str, *, max_bytes: int = 10 * 1024 * 1024) -> ImageMetadata:
    """Validate that an image exists, is within size limits, and is a readable image."""
    image_path = Path(path)
    if not image_path.exists() or not image_path.is_file():
        raise ImageValidationError(
            f"Screenshot file does not exist: {image_path}",
            details={"path": str(image_path)},
        )

    suffix = image_path.suffix.lower()
    if suffix not in SUPPORTED_IMAGE_EXTENSIONS:
        raise ImageValidationError(
            f"Unsupported image format '{suffix}'. Supported: {sorted(SUPPORTED_IMAGE_EXTENSIONS)}",
            details={"suffix": suffix},
        )

    size_bytes = image_path.stat().st_size
    if size_bytes == 0:
        raise ImageValidationError("Image file is empty.", details={"path": str(image_path)})
    if size_bytes > max_bytes:
        raise ImageValidationError(
            f"Image file size ({size_bytes} bytes) exceeds limit ({max_bytes} bytes).",
            details={"size_bytes": size_bytes, "max_bytes": max_bytes},
        )

    raw_bytes = image_path.read_bytes()
    digest = hashlib.sha256(raw_bytes).hexdigest()

    try:
        with Image.open(image_path) as img:
            img.verify()
        with Image.open(image_path) as img:
            width, height = img.size
            image_format = img.format or suffix.lstrip(".").upper()
    except (Image.DecompressionBombError, UnidentifiedImageError, OSError, ValueError) as exc:
        raise ImageValidationError(
            f"Image file is corrupted, oversized in pixels, or unreadable: {exc}",
            details={"path": str(image_path)},
        ) from exc

    if width * height > MAX_IMAGE_PIXELS:
        raise ImageValidationError(
            f"Image pixel count ({width}x{height}) exceeds safety limit ({MAX_IMAGE_PIXELS}).",
            details={"width": width, "height": height, "max_pixels": MAX_IMAGE_PIXELS},
        )

    if width < 32 or height < 32:
        raise ImageValidationError(
            f"Image dimensions ({width}x{height}) are too small for OCR.",
            details={"width": width, "height": height},
        )

    return ImageMetadata(
        path=image_path,
        width=width,
        height=height,
        image_format=image_format,
        size_bytes=size_bytes,
        sha256=digest,
    )


def load_rgb_array(path: Path) -> np.ndarray:
    """Load an image as an RGB uint8 numpy array, compositing alpha on white."""
    with Image.open(path) as img:
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            composited = Image.alpha_composite(background, rgba)
            rgb = composited.convert("RGB")
        else:
            rgb = img.convert("RGB")
        return np.asarray(rgb, dtype=np.uint8)


def estimate_image_noise(gray: np.ndarray) -> float:
    """Estimate high-frequency spatial noise using fast 3x3 median residual."""
    blurred = cv2.medianBlur(gray, 3)
    diff = cv2.absdiff(gray, blurred)
    return float(np.mean(diff))


def preprocess_image(
    path: Path | str,
    *,
    max_bytes: int = 10 * 1024 * 1024,
    target_min_width: int = 960,
    target_max_width: int = 1920,
    denoise: bool = True,
    adaptive_denoise: bool = True,
    apply_clahe: bool = True,
) -> PreprocessedImage:
    """Validate, normalize scale, denoise, and contrast-enhance an input screenshot."""
    metadata = validate_image_path(path, max_bytes=max_bytes)
    rgb = load_rgb_array(metadata.path)

    height, width = rgb.shape[:2]
    scale_factor = 1.0
    if width < target_min_width:
        scale_factor = min(2.5, target_min_width / float(width))
    elif width > target_max_width:
        scale_factor = target_max_width / float(width)

    if abs(scale_factor - 1.0) > 0.05:
        interpolation = cv2.INTER_CUBIC if scale_factor > 1.0 else cv2.INTER_AREA
        new_size = (int(round(width * scale_factor)), int(round(height * scale_factor)))
        rgb_scaled = cv2.resize(rgb, new_size, interpolation=interpolation)
    else:
        rgb_scaled = rgb
        scale_factor = 1.0

    grayscale = cv2.cvtColor(rgb_scaled, cv2.COLOR_RGB2GRAY)

    # Invert dark-mode screenshots so dark text sits on a light background for OCR
    if float(np.mean(grayscale)) < 110.0:
        grayscale = cv2.bitwise_not(grayscale)

    if denoise and (not adaptive_denoise or estimate_image_noise(grayscale) > 6.0):
        denoised = cv2.fastNlMeansDenoising(
            grayscale, h=8, templateWindowSize=7, searchWindowSize=21
        )
    else:
        denoised = grayscale.copy()

    if apply_clahe:
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        enhanced = clahe.apply(denoised)
    else:
        enhanced = denoised.copy()

    return PreprocessedImage(
        metadata=metadata,
        rgb=rgb_scaled,
        grayscale=grayscale,
        denoised=denoised,
        enhanced=enhanced,
        scale_factor=scale_factor,
    )
