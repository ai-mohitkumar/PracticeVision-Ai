"""MVVM ViewModel managing desktop state, background tasks, and Qt signals."""

from __future__ import annotations

import tempfile
import uuid
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication

from practicevision.ai.explanation import PracticeExplanation
from practicevision.ai.verification import VerificationResult
from practicevision.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    PracticeVisionError,
)
from practicevision.core.logging import get_logger
from practicevision.desktop.services.backend_client import (
    BackendConnectionError,
    BackendTimeoutError,
)
from practicevision.desktop.services.device_identity import get_device_identity
from practicevision.desktop.services.ocr_workflow import (
    OCRWorkflowOutput,
    OCRWorkflowService,
    PracticeSessionEntry,
)
from practicevision.desktop.services.session_store import PersistedActivationSession
from practicevision.question_engine.schemas import ParsedQuestion, QuestionType

logger = get_logger("desktop.viewmodels.practice_vm")


class AssistantState(StrEnum):
    """Finite state machine governing capture, OCR, AI inference, and pause/resume safety."""

    IDLE = "IDLE"
    ACTIVATED = "ACTIVATED"
    CAPTURE_READY = "CAPTURE_READY"
    CAPTURING = "CAPTURING"
    OCR_PROCESSING = "OCR_PROCESSING"
    AI_PROCESSING = "AI_PROCESSING"
    RESULT_READY = "RESULT_READY"
    PAUSED = "PAUSED"
    ERROR = "ERROR"


def _classify_error_title(exc: PracticeVisionError) -> str:
    if isinstance(exc, AuthenticationError):
        reason = str(exc.details.get("reason") or "").lower()
        if reason == "expired":
            return "Session Expired"
        if reason == "invalid":
            return "Invalid Session Token"
        return "Sign In Required"
    if isinstance(exc, AuthorizationError):
        return "Permission Denied"
    if isinstance(exc, BackendTimeoutError):
        return "Network Timeout"
    if isinstance(exc, BackendConnectionError):
        return "Backend Unavailable"
    return "Processing Error"


class _WorkerSignals(QObject):
    succeeded = Signal(object)
    failed = Signal(str, str)
    failed_exception = Signal(object)
    finished = Signal()


class _BackgroundWorker(QRunnable):
    """Runs blocking OCR/network operations on Qt's thread pool."""

    def __init__(self, fn: Callable[[], Any]) -> None:
        super().__init__()
        self._fn = fn
        self.signals = _WorkerSignals()

    def run(self) -> None:
        try:
            result = self._fn()
            self.signals.succeeded.emit(result)
        except PracticeVisionError as exc:
            self.signals.failed_exception.emit(exc)
            self.signals.failed.emit(_classify_error_title(exc), exc.message)
        except Exception as exc:
            logger.exception("Unhandled desktop worker error")
            self.signals.failed_exception.emit(exc)
            self.signals.failed.emit("Unexpected Error", str(exc))
        finally:
            self.signals.finished.emit()


class PracticeViewModel(QObject):
    """Central ViewModel exposing reactive signals and slots for all desktop views."""

    image_loaded = Signal(str, int, int)
    queue_updated = Signal(list)
    ocr_started = Signal()
    ocr_completed = Signal(object)
    question_updated = Signal(object)
    history_updated = Signal(list)
    busy_changed = Signal(bool)
    status_changed = Signal(str)
    error_occurred = Signal(str, str)
    theme_changed = Signal(str)
    api_status_changed = Signal(bool, str)
    auth_changed = Signal(bool, str)
    explanation_completed = Signal(object, bool)
    verification_completed = Signal(object)
    usage_updated = Signal(dict)
    usage_state_changed = Signal(str, str, object)
    navigate_requested = Signal(str)
    state_changed = Signal(str)
    activation_changed = Signal(bool, object)
    overlay_toggle_requested = Signal()
    overlay_close_requested = Signal()
    overlay_copy_requested = Signal()

    def __init__(self, service: OCRWorkflowService, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._service = service
        self._thread_pool = QThreadPool.globalInstance()
        self._active_workers: list[_BackgroundWorker] = []

        self._current_image_path: str | None = None
        self._queued_image_paths: list[str] = []
        self._current_ocr: OCRWorkflowOutput | None = None
        self._current_question: ParsedQuestion | None = None
        self._current_explanation: PracticeExplanation | None = None
        self._current_explanation_id: str | None = None
        self._sessions: list[PracticeSessionEntry] = self._service.load_sessions()
        self._theme: str = self._service.settings.desktop_theme
        self._sign_in_prompt_shown = False
        self._pending_usage_retry = False
        self._usage_request_seq = 0
        self._operation_seq = 0
        self._paused = False
        self._assistant_state: AssistantState = AssistantState.IDLE
        self._activation_session: PersistedActivationSession | None = None
        if self._service.backend_client.is_authenticated:
            QTimer.singleShot(0, self._sync_restored_session)

    @property
    def assistant_state(self) -> AssistantState:
        return self._assistant_state

    @property
    def is_paused(self) -> bool:
        return self._paused

    @property
    def activation_session(self) -> PersistedActivationSession | None:
        return self._activation_session

    def _set_state(self, new_state: AssistantState) -> None:
        if self._paused and new_state != AssistantState.PAUSED:
            return
        if self._assistant_state != new_state:
            self._assistant_state = new_state
            self.state_changed.emit(new_state.value)

    def set_activation_session(self, session: PersistedActivationSession | None) -> None:
        """Update active device activation state and advance FSM cleanly."""
        self._activation_session = session
        if session is None:
            self.activation_changed.emit(False, None)
            self._set_state(AssistantState.IDLE)
        else:
            self.activation_changed.emit(True, session)
            self._set_state(AssistantState.ACTIVATED)
            self._set_state(AssistantState.CAPTURE_READY)

    @Slot()
    def pause_workflow(self) -> None:
        """Pause screenshot capture and AI inference while preserving current results."""
        if self._paused:
            return
        self._paused = True
        self._operation_seq += 1
        self._assistant_state = AssistantState.PAUSED
        self.state_changed.emit(AssistantState.PAUSED.value)
        self.busy_changed.emit(False)
        self.status_changed.emit(
            "PAUSED — Capture and AI requests stopped. Press F10 or click Resume to continue."
        )

    @Slot()
    def resume_workflow(self) -> None:
        """Explicitly resume from PAUSED state (never triggered automatically)."""
        if not self._paused:
            return
        self._paused = False
        target = (
            AssistantState.RESULT_READY
            if self._current_explanation is not None
            else (
                AssistantState.CAPTURE_READY
                if self._activation_session is not None
                else AssistantState.IDLE
            )
        )
        self._assistant_state = target
        self.state_changed.emit(target.value)
        self.status_changed.emit(f"Resumed ({target.value}). Ready for user action.")

    @Slot()
    def toggle_pause(self) -> None:
        """Toggle PAUSED / active state (F10 shortcut)."""
        if self._paused:
            self.resume_workflow()
        else:
            self.pause_workflow()

    @Slot()
    def deactivate_device(self) -> None:
        """Unbind this device activation slot on the backend and wipe local DPAPI store."""
        device_id, _ = get_device_identity()
        self.busy_changed.emit(True)
        worker = _BackgroundWorker(
            lambda: self._service.backend_client.deactivate_license(device_id=device_id)
        )
        self._active_workers.append(worker)

        def _on_done() -> None:
            self._activation_session = None
            self.activation_changed.emit(False, None)
            self._set_state(AssistantState.IDLE)
            self.busy_changed.emit(False)
            self.status_changed.emit("Device activation cleared.")
            if worker in self._active_workers:
                self._active_workers.remove(worker)

        worker.signals.finished.connect(_on_done, Qt.ConnectionType.QueuedConnection)
        self._thread_pool.start(worker)

    def _sync_restored_session(self) -> None:
        if self._service.backend_client.is_authenticated:
            self.auth_changed.emit(True, self._service.backend_client.username or "")
            self.refresh_usage(user_initiated=False)

    @Slot(bool)
    def set_remember_session(self, enabled: bool) -> None:
        """Persist or clear DPAPI-encrypted session tokens when signing in."""
        self._service.settings.desktop_remember_session = enabled
        self._service.backend_client.set_remember_session(enabled)
        self.status_changed.emit(
            "Encrypted Windows session persistence enabled."
            if enabled
            else "Session persistence disabled (saved credentials cleared)."
        )

    @property
    def service(self) -> OCRWorkflowService:
        return self._service

    @property
    def current_image_path(self) -> str | None:
        return self._current_image_path

    @property
    def queued_image_paths(self) -> list[str]:
        return list(self._queued_image_paths)

    @property
    def current_ocr(self) -> OCRWorkflowOutput | None:
        return self._current_ocr

    @property
    def current_question(self) -> ParsedQuestion | None:
        return self._current_question

    @property
    def current_explanation(self) -> PracticeExplanation | None:
        return self._current_explanation

    @property
    def sessions(self) -> list[PracticeSessionEntry]:
        return list(self._sessions)

    @property
    def theme(self) -> str:
        return self._theme

    @Slot(str)
    def load_screenshot(self, file_path: str) -> None:
        """Validate and register a user-selected screenshot into preview and queue."""
        try:
            meta = self._service.validate_screenshot(file_path)
        except PracticeVisionError as exc:
            self.error_occurred.emit("Invalid Screenshot", exc.message)
            return

        resolved = str(meta.path)
        self._current_image_path = resolved
        if resolved not in self._queued_image_paths:
            self._queued_image_paths.append(resolved)
        self._current_ocr = None
        self._current_question = None
        self.image_loaded.emit(resolved, meta.width, meta.height)
        self.queue_updated.emit(self.queued_image_paths)
        self.status_changed.emit(
            f"Loaded {meta.path.name} ({meta.width}x{meta.height}, {meta.image_format}) "
            f"[{len(self._queued_image_paths)} in queue]"
        )

    @Slot(str)
    def add_screenshot_to_queue(self, file_path: str) -> None:
        """Append an authorized screenshot to the multi-screenshot queue."""
        self.load_screenshot(file_path)

    @Slot(int)
    def remove_queued_screenshot(self, index: int) -> None:
        """Remove a queued screenshot by index."""
        if 0 <= index < len(self._queued_image_paths):
            removed = self._queued_image_paths.pop(index)
            if self._current_image_path == removed:
                self._current_image_path = (
                    self._queued_image_paths[-1] if self._queued_image_paths else None
                )
            self._current_ocr = None
            self._current_question = None
            self.queue_updated.emit(self.queued_image_paths)
            self.status_changed.emit(
                f"Removed {Path(removed).name} from queue ({len(self._queued_image_paths)} left)."
            )

    @Slot()
    def clear_screenshot_queue(self) -> None:
        """Clear all queued screenshots without retaining images."""
        self._queued_image_paths.clear()
        self._current_image_path = None
        self._current_ocr = None
        self._current_question = None
        self.queue_updated.emit(self.queued_image_paths)
        self.status_changed.emit("Cleared screenshot queue.")

    def _require_unpaused(self, action_label: str) -> bool:
        if self._paused:
            self.status_changed.emit(
                f"PAUSED — {action_label} blocked. Press F10 or click Resume to continue."
            )
            return False
        return True

    @Slot()
    def capture_visible_screen(self) -> None:
        """Explicit user-triggered screen capture added visibly to the screenshot queue."""
        if not self._require_unpaused("Screenshot capture"):
            return
        self._set_state(AssistantState.CAPTURING)
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            self._set_state(AssistantState.ERROR)
            self.error_occurred.emit(
                "No Display Available",
                "No active screen was found. Please select screenshot image files directly.",
            )
            return

        pixmap = screen.grabWindow(0)
        if pixmap.isNull():
            self._set_state(AssistantState.ERROR)
            self.error_occurred.emit(
                "Capture Failed",
                "Could not capture screen image. Please import a screenshot file manually.",
            )
            return

        capture_dir = Path(tempfile.gettempdir()) / "practicevision_captures"
        capture_dir.mkdir(parents=True, exist_ok=True)
        out_path = capture_dir / f"pv_capture_{uuid.uuid4().hex[:8]}.png"
        if not pixmap.save(str(out_path), "PNG"):
            self._set_state(AssistantState.ERROR)
            self.error_occurred.emit("Capture Failed", "Could not save captured screenshot.")
            return

        self.add_screenshot_to_queue(str(out_path))
        self._set_state(AssistantState.CAPTURE_READY)
        self.navigate_requested.emit("import_ocr")

    @Slot(str, str)
    def run_ocr_on_queue(
        self,
        preferred_adapter: str = "auto",
        preferred_engine: str = "auto",
        *,
        force_question_type: QuestionType | None = None,
        after_complete: Callable[[], None] | None = None,
    ) -> None:
        """Run OCR extraction across all queued screenshots and parse the merged question."""
        if not self._require_unpaused("OCR processing"):
            return
        targets = (
            list(self._queued_image_paths)
            if self._queued_image_paths
            else ([self._current_image_path] if self._current_image_path else [])
        )
        if not targets:
            self.error_occurred.emit(
                "No Screenshot Selected",
                "Please import or capture at least one screenshot before running OCR.",
            )
            return

        self._operation_seq += 1
        op_seq = self._operation_seq
        self._set_state(AssistantState.OCR_PROCESSING)
        self.busy_changed.emit(True)
        self.ocr_started.emit()
        self.status_changed.emit(f"Running OCR on {len(targets)} queued screenshot(s)...")

        worker = _BackgroundWorker(
            lambda: self._service.process_screenshot_queue(
                targets,
                preferred_adapter=preferred_adapter,
                preferred_engine=preferred_engine,
                force_question_type=force_question_type,
            )
        )
        self._active_workers.append(worker)

        def _on_success(output: OCRWorkflowOutput) -> None:
            if self._paused or op_seq != self._operation_seq:
                return
            self._current_ocr = output
            self._current_question = output.parsed_question
            self.ocr_completed.emit(output)
            self.question_updated.emit(output.parsed_question)
            self._set_state(AssistantState.CAPTURE_READY)
            self.status_changed.emit(
                f"OCR complete across {len(targets)} image(s) via {output.ocr_result.engine_name} "
                f"(confidence {output.ocr_result.confidence.mean_confidence:.0%})"
            )
            if after_complete is not None:
                after_complete()

        def _on_error(title: str, msg: str) -> None:
            if self._paused or op_seq != self._operation_seq:
                return
            self._set_state(AssistantState.ERROR)
            self.error_occurred.emit(title, msg)
            self.status_changed.emit("OCR failed.")

        def _on_done() -> None:
            if not self._paused:
                self.busy_changed.emit(False)
            if worker in self._active_workers:
                self._active_workers.remove(worker)

        worker.signals.succeeded.connect(_on_success, Qt.ConnectionType.QueuedConnection)
        worker.signals.failed.connect(_on_error, Qt.ConnectionType.QueuedConnection)
        worker.signals.finished.connect(_on_done, Qt.ConnectionType.QueuedConnection)
        self._thread_pool.start(worker)

    @Slot(str)
    def solve_practice_mode(self, mode: str = "mcq") -> None:
        """Solve as MCQ (Alt+1) or Coding using all queued screenshots (Alt+2)."""
        if not self._require_unpaused("AI solve"):
            return
        normalized = "coding" if mode.lower() == "coding" else "mcq"
        forced_type = QuestionType.CODING if normalized == "coding" else None

        if self._queued_image_paths and (
            self._current_question is None
            or (normalized == "coding" and len(self._queued_image_paths) > 1)
        ):
            self.navigate_requested.emit("explanation")
            self.run_ocr_on_queue(
                force_question_type=forced_type,
                after_complete=lambda: self.request_explanation(),
            )
            return

        if self._current_question is None:
            self.error_occurred.emit(
                "No Question Ready",
                "Capture or select at least one screenshot (F8 / Alt+S) or parse text first.",
            )
            return

        if normalized == "coding" and self._current_question.question_type != QuestionType.CODING:
            updated = self._current_question.model_copy(
                update={"question_type": QuestionType.CODING}
            )
            self._current_question = updated
            self.question_updated.emit(updated)

        self.navigate_requested.emit("explanation")
        self.request_explanation()

    @Slot(str, str)
    def run_ocr(self, preferred_adapter: str = "auto", preferred_engine: str = "auto") -> None:
        """Run OCR extraction and initial parsing asynchronously."""
        if not self._require_unpaused("OCR processing"):
            return
        if not self._current_image_path:
            self.error_occurred.emit(
                "No Screenshot Selected",
                "Please import an authorized practice screenshot before running OCR.",
            )
            return

        image_path = self._current_image_path
        self._operation_seq += 1
        op_seq = self._operation_seq
        self._set_state(AssistantState.OCR_PROCESSING)
        self.busy_changed.emit(True)
        self.ocr_started.emit()
        self.status_changed.emit("Running preprocessing and OCR extraction...")

        worker = _BackgroundWorker(
            lambda: self._service.process_screenshot(
                image_path,
                preferred_adapter=preferred_adapter,
                preferred_engine=preferred_engine,
            )
        )
        self._active_workers.append(worker)

        def _on_success(output: OCRWorkflowOutput) -> None:
            if self._paused or op_seq != self._operation_seq:
                return
            self._current_ocr = output
            self._current_question = output.parsed_question
            self.ocr_completed.emit(output)
            self.question_updated.emit(output.parsed_question)
            self._set_state(AssistantState.CAPTURE_READY)
            self.status_changed.emit(
                f"OCR complete via {output.ocr_result.engine_name} "
                f"(confidence {output.ocr_result.confidence.mean_confidence:.0%})"
            )

        def _on_error(title: str, msg: str) -> None:
            if self._paused or op_seq != self._operation_seq:
                return
            self._set_state(AssistantState.ERROR)
            self.error_occurred.emit(title, msg)
            self.status_changed.emit("OCR failed.")

        def _on_done() -> None:
            if not self._paused:
                self.busy_changed.emit(False)
            if worker in self._active_workers:
                self._active_workers.remove(worker)

        worker.signals.succeeded.connect(_on_success, Qt.ConnectionType.QueuedConnection)
        worker.signals.failed.connect(_on_error, Qt.ConnectionType.QueuedConnection)
        worker.signals.finished.connect(_on_done, Qt.ConnectionType.QueuedConnection)
        self._thread_pool.start(worker)

    @Slot(str)
    def apply_corrected_text(self, corrected_text: str) -> None:
        """Re-parse manually edited OCR text and notify Question Review & Explanation views."""
        raw_text = (
            self._current_ocr.ocr_result.full_text
            if self._current_ocr is not None
            else corrected_text
        )
        ocr_conf = (
            self._current_ocr.ocr_result.confidence.mean_confidence
            if self._current_ocr is not None
            else 1.0
        )
        adapter_name = (
            self._current_ocr.adapter_match.adapter_name
            if self._current_ocr is not None
            else "generic_practice"
        )
        # If user manually corrected low-confidence OCR, mark confidence as user-verified (1.0)
        effective_conf = 1.0 if corrected_text.strip() != raw_text.strip() else ocr_conf
        parsed = self._service.reparse_corrected_text(
            corrected_text,
            raw_ocr_text=raw_text,
            ocr_confidence=effective_conf,
            adapter_name=adapter_name,
        )
        self._current_question = parsed
        self.question_updated.emit(parsed)
        self.status_changed.emit(f"Parsed structured question ({parsed.question_type.value}).")

    @Slot()
    def save_current_session(self) -> None:
        """Save parsed question to local session history (omits raw image by default)."""
        if self._current_question is None:
            self.error_occurred.emit(
                "Nothing to Save",
                "Extract or parse a practice question before saving a session.",
            )
            return

        stem = self._current_question.stem.strip()
        preview = (stem[:90] + "...") if len(stem) > 90 else (stem or "(empty stem)")
        entry = PracticeSessionEntry(
            adapter_name=self._current_question.adapter_name,
            question_type=self._current_question.question_type.value,
            stem_preview=preview,
            ocr_confidence=self._current_question.ocr_confidence,
            needs_human_review=self._current_question.needs_human_review,
            parsed_question=self._current_question,
            screenshot_path=(
                self._current_image_path
                if self._service.settings.store_screenshots_by_default
                else None
            ),
        )
        self._sessions.insert(0, entry)
        self._service.save_sessions(self._sessions)
        self.history_updated.emit(self.sessions)
        self.status_changed.emit(f"Saved session {entry.session_id}.")

    @Slot(str)
    def load_session_by_id(self, session_id: str) -> None:
        """Restore a saved ParsedQuestion into Question Review."""
        for entry in self._sessions:
            if entry.session_id == session_id:
                self._current_question = entry.parsed_question
                self.question_updated.emit(entry.parsed_question)
                self.status_changed.emit(f"Loaded session {session_id}.")
                self.navigate_requested.emit("question_review")
                return

    @Slot(str)
    def delete_session(self, session_id: str) -> None:
        """Delete a single session entry from local history."""
        self._sessions = [s for s in self._sessions if s.session_id != session_id]
        self._service.save_sessions(self._sessions)
        self.history_updated.emit(self.sessions)
        self.status_changed.emit(f"Deleted session {session_id}.")

    @Slot()
    def clear_session_history(self) -> None:
        """Remove all saved local practice sessions."""
        self._sessions.clear()
        self._service.save_sessions(self._sessions)
        self.history_updated.emit(self.sessions)
        self.status_changed.emit("Cleared all session history.")

    @Slot(str)
    def set_theme(self, theme: str) -> None:
        """Switch between 'dark' and 'light' themes."""
        normalized = "light" if theme.lower() == "light" else "dark"
        self._theme = normalized
        self._service.settings.desktop_theme = normalized  # type: ignore[assignment]
        self.theme_changed.emit(normalized)
        self.status_changed.emit(f"Switched theme to {normalized}.")

    @Slot()
    def check_api_health(self) -> None:
        """Probe backend health endpoint asynchronously."""
        self.status_changed.emit("Checking backend API health...")
        worker = _BackgroundWorker(self._service.probe_backend_health)
        self._active_workers.append(worker)

        def _on_success(result: tuple[bool, str]) -> None:
            ok, msg = result
            self.api_status_changed.emit(ok, msg)
            self.status_changed.emit(msg)

        def _on_done() -> None:
            if worker in self._active_workers:
                self._active_workers.remove(worker)

        worker.signals.succeeded.connect(_on_success)
        worker.signals.finished.connect(_on_done)
        self._thread_pool.start(worker)

    @Slot(str, str)
    def login_backend(self, username_or_email: str, password: str) -> None:
        """Authenticate against the PracticeVision backend on a background worker."""
        self.busy_changed.emit(True)
        self.status_changed.emit("Signing in to PracticeVision backend...")
        worker = _BackgroundWorker(
            lambda: self._service.backend_client.login(
                username_or_email=username_or_email,
                password=password,
            )
        )
        self._active_workers.append(worker)

        def _on_success(username: str) -> None:
            self._sign_in_prompt_shown = False
            self.auth_changed.emit(True, username)
            self.status_changed.emit(f"Signed in as {username}.")
            self.refresh_usage(user_initiated=False)

        def _on_error(title: str, msg: str) -> None:
            self.auth_changed.emit(False, "")
            self.error_occurred.emit(title, msg)
            self.status_changed.emit("Sign-in failed.")

        def _on_done() -> None:
            self.busy_changed.emit(False)
            if worker in self._active_workers:
                self._active_workers.remove(worker)

        worker.signals.succeeded.connect(_on_success, Qt.ConnectionType.QueuedConnection)
        worker.signals.failed.connect(_on_error, Qt.ConnectionType.QueuedConnection)
        worker.signals.finished.connect(_on_done, Qt.ConnectionType.QueuedConnection)
        self._thread_pool.start(worker)

    @Slot(str, str, str)
    def register_backend(self, email: str, username: str, password: str) -> None:
        """Register a PracticeVision backend account on a background worker."""
        self.busy_changed.emit(True)
        self.status_changed.emit("Creating PracticeVision backend account...")
        worker = _BackgroundWorker(
            lambda: self._service.backend_client.register(
                email=email,
                username=username,
                password=password,
            )
        )
        self._active_workers.append(worker)

        def _on_success(created_user: str) -> None:
            self._sign_in_prompt_shown = False
            self.auth_changed.emit(True, created_user)
            self.status_changed.emit(f"Registered and signed in as {created_user}.")
            self.refresh_usage(user_initiated=False)

        def _on_error(title: str, msg: str) -> None:
            self.auth_changed.emit(False, "")
            self.error_occurred.emit(title, msg)
            self.status_changed.emit("Registration failed.")

        def _on_done() -> None:
            self.busy_changed.emit(False)
            if worker in self._active_workers:
                self._active_workers.remove(worker)

        worker.signals.succeeded.connect(_on_success, Qt.ConnectionType.QueuedConnection)
        worker.signals.failed.connect(_on_error, Qt.ConnectionType.QueuedConnection)
        worker.signals.finished.connect(_on_done, Qt.ConnectionType.QueuedConnection)
        self._thread_pool.start(worker)

    @Slot()
    def logout_backend(self) -> None:
        """Clear in-memory and any persisted DPAPI PracticeVision JWT tokens."""
        self._sign_in_prompt_shown = False
        self._pending_usage_retry = False
        self._usage_request_seq += 1
        self._service.backend_client.logout()
        self.auth_changed.emit(False, "")
        self.usage_state_changed.emit(
            "signed_out",
            "Signed out. Sign in to the PracticeVision backend to view cumulative API usage.",
            None,
        )
        self.status_changed.emit("Signed out of backend.")

    @Slot(str, bool)
    def request_explanation(self, provider: str = "auto", force: bool = False) -> None:
        """Request an AI practice explanation asynchronously without blocking the UI."""
        if not self._require_unpaused("AI explanation"):
            return
        if self._current_question is None:
            self.error_occurred.emit(
                "No Question Parsed",
                "Import and parse a practice question before requesting an explanation.",
            )
            return

        question = self._current_question
        selected_provider = None if provider == "auto" else provider
        self._operation_seq += 1
        op_seq = self._operation_seq
        self._set_state(AssistantState.AI_PROCESSING)
        self.busy_changed.emit(True)
        self.status_changed.emit("Requesting practice explanation...")

        worker = _BackgroundWorker(
            lambda: self._service.request_explanation(
                question,
                provider=selected_provider,
                force=force,
            )
        )
        self._active_workers.append(worker)

        def _on_success(result: tuple[str | None, PracticeExplanation, bool]) -> None:
            if self._paused or op_seq != self._operation_seq:
                return
            exp_id, explanation, used_backend = result
            self._current_explanation_id = exp_id
            self._current_explanation = explanation
            self.explanation_completed.emit(explanation, used_backend)
            self._set_state(AssistantState.RESULT_READY)
            mode_label = "backend" if used_backend else "local prototype"
            self.status_changed.emit(
                f"Explanation received ({mode_label}, provider={explanation.provider_name})."
            )

        def _on_error_exc(exc: object) -> None:
            if self._paused or op_seq != self._operation_seq:
                return
            self._set_state(AssistantState.ERROR)
            if isinstance(exc, AuthenticationError):
                self._handle_worker_auth_error(exc)
            if isinstance(exc, PracticeVisionError):
                self.error_occurred.emit(_classify_error_title(exc), exc.message)
            else:
                self.error_occurred.emit("Unexpected Error", str(exc))
            self.status_changed.emit("Explanation request failed.")

        def _on_done() -> None:
            if not self._paused:
                self.busy_changed.emit(False)
            if worker in self._active_workers:
                self._active_workers.remove(worker)

        worker.signals.succeeded.connect(_on_success, Qt.ConnectionType.QueuedConnection)
        worker.signals.failed_exception.connect(_on_error_exc, Qt.ConnectionType.QueuedConnection)
        worker.signals.finished.connect(_on_done, Qt.ConnectionType.QueuedConnection)
        self._thread_pool.start(worker)

    @Slot(str)
    def request_verification(self, provider: str = "auto") -> None:
        """Independently verify the current explanation via backend API."""
        if self._current_question is None or self._current_explanation is None:
            self.error_occurred.emit(
                "Nothing to Verify",
                "Generate an explanation before requesting independent verification.",
            )
            return

        question = self._current_question
        explanation = self._current_explanation
        explanation_id = self._current_explanation_id
        selected_provider = None if provider == "auto" else provider
        self.busy_changed.emit(True)
        self.status_changed.emit("Running independent verification...")

        worker = _BackgroundWorker(
            lambda: self._service.request_verification(
                question=question,
                explanation=explanation,
                explanation_id=explanation_id,
                provider=selected_provider,
            )
        )
        self._active_workers.append(worker)

        def _on_success(result: VerificationResult) -> None:
            self.verification_completed.emit(result)
            verdict = "Verified" if result.is_verified else "Issues Detected"
            self.status_changed.emit(f"Verification complete: {verdict}.")

        def _on_error_exc(exc: object) -> None:
            if isinstance(exc, AuthenticationError):
                self._handle_worker_auth_error(exc)
            if isinstance(exc, PracticeVisionError):
                self.error_occurred.emit(_classify_error_title(exc), exc.message)
            else:
                self.error_occurred.emit("Unexpected Error", str(exc))
            self.status_changed.emit("Verification failed.")

        def _on_done() -> None:
            self.busy_changed.emit(False)
            if worker in self._active_workers:
                self._active_workers.remove(worker)

        worker.signals.succeeded.connect(_on_success, Qt.ConnectionType.QueuedConnection)
        worker.signals.failed_exception.connect(_on_error_exc, Qt.ConnectionType.QueuedConnection)
        worker.signals.finished.connect(_on_done, Qt.ConnectionType.QueuedConnection)
        self._thread_pool.start(worker)

    def _handle_worker_auth_error(self, exc: AuthenticationError) -> None:
        reason = str(exc.details.get("reason") or "invalid").lower()
        self._pending_usage_retry = True
        self._usage_request_seq += 1
        state = (
            "auth_expired"
            if reason == "expired"
            else ("signed_out" if reason == "missing" else "auth_invalid")
        )
        self.usage_state_changed.emit(state, exc.message, None)
        self.auth_changed.emit(False, "")

    @Slot()
    @Slot(bool)
    def refresh_usage(self, user_initiated: bool = True) -> None:
        """Fetch cumulative backend AI token and cost usage on a background worker."""
        client = self._service.backend_client
        if client.is_token_expired() and not client.has_refresh_token:
            client.clear_credentials()
            self.auth_changed.emit(False, "")
            self._pending_usage_retry = True
            msg = (
                "Your session token has expired. Sign in again to refresh cumulative API usage "
                "(local OCR and offline review remain available)."
            )
            self.usage_state_changed.emit("auth_expired", msg, None)
            self.status_changed.emit("Session token expired.")
            if user_initiated:
                self.error_occurred.emit("Session Expired", msg)
            return

        if not client.is_authenticated:
            self._pending_usage_retry = True
            msg = (
                "Sign in to the PracticeVision backend to view cumulative API usage. "
                "Local OCR and practice review remain available offline."
            )
            self.usage_state_changed.emit("signed_out", msg, None)
            self.status_changed.emit("Sign in required to view cumulative API usage.")
            if user_initiated and not self._sign_in_prompt_shown:
                self._sign_in_prompt_shown = True
                self.error_occurred.emit("Sign In Required", msg)
            return

        self._usage_request_seq += 1
        req_seq = self._usage_request_seq
        self.usage_state_changed.emit("loading", "Loading cumulative AI usage metrics...", None)
        worker = _BackgroundWorker(client.get_usage)
        self._active_workers.append(worker)

        def _on_success(summary: dict[str, Any]) -> None:
            if req_seq != self._usage_request_seq:
                return
            self._pending_usage_retry = False
            self.usage_updated.emit(summary)
            total_reqs = int(summary.get("total_requests", 0) or 0)
            state = "empty" if total_reqs == 0 else "ready"
            detail = (
                "No AI usage records recorded yet."
                if state == "empty"
                else (f"Usage: {total_reqs} reqs, {summary.get('total_tokens', 0)} tokens")
            )
            self.usage_state_changed.emit(state, detail, summary)
            self.status_changed.emit(detail)

        def _on_error_exc(exc: object) -> None:
            if req_seq != self._usage_request_seq:
                return
            if isinstance(exc, AuthenticationError):
                reason = str(exc.details.get("reason") or "invalid").lower()
                self.auth_changed.emit(False, "")
                self._pending_usage_retry = True
                if reason == "expired":
                    state, title = "auth_expired", "Session Expired"
                elif reason == "missing":
                    state, title = "signed_out", "Sign In Required"
                else:
                    state, title = "auth_invalid", "Invalid Session Token"
                self.usage_state_changed.emit(state, exc.message, None)
                self.status_changed.emit(f"{title}: {exc.message}")
                if user_initiated:
                    if reason == "missing":
                        if not self._sign_in_prompt_shown:
                            self._sign_in_prompt_shown = True
                            self.error_occurred.emit(title, exc.message)
                    else:
                        self.error_occurred.emit(title, exc.message)
                return

            if isinstance(exc, AuthorizationError):
                self.usage_state_changed.emit("forbidden", exc.message, None)
                self.status_changed.emit(f"Permission denied: {exc.message}")
                if user_initiated:
                    self.error_occurred.emit("Permission Denied", exc.message)
                return

            if isinstance(exc, BackendTimeoutError):
                self.usage_state_changed.emit("timeout", exc.message, None)
                self.status_changed.emit("Cumulative usage request timed out.")
                if user_initiated:
                    self.error_occurred.emit("Network Timeout", exc.message)
                return

            if isinstance(exc, BackendConnectionError):
                self.usage_state_changed.emit("offline", exc.message, None)
                self.status_changed.emit("Backend unavailable (local OCR remains active).")
                if user_initiated:
                    self.error_occurred.emit("Backend Unavailable", exc.message)
                return

            msg = exc.message if isinstance(exc, PracticeVisionError) else str(exc)
            self.usage_state_changed.emit("error", msg, None)
            self.status_changed.emit("Failed to load usage metrics.")
            if user_initiated:
                self.error_occurred.emit("Usage Error", msg)

        def _on_done() -> None:
            if worker in self._active_workers:
                self._active_workers.remove(worker)

        worker.signals.succeeded.connect(_on_success)
        worker.signals.failed_exception.connect(_on_error_exc)
        worker.signals.finished.connect(_on_done)
        self._thread_pool.start(worker)
