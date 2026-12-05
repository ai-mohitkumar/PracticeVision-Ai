"""Main application window with sidebar navigation across all PracticeVision views."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QStatusBar,
    QWidget,
)

from practicevision.desktop.viewmodels.practice_vm import AssistantState, PracticeViewModel
from practicevision.desktop.views.api_status_view import APIStatusView
from practicevision.desktop.views.coding_editor_view import CodingEditorView
from practicevision.desktop.views.dashboard_view import DashboardView
from practicevision.desktop.views.explanation_view import ExplanationView
from practicevision.desktop.views.history_view import SessionHistoryView
from practicevision.desktop.views.import_ocr_view import ImportOCRView
from practicevision.desktop.views.question_review_view import QuestionReviewView
from practicevision.desktop.views.settings_view import SettingsView
from practicevision.desktop.widgets.overlay_window import AnswerOverlayWindow
from practicevision.desktop.widgets.theme import get_theme_stylesheet

NAV_ITEMS: tuple[tuple[str, str], ...] = (
    ("dashboard", "Dashboard"),
    ("import_ocr", "Import & OCR Preview"),
    ("question_review", "Question Review"),
    ("explanation", "Explanation Results"),
    ("coding_editor", "Coding Editor"),
    ("history", "Session History"),
    ("settings", "Settings"),
    ("api_status", "API Status"),
)


class MainWindow(QMainWindow):
    """Primary desktop shell wiring sidebar navigation and MVVM views."""

    def __init__(self, vm: PracticeViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self.setWindowTitle("PracticeVision AI — Authorized Practice Assistant")
        self.resize(1180, 760)
        self.setMinimumSize(900, 600)

        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._sidebar = QListWidget()
        self._sidebar.setObjectName("NavSidebar")
        self._sidebar.setAccessibleName("Navigation Sidebar")
        self._sidebar.setFixedWidth(215)
        self._sidebar.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        self._stack = QStackedWidget()
        self._route_to_index: dict[str, int] = {}

        views: dict[str, QWidget] = {
            "dashboard": DashboardView(self._vm),
            "import_ocr": ImportOCRView(self._vm),
            "question_review": QuestionReviewView(self._vm),
            "explanation": ExplanationView(self._vm),
            "coding_editor": CodingEditorView(self._vm),
            "history": SessionHistoryView(self._vm),
            "settings": SettingsView(self._vm),
            "api_status": APIStatusView(self._vm),
        }

        for idx, (route, label) in enumerate(NAV_ITEMS):
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, route)
            self._sidebar.addItem(item)
            self._stack.addWidget(views[route])
            self._route_to_index[route] = idx

        self._sidebar.currentRowChanged.connect(self._stack.setCurrentIndex)
        self._sidebar.setCurrentRow(0)

        root.addWidget(self._sidebar)
        root.addWidget(self._stack, 1)
        self.setCentralWidget(central)

        self._overlay = AnswerOverlayWindow(self._vm, on_open_dashboard=self._open_dashboard)

        self._status_bar = QStatusBar()
        self.setStatusBar(self._status_bar)
        self._state_pill = QLabel(self._vm.assistant_state.value)
        self._state_pill.setProperty("class", "BadgeSuccess")
        self._overlay_btn = QPushButton("Overlay (F9)")
        self._overlay_btn.clicked.connect(self.toggle_overlay)
        self._pause_btn = QPushButton("Pause (F10)")
        self._pause_btn.clicked.connect(self._vm.toggle_pause)
        self._status_bar.addPermanentWidget(self._state_pill)
        self._status_bar.addPermanentWidget(self._overlay_btn)
        self._status_bar.addPermanentWidget(self._pause_btn)
        self._status_bar.showMessage(
            "Ready. Focused shortcuts: F8/Alt+S Capture | F9 Overlay | "
            "F10 Pause/Resume | Alt+1 MCQ | Alt+2 Coding | Ctrl+Shift+C Copy"
        )

        # Standard window-scoped shortcuts (visible window only; no stealth/global hooks)
        self._shortcut_capture = QShortcut(QKeySequence("Alt+S"), self)
        self._shortcut_capture.setContext(Qt.ShortcutContext.WindowShortcut)
        self._shortcut_capture.activated.connect(self._vm.capture_visible_screen)

        self._shortcut_f8_capture = QShortcut(QKeySequence("F8"), self)
        self._shortcut_f8_capture.setContext(Qt.ShortcutContext.WindowShortcut)
        self._shortcut_f8_capture.activated.connect(self._vm.capture_visible_screen)

        self._shortcut_f9_overlay = QShortcut(QKeySequence("F9"), self)
        self._shortcut_f9_overlay.setContext(Qt.ShortcutContext.WindowShortcut)
        self._shortcut_f9_overlay.activated.connect(self.toggle_overlay)

        self._shortcut_f10_pause = QShortcut(QKeySequence("F10"), self)
        self._shortcut_f10_pause.setContext(Qt.ShortcutContext.WindowShortcut)
        self._shortcut_f10_pause.activated.connect(self._vm.toggle_pause)

        self._shortcut_copy_overlay = QShortcut(QKeySequence("Ctrl+Shift+C"), self)
        self._shortcut_copy_overlay.setContext(Qt.ShortcutContext.WindowShortcut)
        self._shortcut_copy_overlay.activated.connect(self._overlay.copy_displayed_content)

        self._shortcut_mcq = QShortcut(QKeySequence("Alt+1"), self)
        self._shortcut_mcq.setContext(Qt.ShortcutContext.WindowShortcut)
        self._shortcut_mcq.activated.connect(lambda: self._vm.solve_practice_mode("mcq"))

        self._shortcut_coding = QShortcut(QKeySequence("Alt+2"), self)
        self._shortcut_coding.setContext(Qt.ShortcutContext.WindowShortcut)
        self._shortcut_coding.activated.connect(lambda: self._vm.solve_practice_mode("coding"))

        # Connect ViewModel global signals
        self._vm.status_changed.connect(self._status_bar.showMessage)
        self._vm.state_changed.connect(self._on_state_changed)
        self._vm.error_occurred.connect(self._show_error)
        self._vm.theme_changed.connect(self._apply_theme)
        self._vm.navigate_requested.connect(self.navigate_to)

        self._apply_theme(self._vm.theme)

    @property
    def overlay_window(self) -> AnswerOverlayWindow:
        """Return the companion visible transparent overlay window."""
        return self._overlay

    def toggle_overlay(self) -> None:
        """Show or hide the visible answer overlay (F9)."""
        self._overlay.toggle_visibility()

    def navigate_to(self, route: str) -> None:
        """Switch the active screen by route key."""
        if route in self._route_to_index:
            self._sidebar.setCurrentRow(self._route_to_index[route])

    def _on_state_changed(self, state_name: str) -> None:
        self._state_pill.setText(state_name)
        is_paused = state_name == AssistantState.PAUSED.value
        self._pause_btn.setText("Resume (F10)" if is_paused else "Pause (F10)")
        badge = (
            "BadgeError"
            if state_name == AssistantState.ERROR.value
            else ("BadgeWarning" if is_paused else "BadgeSuccess")
        )
        self._state_pill.setProperty("class", badge)
        self._state_pill.style().unpolish(self._state_pill)
        self._state_pill.style().polish(self._state_pill)

    def _apply_theme(self, theme: str) -> None:
        self.setStyleSheet(get_theme_stylesheet(theme))

    def _open_dashboard(self) -> None:
        """Open the main dashboard window (restricted to admin sessions)."""
        self.show()
        self.raise_()
        self.activateWindow()

    def _show_error(self, title: str, message: str) -> None:
        parent_widget: QWidget = self if self.isVisible() else self._overlay
        QMessageBox.warning(parent_widget, title, message)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        self._overlay.close()
        super().closeEvent(event)
