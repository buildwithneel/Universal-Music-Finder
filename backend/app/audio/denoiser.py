"""Optional non-destructive frequency filtering for audio preprocessing."""

import numpy as np
from scipy import signal

from app.core.exceptions import ValidationException


def apply_optional_band_filters(
    samples: np.ndarray,
    *,
    sample_rate: int,
    highpass_hz: float | None = None,
    lowpass_hz: float | None = None,
) -> tuple[np.ndarray, list[str]]:
    """Apply optional Butterworth high-pass and/or low-pass filters when configured."""
    if highpass_hz is None and lowpass_hz is None:
        return samples, []

    nyquist = sample_rate / 2.0
    if highpass_hz is not None and highpass_hz >= nyquist:
        raise ValidationException(
            message=f"High-pass cutoff ({highpass_hz} Hz) must be below Nyquist ({nyquist} Hz)",
            error_code="INVALID_FILTER_CONFIG",
        )
    if lowpass_hz is not None and lowpass_hz >= nyquist:
        raise ValidationException(
            message=f"Low-pass cutoff ({lowpass_hz} Hz) must be below Nyquist ({nyquist} Hz)",
            error_code="INVALID_FILTER_CONFIG",
        )
    if highpass_hz is not None and lowpass_hz is not None and highpass_hz >= lowpass_hz:
        raise ValidationException(
            message="High-pass cutoff frequency must be lower than low-pass cutoff",
            error_code="INVALID_FILTER_CONFIG",
        )

    filtered = samples.astype(np.float64, copy=True)
    applied: list[str] = []

    if highpass_hz is not None:
        sos = signal.butter(4, highpass_hz, btype="highpass", fs=sample_rate, output="sos")
        filtered = (
            signal.sosfiltfilt(sos, filtered, axis=0)
            if filtered.shape[0] > 30
            else signal.sosfilt(sos, filtered, axis=0)
        )
        applied.append(f"highpass:{highpass_hz:g}Hz")

    if lowpass_hz is not None:
        sos = signal.butter(4, lowpass_hz, btype="lowpass", fs=sample_rate, output="sos")
        filtered = (
            signal.sosfiltfilt(sos, filtered, axis=0)
            if filtered.shape[0] > 30
            else signal.sosfilt(sos, filtered, axis=0)
        )
        applied.append(f"lowpass:{lowpass_hz:g}Hz")

    return np.clip(filtered, -0.9999, 0.9999).astype(np.float32), applied
