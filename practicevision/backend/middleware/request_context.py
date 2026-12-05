"""FastAPI middleware for request IDs, structured access logging, and payload limits."""

from __future__ import annotations

import ipaddress
import re
import time
import uuid
from collections.abc import Sequence

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from practicevision.core.logging import get_logger

logger = get_logger("backend.http")

_SAFE_REQ_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{8,64}$")


def resolve_client_ip(
    request: Request,
    *,
    trusted_proxy_headers: bool = False,
    trusted_networks: Sequence[ipaddress.IPv4Network | ipaddress.IPv6Network] = (),
) -> str:
    """Resolve client IP safely, honoring X-Forwarded-For only from trusted proxy peers."""
    peer_host = request.client.host if request.client else "unknown"
    if not trusted_proxy_headers:
        return peer_host

    try:
        peer_addr = ipaddress.ip_address(peer_host)
    except ValueError:
        return peer_host

    if not any(peer_addr in net for net in trusted_networks):
        return peer_host

    forwarded = request.headers.get("X-Forwarded-For", "").strip()
    if forwarded:
        candidate = forwarded.split(",")[0].strip()
        try:
            ipaddress.ip_address(candidate)
            return candidate
        except ValueError:
            return peer_host
    return peer_host


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Assigns X-Request-ID, enforces max payload size, and logs request summaries."""

    def __init__(
        self,
        app,  # type: ignore[no-untyped-def]
        *,
        max_payload_bytes: int,
        max_upload_bytes: int = 10 * 1024 * 1024,
        trusted_proxy_headers: bool = False,
        trusted_networks: Sequence[ipaddress.IPv4Network | ipaddress.IPv6Network] = (),
    ) -> None:
        super().__init__(app)
        self._max_payload_bytes = max_payload_bytes
        self._max_upload_bytes = max_upload_bytes
        self._trusted_proxy_headers = trusted_proxy_headers
        self._trusted_networks = list(trusted_networks)

    def _client_ip(self, request: Request) -> str:
        return resolve_client_ip(
            request,
            trusted_proxy_headers=self._trusted_proxy_headers,
            trusted_networks=self._trusted_networks,
        )

    async def dispatch(
        self,
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        incoming_id = request.headers.get("X-Request-ID", "").strip()
        request_id = incoming_id if _SAFE_REQ_ID_RE.match(incoming_id) else str(uuid.uuid4())
        request.state.request_id = request_id

        content_type = request.headers.get("content-type", "").lower()
        is_multipart = "multipart/form-data" in content_type or request.url.path.endswith("/ocr")
        limit = self._max_upload_bytes if is_multipart else self._max_payload_bytes

        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) > limit:
                    return JSONResponse(
                        status_code=413,
                        headers={"X-Request-ID": request_id},
                        content={
                            "error": {
                                "code": "PAYLOAD_TOO_LARGE",
                                "message": f"Request body exceeds {limit} bytes limit.",
                                "request_id": request_id,
                                "details": {"max_bytes": limit},
                            }
                        },
                    )
            except ValueError:
                pass

        started = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        response.headers["X-Request-ID"] = request_id
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Cache-Control", "no-store")
        client_ip = self._client_ip(request)
        log_line = "request_id=%s client_ip=%s method=%s path=%s status=%d duration_ms=%.2f"
        if response.status_code >= 500:
            logger.error(
                "ALERT_BACKEND_5XX " + log_line,
                request_id,
                client_ip,
                request.method,
                request.url.path,
                response.status_code,
                elapsed_ms,
            )
        elif response.status_code in (401, 403, 429):
            alert_tag = (
                "ALERT_RATE_LIMIT"
                if response.status_code == 429
                else "ALERT_ACTIVATION_AUTH_FAILURE"
                if "/activation" in request.url.path
                else "ALERT_AUTH_FAILURE"
            )
            logger.warning(
                alert_tag + " " + log_line,
                request_id,
                client_ip,
                request.method,
                request.url.path,
                response.status_code,
                elapsed_ms,
            )
        else:
            logger.info(
                log_line,
                request_id,
                client_ip,
                request.method,
                request.url.path,
                response.status_code,
                elapsed_ms,
            )
        return response
