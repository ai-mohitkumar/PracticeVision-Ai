"""Desktop application entrypoint for PracticeVision AI."""

from __future__ import annotations

import argparse
import importlib
import sys
from pathlib import Path

from dotenv import load_dotenv
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from practicevision import __version__
from practicevision.core.config import AppSettings, get_settings, resolve_user_data_dir
from practicevision.core.exceptions import PracticeVisionError
from practicevision.core.logging import configure_logging, get_logger
from practicevision.desktop.main_window import MainWindow
from practicevision.desktop.services.access_key import (
    AccessKeyStore,
    bootstrap_access_key_from_env,
)
from practicevision.desktop.services.device_identity import get_device_identity
from practicevision.desktop.services.ocr_workflow import OCRWorkflowService
from practicevision.desktop.viewmodels.practice_vm import PracticeViewModel
from practicevision.desktop.widgets.access_key_dialog import AccessKeyDialog, ActivationDialog
from practicevision.desktop.widgets.theme import get_theme_stylesheet

_REQUIRED_MODULES: tuple[tuple[str, str], ...] = (
    ("PySide6", "PySide6 GUI toolkit"),
    ("cv2", "opencv-python-headless image processing"),
    ("PIL", "Pillow image codec support"),
    ("httpx", "httpx HTTP client"),
    ("pydantic_settings", "pydantic-settings configuration"),
)


def check_runtime_dependencies() -> list[str]:
    """Return human-readable descriptions of any missing required runtime modules."""
    missing: list[str] = []
    for mod_name, label in _REQUIRED_MODULES:
        try:
            importlib.import_module(mod_name)
        except ImportError as exc:
            missing.append(f"{label} ({mod_name}): {exc}")
    return missing


def resolve_packaged_settings(settings: AppSettings | None = None) -> AppSettings:
    """Resolve settings with writable user data paths when running from a PyInstaller bundle."""
    if settings is not None:
        return settings

    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        local_app_data = resolve_user_data_dir()
        env_candidates = [local_app_data / ".env", exe_dir / ".env"]
        env_file = next((p for p in env_candidates if p.exists()), None)
        if env_file is not None:
            load_dotenv(env_file, override=False)
        cfg = AppSettings()
        if not cfg.local_sessions_path.is_absolute():
            cfg.local_sessions_path = local_app_data / "local_sessions.json"
        if not cfg.desktop_session_path.is_absolute():
            cfg.desktop_session_path = local_app_data / "auth_session.dpapi"
        if not cfg.desktop_activation_session_path.is_absolute():
            cfg.desktop_activation_session_path = local_app_data / "activation_session.dpapi"
        if not cfg.desktop_access_key_path.is_absolute():
            cfg.desktop_access_key_path = local_app_data / "access_key.json"
        return cfg

    return get_settings()


def _find_icon_path() -> Path | None:
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "assets" / "practicevision.ico")
        candidates.append(Path(sys.executable).resolve().parent / "assets" / "practicevision.ico")
    repo_root = Path(__file__).resolve().parent.parent.parent
    candidates.append(repo_root / "packaging" / "assets" / "practicevision.ico")
    return next((p for p in candidates if p.exists()), None)


def create_application(
    argv: list[str] | None = None,
    *,
    settings: AppSettings | None = None,
) -> tuple[QApplication, MainWindow, PracticeViewModel]:
    """Build the QApplication, ViewModel, and MainWindow with dependency injection."""
    cfg = resolve_packaged_settings(settings)
    configure_logging(cfg.log_level, json_format=cfg.log_json, redact=cfg.redact_logs)
    logger = get_logger("desktop.app")
    logger.info(
        "Initializing %s desktop client v%s (env=%s)", cfg.app_name, __version__, cfg.app_env
    )

    app = QApplication.instance() or QApplication(argv or sys.argv)
    if isinstance(app, QApplication):
        app.setApplicationName(cfg.app_name)
        app.setApplicationVersion(__version__)
        icon_path = _find_icon_path()
        if icon_path is not None:
            app.setWindowIcon(QIcon(str(icon_path)))

    service = OCRWorkflowService(cfg)
    vm = PracticeViewModel(service)
    window = MainWindow(vm)
    return app, window, vm  # type: ignore[return-value]


def main(argv: list[str] | None = None) -> int:
    """Launch the PracticeVision AI desktop GUI or run diagnostics."""
    parser = argparse.ArgumentParser(prog="PracticeVisionAI")
    parser.add_argument("--version", action="store_true", help="Print version and exit.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate runtime dependencies and configuration without opening GUI.",
    )
    parser.add_argument(
        "--admin-dashboard",
        action="store_true",
        help="Open full multi-tab dashboard window (requires admin session or explicit flag).",
    )
    args, remaining = parser.parse_known_args(argv)

    if args.version:
        print(f"PracticeVision AI v{__version__}")
        return 0

    missing = check_runtime_dependencies()
    if missing:
        message = (
            "PracticeVision AI cannot start because required dependencies are missing:\n\n"
            + "\n".join(f"• {item}" for item in missing)
        )
        print(message, file=sys.stderr)
        if not args.check:
            qt_app = QApplication.instance() or QApplication(remaining)
            QMessageBox.critical(None, "Missing Dependencies", message)
            del qt_app
        return 1

    if args.check:
        cfg = resolve_packaged_settings()
        service = OCRWorkflowService(cfg)
        print(
            f"PracticeVision AI v{__version__} ready | "
            f"OCR engines={service.available_ocr_engines()} | "
            f"strategy={service.describe_ocr_strategy()} | "
            f"backend={cfg.backend_api_url}"
        )
        return 0

    app, window, vm = create_application(remaining)
    theme_qss = get_theme_stylesheet(vm.theme)

    key_store = AccessKeyStore(vm.service.settings.desktop_access_key_path)
    bootstrap_access_key_from_env(key_store)
    if key_store.is_configured():
        pin_dialog = AccessKeyDialog(key_store, theme_stylesheet=theme_qss)
        if pin_dialog.exec() != AccessKeyDialog.DialogCode.Accepted or not pin_dialog.unlocked:
            return 1

    device_id, device_label = get_device_identity()
    client = vm.service.backend_client
    initial_error = ""
    restored_session = None
    if client.load_activation_session() is not None:
        try:
            restored_session = client.validate_activation_session(device_id=device_id)
        except PracticeVisionError as exc:
            initial_error = ActivationDialog.format_activation_error(exc)

    if restored_session is None:
        act_dialog = ActivationDialog(
            client,
            device_id=device_id,
            device_label=device_label,
            initial_error=initial_error,
            theme_stylesheet=theme_qss,
        )
        if (
            act_dialog.exec() != ActivationDialog.DialogCode.Accepted
            or act_dialog.activation_session is None
        ):
            return 1
        restored_session = act_dialog.activation_session

    vm.set_activation_session(restored_session)
    window.overlay_window.refresh_admin_controls()
    if client.is_admin or args.admin_dashboard:
        window.show()
    else:
        # Regular users go straight from activation into the working overlay without full dashboard
        window.overlay_window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
