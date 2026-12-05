"""Provider-independent music recognition interface and error hierarchy."""

from abc import ABC, abstractmethod

from app.recognition.schemas import ProviderRecognitionResult


class RecognitionProviderError(Exception):
    """Base error raised by external music recognition providers."""

    def __init__(
        self,
        *,
        provider: str,
        message: str,
        error_code: str,
        recoverable: bool = True,
        http_status: int = 503,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.message = message
        self.error_code = error_code
        self.recoverable = recoverable
        self.http_status = http_status


class ProviderUnavailableError(RecognitionProviderError):
    """Raised when a provider is unconfigured or unreachable."""

    def __init__(self, provider: str, message: str = "Provider is unavailable") -> None:
        super().__init__(
            provider=provider,
            message=message,
            error_code="PROVIDER_UNAVAILABLE",
            recoverable=True,
            http_status=503,
        )


class ProviderAuthError(RecognitionProviderError):
    """Raised when provider API credentials are rejected."""

    def __init__(
        self,
        provider: str,
        message: str = "Provider authentication failed",
    ) -> None:
        super().__init__(
            provider=provider,
            message=message,
            error_code="PROVIDER_AUTH_ERROR",
            recoverable=False,
            http_status=502,
        )


class ProviderRateLimitError(RecognitionProviderError):
    """Raised when a provider rejects a request due to rate or quota limits."""

    def __init__(
        self,
        provider: str,
        message: str = "Provider rate limit exceeded",
    ) -> None:
        super().__init__(
            provider=provider,
            message=message,
            error_code="PROVIDER_RATE_LIMITED",
            recoverable=True,
            http_status=503,
        )


class ProviderTimeoutError(RecognitionProviderError):
    """Raised when a provider request exceeds the configured timeout."""

    def __init__(
        self,
        provider: str,
        message: str = "Provider request timed out",
    ) -> None:
        super().__init__(
            provider=provider,
            message=message,
            error_code="PROVIDER_TIMEOUT",
            recoverable=True,
            http_status=504,
        )


class ProviderOutageError(RecognitionProviderError):
    """Raised when a provider experiences a transient outage or 5xx error."""

    def __init__(
        self,
        provider: str,
        message: str = "Provider service outage",
    ) -> None:
        super().__init__(
            provider=provider,
            message=message,
            error_code="PROVIDER_OUTAGE",
            recoverable=True,
            http_status=503,
        )


class ProviderResponseError(RecognitionProviderError):
    """Raised when a provider returns a malformed or unexpected response."""

    def __init__(
        self,
        provider: str,
        message: str = "Malformed response from recognition provider",
    ) -> None:
        super().__init__(
            provider=provider,
            message=message,
            error_code="PROVIDER_INVALID_RESPONSE",
            recoverable=True,
            http_status=502,
        )


class MusicRecognitionProvider(ABC):
    """Abstract base class for pluggable external music recognition providers."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Canonical lowercase identifier for this provider."""

    @property
    def max_clip_duration_seconds(self) -> float | None:
        """Optional maximum clip duration supported per API request (in seconds)."""
        return None

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if required provider credentials and configuration are present."""

    @abstractmethod
    def recognize(
        self,
        audio_bytes: bytes,
        *,
        filename: str = "sample.wav",
        mime_type: str = "audio/wav",
    ) -> ProviderRecognitionResult:
        """Identify music from an audio sample and return normalized matches."""
