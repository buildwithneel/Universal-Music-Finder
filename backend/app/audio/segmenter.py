"""Audio segmentation service for slicing normalized WAV files into recognition windows."""

from dataclasses import dataclass
import io
from pathlib import Path
import wave

from app.config import Settings
from app.core.exceptions import ValidationException


@dataclass(frozen=True)
class AudioSegmentSpec:
    """Metadata describing a single recognition window in the original audio timeline."""

    index: int
    start_time: float
    end_time: float
    duration_seconds: float
    start_frame: int
    frame_count: int
    is_partial: bool


@dataclass(frozen=True)
class WavMetadata:
    """Validated WAV header metadata used for frame-accurate slicing."""

    channels: int
    sample_width: int
    sample_rate: int
    total_frames: int
    duration_seconds: float


def inspect_wav_file(wav_path: Path) -> WavMetadata:
    """Inspect a WAV file header without loading audio samples into memory."""
    try:
        with wave.open(str(wav_path), "rb") as wf:
            params = wf.getparams()
    except (wave.Error, EOFError, OSError) as exc:
        raise ValidationException(
            message="Processed audio file is not a valid WAV stream",
            error_code="INVALID_AUDIO_STREAM",
        ) from exc

    if (
        params.nchannels <= 0
        or params.sampwidth <= 0
        or params.framerate <= 0
        or params.nframes <= 0
    ):
        raise ValidationException(
            message="Audio file contains no usable audio frames",
            error_code="EMPTY_AUDIO_STREAM",
        )

    duration = params.nframes / float(params.framerate)
    return WavMetadata(
        channels=params.nchannels,
        sample_width=params.sampwidth,
        sample_rate=params.framerate,
        total_frames=params.nframes,
        duration_seconds=duration,
    )


def build_segment_plan(
    *,
    total_frames: int,
    sample_rate: int,
    window_seconds: float,
    overlap_seconds: float = 0.0,
    interval_seconds: float | None = None,
    min_segment_duration_seconds: float = 1.0,
    max_segments: int = 60,
) -> list[AudioSegmentSpec]:
    """Build frame-accurate recognition windows covering the full audio timeline."""
    if total_frames <= 0 or sample_rate <= 0:
        raise ValidationException(
            message="Audio file contains no usable audio frames",
            error_code="EMPTY_AUDIO_STREAM",
        )
    if window_seconds <= 0:
        raise ValidationException(
            message="Segment window duration must be positive",
            error_code="INVALID_SEGMENT_CONFIG",
        )
    if overlap_seconds < 0 or overlap_seconds >= window_seconds:
        raise ValidationException(
            message="Segment overlap must be non-negative and smaller than window duration",
            error_code="INVALID_SEGMENT_CONFIG",
        )

    step_seconds = (
        interval_seconds if interval_seconds is not None else (window_seconds - overlap_seconds)
    )
    if step_seconds <= 0:
        raise ValidationException(
            message="Segment step interval must be positive",
            error_code="INVALID_SEGMENT_CONFIG",
        )

    total_duration = total_frames / float(sample_rate)
    window_frames = max(1, int(round(window_seconds * sample_rate)))
    step_frames = max(1, int(round(step_seconds * sample_rate)))
    min_tail_frames = max(1, int(round(min_segment_duration_seconds * sample_rate)))

    segments: list[AudioSegmentSpec] = []
    start_frame = 0
    prev_end_frame = 0
    idx = 0

    while start_frame < total_frames:
        end_frame = min(total_frames, start_frame + window_frames)
        frame_count = end_frame - start_frame
        uncovered_frames = end_frame - prev_end_frame
        duration = frame_count / float(sample_rate)

        # Skip tiny partial trailing fragments (< min_segment_duration_seconds of new audio)
        # on multi-segment files, while always preserving short single-segment files.
        if idx > 0 and (frame_count < min_tail_frames or uncovered_frames < min_tail_frames):
            break

        segments.append(
            AudioSegmentSpec(
                index=idx,
                start_time=round(start_frame / float(sample_rate), 3),
                end_time=round(end_frame / float(sample_rate), 3),
                duration_seconds=round(duration, 3),
                start_frame=start_frame,
                frame_count=frame_count,
                is_partial=frame_count < window_frames,
            )
        )
        prev_end_frame = end_frame

        if len(segments) > max_segments:
            raise ValidationException(
                message=(
                    f"Audio requires more than the maximum allowed {max_segments} "
                    "recognition segments"
                ),
                error_code="SEGMENT_LIMIT_EXCEEDED",
            )

        if end_frame >= total_frames:
            break

        start_frame += step_frames
        idx += 1

    if not segments and total_duration > 0:
        segments.append(
            AudioSegmentSpec(
                index=0,
                start_time=0.0,
                end_time=round(total_duration, 3),
                duration_seconds=round(total_duration, 3),
                start_frame=0,
                frame_count=total_frames,
                is_partial=True,
            )
        )

    return segments


def read_segment_wav_bytes(wav_path: Path, segment: AudioSegmentSpec) -> bytes:
    """Seek directly to segment.start_frame and return a valid standalone WAV clip."""
    try:
        with wave.open(str(wav_path), "rb") as src:
            params = src.getparams()
            if segment.start_frame < 0 or segment.start_frame >= params.nframes:
                raise ValidationException(
                    message="Segment boundary falls outside audio duration",
                    error_code="INVALID_SEGMENT_BOUNDARY",
                )
            available = params.nframes - segment.start_frame
            frames_to_read = min(segment.frame_count, available)
            if frames_to_read <= 0:
                raise ValidationException(
                    message="Segment contains zero audio frames",
                    error_code="EMPTY_AUDIO_STREAM",
                )
            src.setpos(segment.start_frame)
            raw_frames = src.readframes(frames_to_read)
    except wave.Error as exc:
        raise ValidationException(
            message="Failed to read audio segment frames",
            error_code="INVALID_AUDIO_STREAM",
        ) from exc

    out_buf = io.BytesIO()
    with wave.open(out_buf, "wb") as dst:
        dst.setnchannels(params.nchannels)
        dst.setsampwidth(params.sampwidth)
        dst.setframerate(params.framerate)
        dst.writeframes(raw_frames)
    return out_buf.getvalue()


def trim_wav_bytes_to_duration(wav_bytes: bytes, max_duration_seconds: float) -> bytes:
    """Trim an in-memory WAV clip to at most max_duration_seconds if longer."""
    if max_duration_seconds <= 0:
        return wav_bytes
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as src:
            params = src.getparams()
            max_frames = max(1, int(round(max_duration_seconds * params.framerate)))
            if params.nframes <= max_frames:
                return wav_bytes
            raw_frames = src.readframes(max_frames)
    except wave.Error:
        return wav_bytes

    out_buf = io.BytesIO()
    with wave.open(out_buf, "wb") as dst:
        dst.setnchannels(params.nchannels)
        dst.setsampwidth(params.sampwidth)
        dst.setframerate(params.framerate)
        dst.writeframes(raw_frames)
    return out_buf.getvalue()


def plan_segments_for_wav(wav_path: Path, settings: Settings) -> list[AudioSegmentSpec]:
    """Inspect WAV metadata and compute recognition segments using configured limits."""
    meta = inspect_wav_file(wav_path)
    return build_segment_plan(
        total_frames=meta.total_frames,
        sample_rate=meta.sample_rate,
        window_seconds=settings.segment_window_seconds,
        overlap_seconds=settings.segment_overlap_seconds,
        interval_seconds=settings.segment_interval_seconds,
        min_segment_duration_seconds=settings.min_segment_duration_seconds,
        max_segments=settings.max_recognition_segments,
    )
