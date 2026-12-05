"""Image preview widget supporting drag-and-drop and OCR bounding-box overlays."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QLabel, QSizePolicy, QVBoxLayout, QWidget

from practicevision.vision.reading_order import OCRBlock


class ScreenshotPreviewWidget(QWidget):
    """Displays an imported practice screenshot with optional OCR block overlays."""

    file_dropped = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setAccessibleName("Practice Screenshot Preview")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(320, 260)

        self._source_pixmap: QPixmap | None = None
        self._blocks: list[OCRBlock] = []
        self._scale_factor: float = 1.0
        self._show_boxes: bool = True

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._label = QLabel(
            "Drop an authorized practice screenshot here\nor click 'Import Screenshot'"
        )
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label.setWordWrap(True)
        self._label.setProperty("class", "SubtleText")
        layout.addWidget(self._label)

    def set_image(self, image_path: Path | str) -> bool:
        """Load an image file into the preview widget."""
        pixmap = QPixmap(str(image_path))
        if pixmap.isNull():
            self._source_pixmap = None
            self._blocks = []
            self._label.setText("Unable to render image preview.")
            self._render()
            return False
        self._source_pixmap = pixmap
        self._blocks = []
        self._render()
        return True

    def set_ocr_overlay(
        self,
        blocks: list[OCRBlock],
        *,
        scale_factor: float = 1.0,
        show_boxes: bool = True,
    ) -> None:
        """Overlay recognized OCR bounding boxes onto the preview image."""
        self._blocks = blocks
        self._scale_factor = max(0.1, scale_factor)
        self._show_boxes = show_boxes
        self._render()

    def set_show_boxes(self, show: bool) -> None:
        self._show_boxes = show
        self._render()

    def clear(self) -> None:
        self._source_pixmap = None
        self._blocks = []
        self._label.setPixmap(QPixmap())
        self._label.setText(
            "Drop an authorized practice screenshot here\nor click 'Import Screenshot'"
        )

    def resizeEvent(self, event) -> None:  # type: ignore[override]  # noqa: N802
        super().resizeEvent(event)
        self._render()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        urls = event.mimeData().urls()
        if urls:
            local_path = urls[0].toLocalFile()
            if local_path:
                self.file_dropped.emit(local_path)

    def _render(self) -> None:
        if self._source_pixmap is None or self._source_pixmap.isNull():
            return

        canvas = self._source_pixmap.copy()
        if self._show_boxes and self._blocks:
            painter = QPainter(canvas)
            for block in self._blocks:
                color = QColor("#2ea043") if block.confidence >= 0.75 else QColor("#d29922")
                pen = QPen(color, 2)
                painter.setPen(pen)
                x1 = int(round(block.x1 / self._scale_factor))
                y1 = int(round(block.y1 / self._scale_factor))
                x2 = int(round(block.x2 / self._scale_factor))
                y2 = int(round(block.y2 / self._scale_factor))
                painter.drawRect(x1, y1, max(1, x2 - x1), max(1, y2 - y1))
            painter.end()

        target_size = self._label.size()
        if target_size.width() > 20 and target_size.height() > 20:
            scaled = canvas.scaled(
                target_size,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self._label.setPixmap(scaled)
