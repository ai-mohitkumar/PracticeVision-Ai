"""Core configuration, structured logging, and typed exceptions."""

from practicevision.core.config import AppSettings, get_settings
from practicevision.core.exceptions import (
    AdapterError,
    AuthenticationError,
    AuthorizationError,
    ConfigurationError,
    ImageValidationError,
    NotFoundError,
    OCREngineError,
    PayloadTooLargeError,
    PracticeVisionError,
    ProviderError,
    QuestionParseError,
    RateLimitError,
)
from practicevision.core.logging import configure_logging, get_logger

__all__ = [
    "AdapterError",
    "AppSettings",
    "AuthenticationError",
    "AuthorizationError",
    "ConfigurationError",
    "ImageValidationError",
    "NotFoundError",
    "OCREngineError",
    "PayloadTooLargeError",
    "PracticeVisionError",
    "ProviderError",
    "QuestionParseError",
    "RateLimitError",
    "configure_logging",
    "get_logger",
    "get_settings",
]
