"""Structured logging with automatic secret and PII redaction."""

import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any

_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(nvapi-[A-Za-z0-9_-]{16,})"), "[REDACTED_NVIDIA_KEY]"),
    (re.compile(r"(sk-[A-Za-z0-9_-]{12,})"), "[REDACTED_API_KEY]"),
    (re.compile(r"(AIza[0-9A-Za-z_-]{25,})"), "[REDACTED_GEMINI_KEY]"),
    (re.compile(r"(AQ\.[0-9A-Za-z_-]{25,})"), "[REDACTED_GEMINI_KEY]"),
    (re.compile(r"(hf_[A-Za-z0-9]{16,})"), "[REDACTED_HF_TOKEN]"),
    (re.compile(r"(PV-[A-Za-z0-9]{4,}-[A-Za-z0-9-]{4,})"), "[REDACTED_ACTIVATION_KEY]"),
    (re.compile(r"(Bearer\s+[A-Za-z0-9\-._~+/]+=*)", re.IGNORECASE), "Bearer [REDACTED_TOKEN]"),
    (
        re.compile(r"([a-zA-Z0-9+_-]+://[^:\s/@]+:)[^@\s]+(@)"),
        r"\1[REDACTED_PASSWORD]\2",
    ),
    (
        re.compile(
            r"(?i)(x-goog-api-key|api[_-]?key|password|secret|token|authorization)\s*[:=]\s*(['\"]?)[^\s,'\"]+\2"
        ),
        r"\1=[REDACTED]",
    ),
)


def redact_sensitive_text(text: str) -> str:
    """Redact common API keys, bearer tokens, and secret key-value pairs from text."""
    result = text
    for pattern, replacement in _REDACTION_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


class RedactingFilter(logging.Filter):
    """Logging filter that scrubs sensitive strings from formatted log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            formatted = record.getMessage()
            record.msg = redact_sensitive_text(formatted)
            record.args = None
        except Exception:
            if isinstance(record.msg, str):
                record.msg = redact_sensitive_text(record.msg)
        return True


class JsonLogFormatter(logging.Formatter):
    """Compact structured JSON log formatter."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(
    level: str = "INFO",
    *,
    json_format: bool = False,
    redact: bool = True,
) -> None:
    """Configure root logging for PracticeVision AI."""
    root = logging.getLogger("practicevision")
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    root.handlers.clear()

    handler = logging.StreamHandler(sys.stdout)
    if json_format:
        handler.setFormatter(JsonLogFormatter())
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s | %(levelname)-8s | %(name)s | %(message)s")
        )

    if redact:
        handler.addFilter(RedactingFilter())

    root.addHandler(handler)
    root.propagate = False


def get_logger(name: str) -> logging.Logger:
    """Return a namespaced logger under practicevision."""
    if name.startswith("practicevision"):
        return logging.getLogger(name)
    return logging.getLogger(f"practicevision.{name}")
