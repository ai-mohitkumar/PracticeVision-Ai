"""Domain-specific typed exception hierarchy for PracticeVision AI."""

from typing import Any


class PracticeVisionError(Exception):
    """Base exception for all PracticeVision AI errors."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "PRACTICEVISION_ERROR",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.details = details or {}


class ConfigurationError(PracticeVisionError):
    """Raised when application configuration is missing or invalid."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, code="CONFIGURATION_ERROR", details=details)


class ImageValidationError(PracticeVisionError):
    """Raised when an imported screenshot fails format, size, or integrity checks."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, code="IMAGE_VALIDATION_ERROR", details=details)


class OCREngineError(PracticeVisionError):
    """Raised when OCR initialization or text extraction fails."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, code="OCR_ENGINE_ERROR", details=details)


class AdapterError(PracticeVisionError):
    """Raised when an assessment layout adapter encounters a processing error."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, code="ADAPTER_ERROR", details=details)


class QuestionParseError(PracticeVisionError):
    """Raised when OCR text cannot be parsed into a valid question structure."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, code="QUESTION_PARSE_ERROR", details=details)


class ProviderError(PracticeVisionError):
    """Raised when an AI provider request fails or returns invalid output."""

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code="PROVIDER_ERROR", details=details)
        self.retryable = retryable


class AuthenticationError(PracticeVisionError):
    """Raised when credentials or JWT tokens are missing, invalid, or expired."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, code="AUTHENTICATION_ERROR", details=details)


class AuthorizationError(PracticeVisionError):
    """Raised when an authenticated user lacks access to a resource."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, code="AUTHORIZATION_ERROR", details=details)


class RateLimitError(PracticeVisionError):
    """Raised when a client exceeds the configured API rate limit."""

    def __init__(
        self,
        message: str = "Rate limit exceeded. Please retry later.",
        *,
        retry_after_seconds: int = 60,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code="RATE_LIMIT_EXCEEDED", details=details)
        self.retry_after_seconds = retry_after_seconds


class PayloadTooLargeError(PracticeVisionError):
    """Raised when request payload size exceeds configured limits."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, code="PAYLOAD_TOO_LARGE", details=details)


class NotFoundError(PracticeVisionError):
    """Raised when a requested resource does not exist."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, code="NOT_FOUND", details=details)
