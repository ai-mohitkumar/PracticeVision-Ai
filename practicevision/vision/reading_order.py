"""Column-aware reading-order reconstruction from OCR bounding boxes."""

from __future__ import annotations

from pydantic import BaseModel, Field


class OCRBlock(BaseModel):
    """A single recognized text fragment with bounding box and confidence."""

    text: str
    confidence: float = Field(ge=0.0, le=1.0)
    bbox: tuple[int, int, int, int] = Field(
        description="Axis-aligned bounding box (x1, y1, x2, y2)."
    )
    column_index: int = Field(default=0, ge=0)

    @property
    def x1(self) -> int:
        return self.bbox[0]

    @property
    def y1(self) -> int:
        return self.bbox[1]

    @property
    def x2(self) -> int:
        return self.bbox[2]

    @property
    def y2(self) -> int:
        return self.bbox[3]

    @property
    def center_x(self) -> float:
        return (self.x1 + self.x2) / 2.0

    @property
    def center_y(self) -> float:
        return (self.y1 + self.y2) / 2.0

    @property
    def height(self) -> int:
        return max(1, self.y2 - self.y1)


def _assign_columns(
    blocks: list[OCRBlock], image_width: int, split_x: int | None
) -> list[OCRBlock]:
    if split_x is None or image_width <= 0:
        return [b.model_copy(update={"column_index": 0}) for b in blocks]

    assigned: list[OCRBlock] = []
    for block in blocks:
        # Wide spanning blocks (e.g., question header spanning across columns) belong to column 0
        spans_gutter = block.x1 < split_x - 20 and block.x2 > split_x + 20
        col = 0 if (spans_gutter or block.center_x < split_x) else 1
        assigned.append(block.model_copy(update={"column_index": col}))
    return assigned


def _sort_column_blocks(blocks: list[OCRBlock]) -> list[OCRBlock]:
    if not blocks:
        return []

    sorted_y = sorted(blocks, key=lambda b: (b.y1, b.x1))
    median_height = sorted(b.height for b in sorted_y)[len(sorted_y) // 2]
    line_tolerance = max(8.0, median_height * 0.55)

    lines: list[list[OCRBlock]] = []
    for block in sorted_y:
        if not lines:
            lines.append([block])
            continue
        last_line_y = sum(item.center_y for item in lines[-1]) / len(lines[-1])
        if abs(block.center_y - last_line_y) <= line_tolerance:
            lines[-1].append(block)
        else:
            lines.append([block])

    ordered: list[OCRBlock] = []
    for line in lines:
        line.sort(key=lambda b: b.x1)
        ordered.extend(line)
    return ordered


def reconstruct_reading_order(
    blocks: list[OCRBlock],
    *,
    image_width: int = 0,
    split_x: int | None = None,
) -> list[OCRBlock]:
    """Order OCR blocks by column, then visual line (top-to-bottom, left-to-right)."""
    clean_blocks = [b for b in blocks if b.text.strip()]
    if not clean_blocks:
        return []

    with_columns = _assign_columns(clean_blocks, image_width=image_width, split_x=split_x)
    columns = sorted({b.column_index for b in with_columns})

    ordered: list[OCRBlock] = []
    for col in columns:
        col_blocks = [b for b in with_columns if b.column_index == col]
        ordered.extend(_sort_column_blocks(col_blocks))
    return ordered


def join_blocks_to_text(blocks: list[OCRBlock]) -> str:
    """Join reading-ordered OCR blocks into clean multi-line text."""
    if not blocks:
        return ""

    lines: list[str] = []
    current_line: list[OCRBlock] = []

    for block in blocks:
        if not current_line:
            current_line.append(block)
            continue

        prev = current_line[-1]
        same_col = block.column_index == prev.column_index
        avg_height = max(10.0, (prev.height + block.height) / 2.0)
        same_row = abs(block.center_y - prev.center_y) <= avg_height * 0.55

        if same_col and same_row:
            current_line.append(block)
        else:
            lines.append(" ".join(item.text.strip() for item in current_line))
            if not same_col:
                lines.append("")
            elif block.y1 - prev.y2 > avg_height * 1.1:
                lines.append("")
            current_line = [block]

    if current_line:
        lines.append(" ".join(item.text.strip() for item in current_line))

    return "\n".join(lines).strip()
