"""Configurable Python-first audio preprocessing pipeline."""

from dataclasses import asdict, dataclass
import math
from pathlib import Path

import numpy as np
from scipy import signal
import soundfile as sf

from app.audio.denoiser import apply_optional_band_filters
from app.audio.waveform import AudioQualityMetrics, analyze_audio_quality
from app.config import Settings
from app.core.exceptions import ValidationException


@dataclass(frozen=True)
class PreprocessingResult:
    """Artifacts and signal metadata produced by audio preprocessing."""

    output_path: Path
    duration_seconds: float
    original_duration_seconds: float
    sample_rate: int
    channels: int
    trim_offset_seconds: float
    trimmed_leading_seconds: float
    trimmed_trailing_seconds: float
    is_mostly_silent: bool
    metrics_before: AudioQualityMetrics
    metrics_after: AudioQualityMetrics
    applied_transforms: list[str]

    def to_metadata_dict(self) -> dict:
        """Return JSON-serializable metadata safe for PostgreSQL JSONB storage."""
        return {
            "duration_seconds": self.duration_seconds,
            "original_duration_seconds": self.original_duration_seconds,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "trim_offset_seconds": self.trim_offset_seconds,
            "trimmed_leading_seconds": self.trimmed_leading_seconds,
            "trimmed_trailing_seconds": self.trimmed_trailing_seconds,
            "is_mostly_silent": self.is_mostly_silent,
            "applied_transforms": self.applied_transforms,
            "metrics_before": asdict(self.metrics_before),
            "metrics_after": asdict(self.metrics_after),
        }


def decode_audio_samples(input_path: Path) -> tuple[np.ndarray, int]:
    """Decode an audio file into float32 (N, C) samples and validate integrity."""
    try:
        samples, sample_rate = sf.read(str(input_path), dtype="float32", always_2d=True)
    except Exception as exc:
        raise ValidationException(
            message="Audio file could not be decoded for preprocessing",
            error_code="INVALID_AUDIO_STREAM",
        ) from exc

    if sample_rate <= 0 or samples.size == 0 or samples.shape[0] == 0:
        raise ValidationException(
            message="Audio file contains no usable audio samples",
            error_code="EMPTY_AUDIO_STREAM",
        )

    if not np.all(np.isfinite(samples)):
        raise ValidationException(
            message="Audio stream contains non-finite sample values",
            error_code="CORRUPTED_MEDIA",
        )

    return samples, int(sample_rate)


def convert_channels(samples: np.ndarray, target_channels: int) -> tuple[np.ndarray, bool]:
    """Convert mono/stereo/multi-channel audio to the configured target channel count."""
    current_channels = int(samples.shape[1])
    if current_channels == target_channels:
        return samples, False

    if target_channels == 1:
        mono = np.mean(samples, axis=1, keepdims=True, dtype=np.float32)
        return mono, True

    if target_channels == 2 and current_channels == 1:
        stereo = np.repeat(samples, 2, axis=1).astype(np.float32, copy=False)
        return stereo, True

    if target_channels == 2 and current_channels > 2:
        left_right = samples[:, :2].astype(np.float32, copy=True)
        return left_right, True

    return samples, False


def resample_audio(
    samples: np.ndarray,
    *,
    source_sr: int,
    target_sr: int,
) -> tuple[np.ndarray, bool]:
    """Resample audio using polyphase filtering when source and target rates differ."""
    if source_sr == target_sr:
        return samples, False

    gcd_val = math.gcd(source_sr, target_sr)
    up = target_sr // gcd_val
    down = source_sr // gcd_val
    resampled = signal.resample_poly(samples, up, down, axis=0).astype(np.float32)
    return resampled, True


def trim_leading_trailing_silence(
    samples: np.ndarray,
    *,
    sample_rate: int,
    silence_threshold_db: float,
    min_remaining_duration_seconds: float,
) -> tuple[np.ndarray, float, float, bool]:
    """Safely trim leading/trailing silence while recording exact timeline offsets."""
    total_samples = int(samples.shape[0])
    mono = np.mean(samples, axis=1, dtype=np.float64)

    frame_len = max(1, int(0.02 * sample_rate))
    num_frames = (total_samples + frame_len - 1) // frame_len

    active_indices: list[int] = []
    for frame_idx in range(num_frames):
        start = frame_idx * frame_len
        end = min(total_samples, start + frame_len)
        rms = float(np.sqrt(np.mean(np.square(mono[start:end]))))
        frame_db = 20.0 * math.log10(max(rms, 1e-9))
        if frame_db >= silence_threshold_db:
            active_indices.append(frame_idx)

    if not active_indices:
        return samples, 0.0, 0.0, True

    start_sample = active_indices[0] * frame_len
    end_sample = min(total_samples, (active_indices[-1] + 1) * frame_len)

    remaining_duration = (end_sample - start_sample) / float(sample_rate)
    if remaining_duration < min_remaining_duration_seconds:
        return samples, 0.0, 0.0, False

    if start_sample == 0 and end_sample == total_samples:
        return samples, 0.0, 0.0, False

    leading_trimmed = round(start_sample / float(sample_rate), 3)
    trailing_trimmed = round((total_samples - end_sample) / float(sample_rate), 3)
    return samples[start_sample:end_sample], leading_trimmed, trailing_trimmed, False


def peak_normalize_with_clipping_protection(
    samples: np.ndarray,
    *,
    target_peak_dbfs: float = -1.0,
) -> tuple[np.ndarray, bool]:
    """Normalize signal peak to target_peak_dbfs while strictly preventing clipping."""
    max_abs = float(np.max(np.abs(samples)))
    if max_abs <= 1e-7:
        return samples, False

    target_linear = min(0.999, 10.0 ** (target_peak_dbfs / 20.0))
    gain = target_linear / max_abs
    normalized = np.clip(samples * gain, -0.9999, 0.9999).astype(np.float32)
    return normalized, True


def preprocess_audio_file(
    input_path: Path,
    output_path: Path,
    *,
    settings: Settings,
) -> PreprocessingResult:
    """Run configurable non-destructive audio preprocessing and write PCM-16 WAV output."""
    samples, source_sr = decode_audio_samples(input_path)
    metrics_before = analyze_audio_quality(samples, source_sr)
    original_duration = metrics_before.duration_seconds

    applied_transforms: list[str] = []

    samples, ch_changed = convert_channels(samples, settings.preprocessing_target_channels)
    if ch_changed:
        applied_transforms.append(f"channels:{settings.preprocessing_target_channels}")

    samples, sr_changed = resample_audio(
        samples,
        source_sr=source_sr,
        target_sr=settings.preprocessing_target_sample_rate,
    )
    current_sr = settings.preprocessing_target_sample_rate if sr_changed else source_sr
    if sr_changed:
        applied_transforms.append(f"resample:{current_sr}Hz")

    samples, filter_transforms = apply_optional_band_filters(
        samples,
        sample_rate=current_sr,
        highpass_hz=settings.preprocessing_highpass_hz,
        lowpass_hz=settings.preprocessing_lowpass_hz,
    )
    applied_transforms.extend(filter_transforms)

    trimmed_leading = 0.0
    trimmed_trailing = 0.0
    is_mostly_silent = False
    if settings.preprocessing_trim_silence:
        samples, trimmed_leading, trimmed_trailing, is_mostly_silent = (
            trim_leading_trailing_silence(
                samples,
                sample_rate=current_sr,
                silence_threshold_db=settings.preprocessing_silence_threshold_db,
                min_remaining_duration_seconds=settings.preprocessing_min_remaining_duration_seconds,
            )
        )
        if trimmed_leading > 0 or trimmed_trailing > 0:
            applied_transforms.append("trim_silence")

    if settings.preprocessing_peak_normalize:
        samples, norm_applied = peak_normalize_with_clipping_protection(
            samples,
            target_peak_dbfs=settings.preprocessing_target_peak_dbfs,
        )
        if norm_applied:
            applied_transforms.append(
                f"peak_normalize:{settings.preprocessing_target_peak_dbfs:g}dBFS"
            )

    samples = np.clip(samples, -0.9999, 0.9999).astype(np.float32)
    metrics_after = analyze_audio_quality(samples, current_sr)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(output_path), samples, current_sr, subtype="PCM_16", format="WAV")

    return PreprocessingResult(
        output_path=output_path,
        duration_seconds=metrics_after.duration_seconds,
        original_duration_seconds=original_duration,
        sample_rate=current_sr,
        channels=int(samples.shape[1]),
        trim_offset_seconds=trimmed_leading,
        trimmed_leading_seconds=trimmed_leading,
        trimmed_trailing_seconds=trimmed_trailing,
        is_mostly_silent=is_mostly_silent,
        metrics_before=metrics_before,
        metrics_after=metrics_after,
        applied_transforms=applied_transforms,
    )
