"""Audio loudness, clipping, duration, and noise-floor quality analysis."""

from dataclasses import dataclass
import math

import numpy as np


@dataclass(frozen=True)
class AudioQualityMetrics:
    """Objective audio signal quality and loudness metrics."""

    duration_seconds: float
    sample_rate: int
    channels: int
    peak_dbfs: float
    rms_dbfs: float
    crest_factor_db: float
    clipping_ratio: float
    clipping_detected: bool
    estimated_noise_floor_dbfs: float
    estimated_snr_db: float


def _to_dbfs(linear_amplitude: float) -> float:
    clamped = max(linear_amplitude, 1e-9)
    return round(20.0 * math.log10(clamped), 3)


def analyze_audio_quality(samples: np.ndarray, sample_rate: int) -> AudioQualityMetrics:
    """Compute duration, loudness, clipping ratio, and frame-based noise floor estimates."""
    if samples.ndim == 1:
        mono = samples.astype(np.float64, copy=False)
        channels = 1
    else:
        channels = int(samples.shape[1])
        mono = np.mean(samples, axis=1, dtype=np.float64)

    total_samples = int(mono.shape[0])
    duration_seconds = round(total_samples / float(sample_rate), 3)

    abs_all = np.abs(samples)
    peak_linear = float(np.max(abs_all))
    rms_linear = float(np.sqrt(np.mean(np.square(mono))))

    peak_dbfs = _to_dbfs(peak_linear)
    rms_dbfs = _to_dbfs(rms_linear)
    crest_factor_db = round(max(0.0, peak_dbfs - rms_dbfs), 3)

    clipping_ratio = round(float(np.mean(abs_all >= 0.999)), 6)
    clipping_detected = clipping_ratio > 0.0

    # Estimate noise floor from 50 ms frame RMS percentiles
    frame_size = max(1, int(0.05 * sample_rate))
    usable_len = (total_samples // frame_size) * frame_size
    if usable_len >= frame_size * 2:
        frames = mono[:usable_len].reshape(-1, frame_size)
        frame_rms = np.sqrt(np.mean(np.square(frames), axis=1))
        frame_db = 20.0 * np.log10(np.maximum(frame_rms, 1e-9))
        noise_floor_db = round(float(np.percentile(frame_db, 10)), 3)
        active_db = float(np.percentile(frame_db, 75))
    else:
        noise_floor_db = rms_dbfs
        active_db = rms_dbfs

    estimated_snr_db = round(max(0.0, active_db - noise_floor_db), 3)

    return AudioQualityMetrics(
        duration_seconds=duration_seconds,
        sample_rate=sample_rate,
        channels=channels,
        peak_dbfs=peak_dbfs,
        rms_dbfs=rms_dbfs,
        crest_factor_db=crest_factor_db,
        clipping_ratio=clipping_ratio,
        clipping_detected=clipping_detected,
        estimated_noise_floor_dbfs=noise_floor_db,
        estimated_snr_db=estimated_snr_db,
    )
