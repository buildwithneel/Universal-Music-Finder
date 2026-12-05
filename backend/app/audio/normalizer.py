"""Audio normalization pipeline targeting 16 kHz mono signed 16-bit PCM WAV."""

from dataclasses import dataclass
from pathlib import Path
import shutil

from app.audio.extractor import (
    MediaProbeResult,
    MediaTools,
    extract_audio_to_wav,
    probe_media_file,
)
from app.config import Settings
from app.core.exceptions import PayloadTooLargeException, ValidationException


@dataclass(frozen=True)
class TargetAudioSpec:
    """Target normalized PCM WAV specification for downstream music recognition."""

    sample_rate: int
    channels: int
    codec: str


@dataclass(frozen=True)
class NormalizedAudioResult:
    """Metadata produced after normalizing or validating extracted audio."""

    output_path: Path
    duration_seconds: float
    sample_rate: int
    channels: int
    audio_codec: str
    file_size: int
    reencoded: bool


def get_target_audio_spec(settings: Settings) -> TargetAudioSpec:
    """Build the target audio normalization spec from application settings."""
    return TargetAudioSpec(
        sample_rate=settings.target_audio_sample_rate,
        channels=settings.target_audio_channels,
        codec=settings.target_audio_codec,
    )


def is_already_target_wav(
    probe: MediaProbeResult,
    target: TargetAudioSpec,
) -> bool:
    """Return True if the source is audio-only WAV already matching target parameters."""
    if probe.has_video or not probe.has_audio or probe.audio_stream is None:
        return False

    container_formats = {part.strip().lower() for part in probe.format_name.split(",")}
    if "wav" not in container_formats:
        return False

    stream = probe.audio_stream
    return (
        stream.codec_name == target.codec
        and stream.sample_rate == target.sample_rate
        and stream.channels == target.channels
    )


def normalize_to_wav(
    *,
    input_path: Path,
    output_path: Path,
    probe: MediaProbeResult,
    settings: Settings,
    tools: MediaTools,
) -> NormalizedAudioResult:
    """Normalize media to target WAV, skipping re-encoding if already compliant."""
    target = get_target_audio_spec(settings)

    if is_already_target_wav(probe, target):
        input_size = input_path.stat().st_size
        if input_size > settings.max_processed_audio_size_bytes:
            raise PayloadTooLargeException(
                message=(
                    f"Audio file exceeds maximum processed size of "
                    f"{settings.max_processed_audio_size_mb} MB"
                ),
                error_code="PROCESSED_AUDIO_TOO_LARGE",
            )
        shutil.copyfile(input_path, output_path)
        assert probe.audio_stream is not None
        return NormalizedAudioResult(
            output_path=output_path,
            duration_seconds=probe.duration_seconds,
            sample_rate=probe.audio_stream.sample_rate,
            channels=probe.audio_stream.channels,
            audio_codec=probe.audio_stream.codec_name,
            file_size=output_path.stat().st_size,
            reencoded=False,
        )

    extract_audio_to_wav(
        input_path=input_path,
        output_path=output_path,
        settings=settings,
        tools=tools,
        sample_rate=target.sample_rate,
        channels=target.channels,
        audio_codec=target.codec,
    )

    verified_probe = probe_media_file(output_path, settings=settings, tools=tools)
    if verified_probe.audio_stream is None:
        raise ValidationException(
            message="Normalized output did not contain a valid audio stream",
            error_code="INVALID_PROCESSED_AUDIO",
        )

    stream = verified_probe.audio_stream
    if (
        stream.codec_name != target.codec
        or stream.sample_rate != target.sample_rate
        or stream.channels != target.channels
    ):
        raise ValidationException(
            message="Normalized audio output did not match target format",
            error_code="INVALID_PROCESSED_AUDIO",
        )

    return NormalizedAudioResult(
        output_path=output_path,
        duration_seconds=verified_probe.duration_seconds,
        sample_rate=stream.sample_rate,
        channels=stream.channels,
        audio_codec=stream.codec_name,
        file_size=output_path.stat().st_size,
        reencoded=True,
    )
