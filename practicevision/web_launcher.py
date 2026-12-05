"""Launcher for running the PracticeVision AI web dashboard and backend API locally."""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
import webbrowser
from pathlib import Path

import httpx
import uvicorn
from dotenv import load_dotenv

from practicevision import __version__
from practicevision.backend.main import create_app
from practicevision.core.config import AppSettings, get_settings, resolve_user_data_dir
from practicevision.core.exceptions import PracticeVisionError
from practicevision.core.logging import configure_logging, get_logger
from practicevision.desktop.services.access_key import (
    AccessKeyStore,
    bootstrap_access_key_from_env,
)
from practicevision.desktop.services.device_identity import get_device_identity
from practicevision.desktop.services.session_store import (
    ActivationSessionStore,
    PersistedActivationSession,
)


def _find_dev_repo_root(start: Path) -> Path | None:
    """Return workspace root if executable lives under a local checkout's dist/ folder."""
    for ancestor in start.parents[:4]:
        if (ancestor / "pyproject.toml").is_file() and (ancestor / "practicevision").is_dir():
            return ancestor
    return None


def resolve_web_launcher_settings(
    env_file: Path | None = None,
    *,
    settings: AppSettings | None = None,
) -> AppSettings:
    """Load environment configuration and writable DB paths for script or EXE launches."""
    if settings is not None:
        return settings

    local_app_data = resolve_user_data_dir()

    candidates: list[Path] = []
    if env_file is not None:
        candidates.append(env_file)
    candidates.append(Path.cwd() / ".env")
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / ".env")
        repo_root = _find_dev_repo_root(exe_dir)
        if repo_root is not None:
            candidates.append(repo_root / ".env")
        candidates.append(local_app_data / ".env")
    else:
        repo_root = Path(__file__).resolve().parent.parent
        candidates.append(repo_root / ".env")
        candidates.append(local_app_data / ".env")

    chosen_env = next((p for p in candidates if p.is_file()), None)
    if chosen_env is not None:
        load_dotenv(chosen_env, override=False)

    cfg = AppSettings()
    if "DATABASE_URL" not in os.environ and cfg.database_url == "sqlite:///./practicevision.db":
        if chosen_env is not None and (chosen_env.parent / "practicevision.db").is_file():
            db_path = (chosen_env.parent / "practicevision.db").resolve()
            cfg.database_url = f"sqlite:///{db_path.as_posix()}"
        elif getattr(sys, "frozen", False):
            local_app_data.mkdir(parents=True, exist_ok=True)
            db_path = (local_app_data / "practicevision.db").resolve()
            cfg.database_url = f"sqlite:///{db_path.as_posix()}"
    if getattr(sys, "frozen", False) and not cfg.desktop_activation_session_path.is_absolute():
        local_app_data.mkdir(parents=True, exist_ok=True)
        cfg.desktop_activation_session_path = local_app_data / "activation_session.dpapi"
    if getattr(sys, "frozen", False) and not cfg.desktop_access_key_path.is_absolute():
        local_app_data.mkdir(parents=True, exist_ok=True)
        cfg.desktop_access_key_path = local_app_data / "access_key.json"
    return cfg


def _to_persisted_session(
    payload: dict[str, object],
    *,
    fallback_refresh: str | None = None,
) -> PersistedActivationSession:
    normalized = dict(payload)
    exp = normalized.get("expires_at")
    if exp is not None and not isinstance(exp, str):
        normalized["expires_at"] = exp.isoformat() if hasattr(exp, "isoformat") else str(exp)
    if not normalized.get("refresh_token") and fallback_refresh:
        normalized["refresh_token"] = fallback_refresh
    return PersistedActivationSession.model_validate(normalized)


def _validate_or_activate_web_session(
    app,
    cfg: AppSettings,
    *,
    provided_key: str | None,
    interactive: bool,
) -> bool:
    """Validate or redeem a license against the same authoritative backend DB."""
    container = app.state.container
    device_id, device_label = get_device_identity()
    act_store = ActivationSessionStore(cfg.desktop_activation_session_path)
    saved = act_store.load()

    with container.session_factory() as db:
        if provided_key:
            payload = container.activation_service.activate_device(
                db,
                activation_key=provided_key,
                device_id=device_id,
                device_label=device_label,
            )
            db.commit()
            act_store.save(_to_persisted_session(payload))
            return True

        if saved is not None:
            try:
                payload = container.activation_service.validate_session(
                    db,
                    activation_token=saved.activation_token,
                    device_id=device_id,
                )
                db.commit()
                act_store.save(_to_persisted_session(payload, fallback_refresh=saved.refresh_token))
                return True
            except PracticeVisionError as exc:
                db.rollback()
                act_store.clear()
                print(f"Saved activation invalid: {exc.message}", file=sys.stderr)

    if not interactive:
        return False

    import getpass

    entered = getpass.getpass("Enter PracticeVision activation key (PV-...): ")
    with container.session_factory() as db:
        payload = container.activation_service.activate_device(
            db,
            activation_key=entered,
            device_id=device_id,
            device_label=device_label,
        )
        db.commit()
        act_store.save(_to_persisted_session(payload))
    return True


def is_practicevision_running(base_url: str, *, timeout_seconds: float = 1.5) -> bool:
    """Check whether PracticeVision AI backend is already serving at base_url."""
    try:
        resp = httpx.get(f"{base_url}/api/v1/health", timeout=timeout_seconds)
        if resp.status_code != 200:
            return False
        payload = resp.json()
        return str(payload.get("status", "")).lower() == "ok"
    except (httpx.HTTPError, ValueError):
        return False


def wait_and_open_browser(
    base_url: str,
    *,
    timeout_seconds: float = 15.0,
    open_browser: bool = True,
) -> bool:
    """Wait until /api/v1/health responds, then open the web dashboard in the browser."""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if is_practicevision_running(base_url, timeout_seconds=1.0):
            if open_browser:
                webbrowser.open(f"{base_url}/")
            return True
        time.sleep(0.25)
    return False


def main(argv: list[str] | None = None) -> int:
    """Start the local FastAPI + Web Dashboard server and open it in the browser."""
    parser = argparse.ArgumentParser(
        description="Launch the PracticeVision AI web dashboard and local API server.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000).")
    parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="Optional explicit path to a .env configuration file.",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not open the default browser automatically.",
    )
    parser.add_argument(
        "--access-key",
        default=None,
        help="Optional startup access key when access lock is configured.",
    )
    parser.add_argument(
        "--activation-key",
        default=None,
        help="Optional license activation key validated against the shared backend database.",
    )
    parser.add_argument(
        "--require-activation",
        action="store_true",
        help="Require active backend license validation before launching the web server.",
    )
    parser.add_argument("--version", action="store_true", help="Print version and exit.")
    args = parser.parse_args(argv)

    if args.version:
        print(f"PracticeVision AI Web Launcher v{__version__}")
        return 0

    base_url = f"http://{args.host}:{args.port}"
    cfg = resolve_web_launcher_settings(args.env_file)
    if cfg is None:  # pragma: no cover - defensive fallback
        cfg = get_settings()

    key_store = AccessKeyStore(cfg.desktop_access_key_path)
    bootstrap_access_key_from_env(key_store)
    if key_store.is_configured() and (args.access_key is not None or sys.stdin.isatty()):
        import getpass

        candidate = (
            args.access_key
            if args.access_key is not None
            else getpass.getpass("Enter PracticeVision access key: ")
        )
        if not key_store.verify(candidate):
            print("Invalid access key. Exiting.", file=sys.stderr)
            return 1

    configure_logging(cfg.log_level, json_format=cfg.log_json, redact=cfg.redact_logs)
    logger = get_logger("web_launcher")

    app = create_app(cfg, init_schema=True)
    if args.require_activation or args.activation_key is not None:
        try:
            ok = _validate_or_activate_web_session(
                app,
                cfg,
                provided_key=args.activation_key,
                interactive=sys.stdin.isatty(),
            )
            if not ok:
                print(
                    "PracticeVision activation required. "
                    "Pass --activation-key or run interactively.",
                    file=sys.stderr,
                )
                return 1
        except PracticeVisionError as exc:
            print(f"Activation failed: {exc.message}", file=sys.stderr)
            return 1

    if is_practicevision_running(base_url):
        print(f"PracticeVision AI v{__version__} is already running at {base_url}/")
        if not args.no_browser:
            webbrowser.open(f"{base_url}/")
        return 0
    print(f"Starting PracticeVision AI Web App v{__version__} at {base_url}/")
    print(f"API Swagger Docs available at {base_url}/docs")
    print("Press Ctrl+C to stop the server.")
    logger.info("Launching PracticeVision Web App at %s", base_url)

    if not args.no_browser:
        opener = threading.Thread(
            target=wait_and_open_browser,
            args=(base_url,),
            kwargs={"timeout_seconds": 20.0, "open_browser": True},
            daemon=True,
        )
        opener.start()

    server = uvicorn.Server(
        uvicorn.Config(
            app=app,
            host=args.host,
            port=args.port,
            log_level=cfg.log_level.lower(),
        )
    )
    server.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
