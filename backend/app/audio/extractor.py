"""FFmpeg and FFprobe availability checks, media probing, and audio extraction."""

from dataclasses import dataclass
import json
import math
from pathlib import Path
import shutil
import subprocess

from app.config import Settings
from app.core.exceptions import (
    GatewayTimeoutException,
    PayloadTooLargeException,
    ServiceUnavailableException,
    ValidationException,
)
from app.core.logging import get_logger

logger = get_logger("audio.extractor")

_MAX_REASONABLE_SAMPLE_RATE = 384000
_MAX_REASONABLE_CHANNELS = 32


@dataclass(frozen=True)
class MediaTools:
    """Resolved executable paths for FFmpeg and FFprobe."""

    ffmpeg_path: str
    ffprobe_path: str


@dataclass(frozen=True)
class AudioStreamInfo:
    """Validated metadata for the primary audio stream."""

    codec_name: str
    sample_rate: int
    channels: int
    duration_seconds: float


@dataclass(frozen=True)
class MediaProbeResult:
    """Structured metadata parsed from FFprobe output."""

    format_name: str
    duration_seconds: float
    has_video: bool
    has_audio: bool
    audio_stream: AudioStreamInfo | None


def resolve_executable(configured_path: str) -> str | None:
    """Resolve an executable from PATH or an explicit local file path."""
    if not configured_path or not configured_path.strip():
        return None
    candidate = configured_path.strip()
    found_on_path = shutil.which(candidate)
    if found_on_path:
        return found_on_path
    explicit = Path(candidate)
    if explicit.is_file():
        return str(explicit)
    return None


def check_ffmpeg_tools(settings: Settings) -> MediaTools:
    """Verify that both FFmpeg and FFprobe executables are available."""
    ffmpeg_exec = resolve_executable(settings.ffmpeg_path)
    ffprobe_exec = resolve_executable(settings.ffprobe_path)
    if not ffmpeg_exec or not ffprobe_exec:
        missing = []
        if not ffmpeg_exec:
            missing.append("ffmpeg")
        if not ffprobe_exec:
            missing.append("ffprobe")
        raise ServiceUnavailableException(
            message=(
                f"Required media processing tool(s) unavailable: {', '.join(missing)}. "
                "Install FFmpeg and ensure both ffmpeg and ffprobe are on PATH."
            ),
            error_code="FFMPEG_UNAVAILABLE",
        )
    return MediaTools(ffmpeg_path=ffmpeg_exec, ffprobe_path=ffprobe_exec)


def _sanitize_stderr(stderr_text: str | None) -> str:
    """Return a bounded single-line summary of subprocess stderr for safe logging."""
    if not stderr_text:
        return ""
    compact = " ".join(stderr_text.strip().split())
    return compact[:400]


def run_media_subprocess(
    args: list[str],
    *,
    timeout_seconds: int,
    tool_name: str,
) -> subprocess.CompletedProcess[str]:
    """Execute FFmpeg/FFprobe safely via argument list without shell expansion."""
    try:
        return subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            shell=False,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ServiceUnavailableException(
            message=f"Required media processing binary '{tool_name}' was not found",
            error_code="FFMPEG_UNAVAILABLE",
        ) from exc
    except subprocess.TimeoutExpired as exc:
        logger.warning("%s subprocess timed out after %ds", tool_name, timeout_seconds)
        raise GatewayTimeoutException(
            message=f"{tool_name} execution timed out after {timeout_seconds} seconds",
            error_code="FFMPEG_TIMEOUT",
        ) from exc
    except OSError as exc:
        logger.error("Failed to launch %s subprocess: %s", tool_name, type(exc).__name__)
        raise ServiceUnavailableException(
            message=f"Failed to execute {tool_name} process",
            error_code="FFMPEG_EXECUTION_ERROR",
        ) from exc


def _parse_positive_float(raw_value: object) -> float | None:
    """Parse a finite positive float value if present."""
    if raw_value is None:
        return None
    try:
        parsed = float(str(raw_value))
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed) or parsed <= 0:
        return None
    return parsed


def _parse_positive_int(raw_value: object) -> int | None:
    """Parse a positive integer value if present."""
    if raw_value is None:
        return None
    try:
        parsed = int(str(raw_value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def probe_media_file(
    input_path: Path,
    *,
    settings: Settings,
    tools: MediaTools | None = None,
) -> MediaProbeResult:
    """Inspect a media file using FFprobe and validate streams and duration limits."""
    resolved_tools = tools or check_ffmpeg_tools(settings)
    args = [
        resolved_tools.ffprobe_path,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(input_path),
    ]
    result = run_media_subprocess(
        args,
        timeout_seconds=settings.ffmpeg_timeout_seconds,
        tool_name="ffprobe",
    )

    if result.returncode != 0:
        logger.warning(
            "FFprobe failed with code=%d: %s",
            result.returncode,
            _sanitize_stderr(result.stderr),
        )
        raise ValidationException(
            message="Media file could not be inspected or appears corrupted",
            error_code="CORRUPTED_MEDIA",
        )

    try:
        payload = json.loads(result.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise ValidationException(
            message="Invalid media metadata returned by FFprobe",
            error_code="CORRUPTED_MEDIA",
        ) from exc

    streams = payload.get("streams")
    fmt = payload.get("format")
    if not isinstance(streams, list) or not isinstance(fmt, dict) or not streams:
        raise ValidationException(
            message="Media file does not contain valid container streams",
            error_code="CORRUPTED_MEDIA",
        )

    has_video = any(
        isinstance(s, dict) and s.get("codec_type") == "video" for s in streams
    )
    audio_streams = [
        s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"
    ]
    if not audio_streams:
        raise ValidationException(
            message="Media file does not contain an audio stream",
            error_code="NO_AUDIO_STREAM",
        )

    primary_audio = audio_streams[0]
    codec_name = str(primary_audio.get("codec_name") or "").strip().lower()
    sample_rate = _parse_positive_int(primary_audio.get("sample_rate"))
    channels = _parse_positive_int(primary_audio.get("channels"))

    if (
        not codec_name
        or sample_rate is None
        or channels is None
        or sample_rate > _MAX_REASONABLE_SAMPLE_RATE
        or channels > _MAX_REASONABLE_CHANNELS
    ):
        raise ValidationException(
            message="Media file contains unsupported or invalid audio stream parameters",
            error_code="UNSUPPORTED_MEDIA_STREAM",
        )

    duration_seconds = _parse_positive_float(
        primary_audio.get("duration")
    ) or _parse_positive_float(fmt.get("duration"))
    if duration_seconds is None:
        raise ValidationException(
            message="Media file duration could not be determined or is invalid",
            error_code="INVALID_MEDIA_DURATION",
        )

    if duration_seconds > settings.max_media_duration_seconds:
        raise ValidationException(
            message=(
                f"Media duration ({duration_seconds:.2f}s) exceeds maximum allowed "
                f"limit of {settings.max_media_duration_seconds}s"
            ),
            error_code="MEDIA_DURATION_EXCEEDED",
        )

    format_name = str(fmt.get("format_name") or "").strip().lower()
    return MediaProbeResult(
        format_name=format_name,
        duration_seconds=duration_seconds,
        has_video=has_video,
        has_audio=True,
        audio_stream=AudioStreamInfo(
            codec_name=codec_name,
            sample_rate=sample_rate,
            channels=channels,
            duration_seconds=duration_seconds,
        ),
    )


def extract_audio_to_wav(
    *,
    input_path: Path,
    output_path: Path,
    settings: Settings,
    tools: MediaTools | None = None,
    sample_rate: int | None = None,
    channels: int | None = None,
    audio_codec: str | None = None,
) -> Path:
    """Extract and decode an audio track to normalized WAV using FFmpeg."""
    resolved_tools = tools or check_ffmpeg_tools(settings)
    target_sr = sample_rate or settings.target_audio_sample_rate
    target_ch = channels or settings.target_audio_channels
    target_codec = audio_codec or settings.target_audio_codec

    args = [
        resolved_tools.ffmpeg_path,
        "-y",
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(input_path),
        "-vn",
        "-sn",
        "-dn",
        "-acodec",
        target_codec,
        "-ar",
        str(target_sr),
        "-ac",
        str(target_ch),
        "-f",
        "wav",
        str(output_path),
    ]

    result = run_media_subprocess(
        args,
        timeout_seconds=settings.ffmpeg_timeout_seconds,
        tool_name="ffmpeg",
    )

    if result.returncode != 0:
        logger.warning(
            "FFmpeg extraction failed with code=%d: %s",
            result.returncode,
            _sanitize_stderr(result.stderr),
        )
        raise ValidationException(
            message="Failed to extract or normalize audio from media file",
            error_code="FFMPEG_PROCESSING_FAILED",
        )

    if not output_path.is_file() or output_path.stat().st_size == 0:
        raise ValidationException(
            message="Audio extraction produced an empty output file",
            error_code="EMPTY_PROCESSED_AUDIO",
        )

    output_size = output_path.stat().st_size
    if output_size > settings.max_processed_audio_size_bytes:
        raise PayloadTooLargeException(
            message=(
                f"Extracted audio exceeds maximum allowed size of "
                f"{settings.max_processed_audio_size_mb} MB"
            ),
            error_code="PROCESSED_AUDIO_TOO_LARGE",
        )

    return output_path
