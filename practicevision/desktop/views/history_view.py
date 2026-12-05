"""Session History view with load, delete, and clear privacy controls."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from practicevision.desktop.services.ocr_workflow import PracticeSessionEntry
from practicevision.desktop.viewmodels.practice_vm import PracticeViewModel


class SessionHistoryView(QWidget):
    """Displays saved practice session metadata without storing screenshots by default."""

    def __init__(self, vm: PracticeViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel("Session History")
        title.setProperty("class", "SectionTitle")
        header.addWidget(title)
        header.addStretch()

        self._load_btn = QPushButton("Open Selected")
        self._load_btn.setObjectName("PrimaryButton")
        self._load_btn.setAccessibleName("Open Selected Session")
        self._load_btn.clicked.connect(self._open_selected)

        self._del_btn = QPushButton("Delete Selected")
        self._del_btn.setAccessibleName("Delete Selected Session")
        self._del_btn.clicked.connect(self._delete_selected)

        self._clear_btn = QPushButton("Clear All")
        self._clear_btn.setAccessibleName("Clear All Sessions")
        self._clear_btn.clicked.connect(self._vm.clear_session_history)

        header.addWidget(self._load_btn)
        header.addWidget(self._del_btn)
        header.addWidget(self._clear_btn)
        layout.addLayout(header)

        self._table = QTableWidget(0, 5)
        self._table.setAccessibleName("Practice Session History Table")
        self._table.setHorizontalHeaderLabels(
            ["ID", "Timestamp (UTC)", "Type", "Confidence", "Question Preview"]
        )
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self._table, 1)

        self._vm.history_updated.connect(self._populate)
        self._populate(self._vm.sessions)

    def _populate(self, sessions: list[PracticeSessionEntry]) -> None:
        self._table.setRowCount(len(sessions))
        for row, entry in enumerate(sessions):
            self._table.setItem(row, 0, QTableWidgetItem(entry.session_id))
            self._table.setItem(row, 1, QTableWidgetItem(entry.created_at))
            self._table.setItem(row, 2, QTableWidgetItem(entry.question_type))
            self._table.setItem(row, 3, QTableWidgetItem(f"{entry.ocr_confidence:.0%}"))
            self._table.setItem(row, 4, QTableWidgetItem(entry.stem_preview))

    def _selected_session_id(self) -> str | None:
        row = self._table.currentRow()
        if row < 0:
            return None
        item = self._table.item(row, 0)
        return item.text() if item else None

    def _open_selected(self) -> None:
        sid = self._selected_session_id()
        if sid:
            self._vm.load_session_by_id(sid)

    def _delete_selected(self) -> None:
        sid = self._selected_session_id()
        if sid:
            self._vm.delete_session(sid)
