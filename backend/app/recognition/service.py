"""Provider-independent recognition engine with configurable fallback."""

from app.config import Settings
from app.core.exceptions import (
    AppException,
    BadGatewayException,
    GatewayTimeoutException,
    ServiceUnavailableException,
)
from app.core.logging import get_logger
from app.recognition.base import (
    ProviderAuthError,
    ProviderTimeoutError,
    RecognitionProviderError,
)
from app.recognition.registry import ProviderRegistry
from app.recognition.schemas import RecognitionEngineOutcome

logger = get_logger("recognition.engine")


def _translate_provider_error(err: RecognitionProviderError) -> AppException:
    """Convert an internal provider error into a safe HTTP AppException."""
    if isinstance(err, ProviderAuthError):
        return BadGatewayException(
            message=f"Recognition provider '{err.provider}' authentication failed",
            error_code=err.error_code,
        )
    if isinstance(err, ProviderTimeoutError):
        return GatewayTimeoutException(
            message=f"Recognition provider '{err.provider}' timed out",
            error_code=err.error_code,
        )
    if err.http_status == 502:
        return BadGatewayException(
            message=err.message,
            error_code=err.error_code,
        )
    return ServiceUnavailableException(
        message=err.message,
        error_code=err.error_code,
    )


class RecognitionEngine:
    """Orchestrates primary and optional secondary music recognition providers."""

    def __init__(self, *, registry: ProviderRegistry, settings: Settings) -> None:
        self._registry = registry
        self._settings = settings

    def recognize_audio_sample(
        self,
        audio_bytes: bytes,
        *,
        filename: str = "sample.wav",
        mime_type: str = "audio/wav",
    ) -> RecognitionEngineOutcome:
        """Recognize an audio sample using primary provider and optional fallback."""
        candidates = self._registry.get_ordered_candidates(
            primary_name=self._settings.primary_recognition_provider,
            secondary_name=self._settings.secondary_recognition_provider,
            fallback_enabled=self._settings.recognition_fallback_enabled,
        )
        available = [provider for provider in candidates if provider.is_available()]
        if not available:
            raise ServiceUnavailableException(
                message="No music recognition providers are configured or available",
                error_code="NO_RECOGNITION_PROVIDERS",
            )

        last_error: RecognitionProviderError | None = None

        for idx, provider in enumerate(available):
            is_fallback = idx > 0
            try:
                result = provider.recognize(
                    audio_bytes,
                    filename=filename,
                    mime_type=mime_type,
                )
            except ProviderAuthError as exc:
                # Never treat invalid API credentials as a no-match or silently mask them
                logger.error("Authentication failure in provider=%s", provider.name)
                raise _translate_provider_error(exc) from exc
            except RecognitionProviderError as exc:
                last_error = exc
                logger.warning(
                    "Recoverable provider error from %s [%s]: %s",
                    provider.name,
                    exc.error_code,
                    exc.message,
                )
                if exc.recoverable and idx + 1 < len(available):
                    continue
                raise _translate_provider_error(exc) from exc

            if result.matched and result.matches:
                return RecognitionEngineOutcome(
                    status="matched",
                    provider=result.provider,
                    matches=result.matches,
                    fallback_used=is_fallback,
                )

            # Primary returned no_match; try secondary if available
            if idx + 1 < len(available):
                logger.info(
                    "Provider %s returned no_match; trying fallback provider %s",
                    provider.name,
                    available[idx + 1].name,
                )
                continue

            if last_error is not None:
                # An earlier provider failed and the last one returned no_match;
                # still return valid outcome from the healthy provider that responded.
                return RecognitionEngineOutcome(
                    status="no_match",
                    provider=result.provider,
                    matches=[],
                    fallback_used=is_fallback,
                )

            return RecognitionEngineOutcome(
                status="no_match",
                provider=result.provider,
                matches=[],
                fallback_used=is_fallback,
            )

        assert last_error is not None
        raise _translate_provider_error(last_error)
