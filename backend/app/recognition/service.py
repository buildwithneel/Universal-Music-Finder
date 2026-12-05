"""Provider-independent recognition engine with multi-segment orchestration and fallback."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
import threading
from typing import Any

from app.audio.segmenter import (
    AudioSegmentSpec,
    read_segment_wav_bytes,
    trim_wav_bytes_to_duration,
)
from app.config import Settings
from app.core.exceptions import (
    AppException,
    BadGatewayException,
    GatewayTimeoutException,
    ServiceUnavailableException,
)
from app.core.logging import get_logger
from app.ml.music_detection import (
    AudioSegmentClassifier,
    ModelWeightsUnavailableError,
    get_recognition_segment_classifier,
)
from app.recognition.base import (
    MusicRecognitionProvider,
    ProviderAuthError,
    ProviderTimeoutError,
    RecognitionProviderError,
)
from app.recognition.deduplicator import (
    deduplicate_matches,
    map_match_to_segment_timeline,
)
from app.recognition.registry import ProviderRegistry
from app.recognition.schemas import (
    MultiSegmentRecognitionOutcome,
    NormalizedTrackMatch,
    RecognitionEngineOutcome,
)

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


@dataclass(frozen=True)
class _SegmentOutcome:
    segment: AudioSegmentSpec
    status: str  # "matched", "no_match", "failed", "cancelled"
    provider: str | None = None
    matches: list[NormalizedTrackMatch] = ()  # type: ignore[assignment]
    error: AppException | None = None
    fallback_used: bool = False


class RecognitionEngine:
    """Orchestrates primary and optional secondary music recognition providers."""

    def __init__(
        self,
        *,
        registry: ProviderRegistry,
        settings: Settings,
        segment_classifier: AudioSegmentClassifier | None = None,
    ) -> None:
        self._registry = registry
        self._settings = settings
        self._segment_classifier = segment_classifier

    def _get_available_providers(self) -> list[MusicRecognitionProvider]:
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
        return available

    def recognize_audio_sample(
        self,
        audio_bytes: bytes,
        *,
        filename: str = "sample.wav",
        mime_type: str = "audio/wav",
        providers: list[MusicRecognitionProvider] | None = None,
    ) -> RecognitionEngineOutcome:
        """Recognize a single audio sample using primary provider and optional fallback."""
        available = providers if providers is not None else self._get_available_providers()
        last_error: RecognitionProviderError | None = None

        for idx, provider in enumerate(available):
            is_fallback = idx > 0
            clip_bytes = (
                trim_wav_bytes_to_duration(audio_bytes, provider.max_clip_duration_seconds)
                if provider.max_clip_duration_seconds is not None
                else audio_bytes
            )

            try:
                result = provider.recognize(
                    clip_bytes,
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

            if idx + 1 < len(available):
                logger.info(
                    "Provider %s returned no_match; trying fallback provider %s",
                    provider.name,
                    available[idx + 1].name,
                )
                continue

            return RecognitionEngineOutcome(
                status="no_match",
                provider=result.provider,
                matches=[],
                fallback_used=is_fallback,
            )

        assert last_error is not None
        raise _translate_provider_error(last_error)

    def _process_single_segment(
        self,
        *,
        wav_path: Path,
        segment: AudioSegmentSpec,
        available: list[MusicRecognitionProvider],
        cancel_event: threading.Event,
        timeline_offset_seconds: float = 0.0,
    ) -> _SegmentOutcome:
        if cancel_event.is_set():
            return _SegmentOutcome(segment=segment, status="cancelled")

        segment_bytes = read_segment_wav_bytes(wav_path, segment)
        try:
            outcome = self.recognize_audio_sample(
                segment_bytes,
                filename=f"segment_{segment.index}.wav",
                mime_type="audio/wav",
                providers=available,
            )
        except BadGatewayException as exc:
            if exc.error_code == "PROVIDER_AUTH_ERROR":
                cancel_event.set()
            return _SegmentOutcome(
                segment=segment,
                status="failed",
                error=exc,
            )
        except AppException as exc:
            return _SegmentOutcome(
                segment=segment,
                status="failed",
                error=exc,
            )

        mapped = [
            map_match_to_segment_timeline(
                match,
                segment,
                timeline_offset_seconds=timeline_offset_seconds,
            )
            for match in outcome.matches
        ]
        return _SegmentOutcome(
            segment=segment,
            status=outcome.status,
            provider=outcome.provider,
            matches=mapped,
            fallback_used=outcome.fallback_used,
        )

    def recognize_segments(
        self,
        *,
        wav_path: Path,
        segments: list[AudioSegmentSpec],
        cancel_event: threading.Event | None = None,
        timeline_offset_seconds: float = 0.0,
        segment_classifier: AudioSegmentClassifier | None = None,
    ) -> MultiSegmentRecognitionOutcome:
        """Recognize music across multiple segments with bounded concurrency and deduplication."""
        if not segments:
            raise ServiceUnavailableException(
                message="No audio segments available for recognition",
                error_code="EMPTY_AUDIO_STREAM",
            )

        available = self._get_available_providers()

        # Phase 3 intelligent segment filtering (optional & graceful fallback if ML unavailable)
        segments_to_recognize = list(segments)
        classification_summary: dict[str, Any] | None = None
        classifier = segment_classifier or self._segment_classifier
        if classifier is None and self._settings.ml_classification_enabled:
            classifier = get_recognition_segment_classifier(self._settings)

        if self._settings.ml_classification_enabled and classifier is not None:
            try:
                if not classifier.is_available():
                    raise ModelWeightsUnavailableError(
                        message=f"ML classifier '{classifier.model_name}' weights are unavailable"
                    )
                predictions = classifier.classify_wav_segments(
                    wav_path,
                    segments,
                    timeline_offset_seconds=timeline_offset_seconds,
                )
                label_counts = {"music": 0, "speech": 0, "mixed": 0, "silence": 0}
                for pred in predictions:
                    label_counts[pred.label] = label_counts.get(pred.label, 0) + 1

                segments_to_recognize = [
                    seg
                    for seg, pred in zip(segments, predictions)
                    if pred.recognition_recommended
                ]
                classification_summary = {
                    "enabled": True,
                    "fallback_to_unfiltered": False,
                    "model_name": classifier.model_name,
                    "model_version": classifier.model_version,
                    "confidence_supported": classifier.confidence_supported,
                    "device_used": predictions[0].device_used if predictions else "cpu",
                    "total_segments": len(segments),
                    "selected_for_recognition": len(segments_to_recognize),
                    "skipped_segments": len(segments) - len(segments_to_recognize),
                    "label_counts": label_counts,
                    "segments": [
                        {
                            "index": pred.segment_index,
                            "start_time": pred.start_time,
                            "end_time": pred.end_time,
                            "label": pred.label,
                            "confidence": pred.confidence,
                            "recognition_recommended": pred.recognition_recommended,
                        }
                        for pred in predictions
                    ],
                }
            except ModelWeightsUnavailableError as exc:
                logger.warning(
                    "Falling back to unfiltered recognition because ML model is unavailable: %s",
                    exc.message,
                )
                segments_to_recognize = list(segments)
                classification_summary = {
                    "enabled": True,
                    "fallback_to_unfiltered": True,
                    "reason": "model_unavailable",
                    "total_segments": len(segments),
                    "selected_for_recognition": len(segments),
                    "skipped_segments": 0,
                }
        else:
            classification_summary = {
                "enabled": self._settings.ml_classification_enabled,
                "fallback_to_unfiltered": self._settings.ml_classification_enabled,
                "reason": "disabled"
                if not self._settings.ml_classification_enabled
                else "model_unavailable",
                "total_segments": len(segments),
                "selected_for_recognition": len(segments),
                "skipped_segments": 0,
            }

        skipped_segments = len(segments) - len(segments_to_recognize)
        if not segments_to_recognize:
            return MultiSegmentRecognitionOutcome(
                status="no_match",
                provider=available[0].name,
                matches=[],
                total_segments=len(segments),
                processed_segments=0,
                failed_segments=0,
                skipped_segments=skipped_segments,
                fallback_used=False,
                classification_summary=classification_summary,
            )

        effective_cancel = cancel_event or threading.Event()
        max_workers = min(
            self._settings.max_concurrent_recognition_requests,
            len(segments_to_recognize),
        )

        results: list[_SegmentOutcome]
        if max_workers <= 1:
            results = [
                self._process_single_segment(
                    wav_path=wav_path,
                    segment=seg,
                    available=available,
                    cancel_event=effective_cancel,
                    timeline_offset_seconds=timeline_offset_seconds,
                )
                for seg in segments_to_recognize
            ]
        else:
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = [
                    executor.submit(
                        self._process_single_segment,
                        wav_path=wav_path,
                        segment=seg,
                        available=available,
                        cancel_event=effective_cancel,
                        timeline_offset_seconds=timeline_offset_seconds,
                    )
                    for seg in segments_to_recognize
                ]
                results = [future.result() for future in futures]

        auth_error = next(
            (
                r.error
                for r in results
                if r.error is not None and r.error.error_code == "PROVIDER_AUTH_ERROR"
            ),
            None,
        )
        if auth_error is not None:
            raise auth_error

        processed_segments = sum(1 for r in results if r.status in ("matched", "no_match"))
        failed_segments = sum(1 for r in results if r.status == "failed")
        fallback_used = any(r.fallback_used for r in results)

        if processed_segments == 0:
            first_error = next((r.error for r in results if r.error is not None), None)
            if first_error is not None:
                raise first_error
            raise ServiceUnavailableException(
                message="Recognition was cancelled before any segments completed",
                error_code="RECOGNITION_CANCELLED",
            )

        all_mapped_matches: list[NormalizedTrackMatch] = []
        used_providers: list[str] = []
        for r in results:
            if r.status == "matched":
                all_mapped_matches.extend(r.matches)
                if r.provider and r.provider not in used_providers:
                    used_providers.append(r.provider)
            elif r.status == "no_match" and r.provider and r.provider not in used_providers:
                if not all_mapped_matches:
                    used_providers.append(r.provider)

        deduped_matches = deduplicate_matches(
            all_mapped_matches,
            merge_gap_seconds=self._settings.recognition_dedup_gap_seconds,
        )

        if deduped_matches:
            match_providers: list[str] = []
            for m in deduped_matches:
                if m.provider not in match_providers:
                    match_providers.append(m.provider)
            provider_summary = ",".join(match_providers)[:64]
            return MultiSegmentRecognitionOutcome(
                status="matched",
                provider=provider_summary,
                matches=deduped_matches,
                total_segments=len(segments),
                processed_segments=processed_segments,
                failed_segments=failed_segments,
                skipped_segments=skipped_segments,
                fallback_used=fallback_used,
                classification_summary=classification_summary,
            )

        provider_summary = ",".join(used_providers)[:64] if used_providers else available[0].name
        return MultiSegmentRecognitionOutcome(
            status="no_match",
            provider=provider_summary,
            matches=[],
            total_segments=len(segments),
            processed_segments=processed_segments,
            failed_segments=failed_segments,
            skipped_segments=skipped_segments,
            fallback_used=fallback_used,
            classification_summary=classification_summary,
        )
