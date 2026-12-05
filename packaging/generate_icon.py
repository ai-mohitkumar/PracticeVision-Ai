"""Generate a multi-resolution Windows .ico icon for PracticeVision AI."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw


def create_app_icon(dest: Path) -> Path:
    """Render a crisp 256x256 icon and save multi-size ICO."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded dark-blue badge background
    draw.rounded_rectangle(
        [(12, 12), (244, 244)],
        radius=48,
        fill=(18, 34, 58, 255),
        outline=(56, 139, 253, 255),
        width=8,
    )
    # Stylized document / question frame
    draw.rounded_rectangle(
        [(56, 52), (176, 196)],
        radius=16,
        fill=(240, 246, 252, 255),
    )
    draw.rectangle([(76, 82), (156, 94)], fill=(31, 111, 235, 255))
    draw.rectangle([(76, 112), (144, 122)], fill=(88, 166, 255, 255))
    draw.rectangle([(76, 140), (130, 150)], fill=(139, 148, 158, 255))

    # Vision lens / checkmark accent
    draw.ellipse(
        [(134, 134), (218, 218)],
        fill=(31, 111, 235, 255),
        outline=(255, 255, 255, 255),
        width=6,
    )
    draw.line([(156, 176), (172, 192), (198, 160)], fill=(255, 255, 255, 255), width=9)

    img.save(
        dest,
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    return dest


if __name__ == "__main__":
    out = Path(__file__).resolve().parent / "assets" / "practicevision.ico"
    create_app_icon(out)
    print(f"Generated icon at {out}")
