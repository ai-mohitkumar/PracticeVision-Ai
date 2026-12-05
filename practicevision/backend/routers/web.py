"""Web UI routes serving the self-contained PracticeVision AI browser dashboard."""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, RedirectResponse

from practicevision.core.exceptions import NotFoundError

router = APIRouter(tags=["Web UI"])

_WEB_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data: blob:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'"
)


def resolve_web_root() -> Path:
    """Resolve the bundled or repository web assets directory."""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "practicevision" / "backend" / "web")
            candidates.append(Path(meipass) / "web")
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / "practicevision" / "backend" / "web")
        candidates.append(exe_dir / "web")
    candidates.append(Path(__file__).resolve().parent.parent / "web")
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate
    return candidates[-1]


def _web_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = {"Content-Security-Policy": _WEB_CSP}
    if extra:
        headers.update(extra)
    return headers


@router.get("/", include_in_schema=False)
def web_dashboard() -> FileResponse:
    """Serve the PracticeVision AI web dashboard."""
    index_path = resolve_web_root() / "index.html"
    if not index_path.is_file():
        raise NotFoundError("Web dashboard assets were not found.")
    return FileResponse(index_path, media_type="text/html; charset=utf-8", headers=_web_headers())


@router.get("/app", include_in_schema=False)
def web_app_redirect() -> RedirectResponse:
    """Convenience redirect from /app to the root web dashboard."""
    return RedirectResponse(url="/", status_code=307)


@router.get("/static/{asset_name}", include_in_schema=False)
def web_static_asset(asset_name: str) -> FileResponse:
    """Serve allowed static CSS and JavaScript assets for the web dashboard."""
    allowed: dict[str, str] = {
        "styles.css": "text/css; charset=utf-8",
        "app.js": "application/javascript; charset=utf-8",
    }
    media_type = allowed.get(asset_name)
    if media_type is None:
        raise NotFoundError(f"Static asset '{asset_name}' not found.")

    asset_path = (resolve_web_root() / asset_name).resolve()
    if not asset_path.is_file():
        raise NotFoundError(f"Static asset '{asset_name}' not found.")
    return FileResponse(asset_path, media_type=media_type, headers=_web_headers())
