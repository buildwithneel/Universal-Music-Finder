"""Hardware detection, device resolution, and frame-seeked audio segment loading for ML."""

from dataclasses import dataclass
import math
from pathlib import Path
import wave

import numpy as np
from scipy import signal
import soundfile as sf
import torch

from app.audio.segmenter import AudioSegmentSpec
from app.core.exceptions import ServiceUnavailableException, ValidationException


@dataclass(frozen=True)
class HardwareCapabilities:
    """Summary of CPU/GPU availability detected at runtime."""

    cpu_count: int
    cuda_available: bool
    cuda_device_count: int
    cuda_device_name: str | None
    torch_version: str


def detect_hardware_capabilities() -> HardwareCapabilities:
    """Inspect runtime CPU and CUDA GPU availability without assuming CUDA exists."""
    import os

    cuda_ok = bool(torch.cuda.is_available())
    device_count = int(torch.cuda.device_count()) if cuda_ok else 0
    device_name = torch.cuda.get_device_name(0) if cuda_ok and device_count > 0 else None
    return HardwareCapabilities(
        cpu_count=os.cpu_count() or 1,
        cuda_available=cuda_ok,
        cuda_device_count=device_count,
        cuda_device_name=device_name,
        torch_version=str(torch.__version__),
    )


def resolve_torch_device(requested_device: str = "auto") -> torch.device:
    """Resolve PyTorch device cleanly with CPU fallback and optional CUDA acceleration."""
    normalized = (requested_device or "auto").strip().lower()
    if normalized == "cpu":
        return torch.device("cpu")
    if normalized == "cuda":
        if not torch.cuda.is_available():
            raise ServiceUnavailableException(
                message="CUDA GPU execution was requested, but no compatible GPU runtime is available",
                error_code="ML_CUDA_UNAVAILABLE",
            )
        return torch.device("cuda")
    if normalized == "auto":
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")
    raise ValidationException(
        message=f"Unsupported ML device configuration '{requested_device}'",
        error_code="INVALID_ML_DEVICE",
    )


def compute_rms_dbfs(waveform: np.ndarray) -> float:
    """Compute segment RMS loudness in dBFS for mono or multi-channel audio."""
    if waveform.size == 0:
        return -120.0
    rms = float(np.sqrt(np.mean(np.square(waveform.astype(np.float64, copy=False)))))
    return round(20.0 * math.log10(max(rms, 1e-9)), 3)


def validate_and_normalize_waveform(
    samples: np.ndarray,
    *,
    sample_rate: int,
    target_sr: int | None = None,
    min_duration_seconds: float = 0.05,
) -> tuple[np.ndarray, int]:
    """Validate audio array integrity, mix down to mono float32, and optionally resample."""
    if sample_rate <= 0:
        raise ValidationException(
            message="Audio sample rate must be positive",
            error_code="INVALID_AUDIO_STREAM",
        )
    if samples.size == 0:
        raise ValidationException(
            message="Audio segment contains no usable audio samples",
            error_code="EMPTY_AUDIO_STREAM",
        )
    if not np.all(np.isfinite(samples)):
        raise ValidationException(
            message="Audio stream contains non-finite sample values",
            error_code="CORRUPTED_MEDIA",
        )

    arr = np.asarray(samples, dtype=np.float32)
    if arr.ndim == 2:
        mono = np.mean(arr, axis=1, dtype=np.float32)
    elif arr.ndim == 1:
        mono = arr
    else:
        raise ValidationException(
            message="Unsupported audio tensor shape",
            error_code="INVALID_AUDIO_STREAM",
        )

    duration = mono.shape[0] / float(sample_rate)
    if duration < min_duration_seconds:
        raise ValidationException(
            message=f"Audio segment is too short ({duration:.3f}s < {min_duration_seconds:.3f}s minimum)",
            error_code="AUDIO_TOO_SHORT",
        )

    active_sr = int(sample_rate)
    if target_sr is not None and target_sr > 0 and target_sr != active_sr:
        gcd_val = math.gcd(active_sr, target_sr)
        mono = signal.resample_poly(mono, target_sr // gcd_val, active_sr // gcd_val).astype(
            np.float32
        )
        active_sr = int(target_sr)

    return np.ascontiguousarray(mono, dtype=np.float32), active_sr


def read_wav_segment_waveform(
    wav_path: Path,
    segment: AudioSegmentSpec | None = None,
    *,
    target_sr: int | None = None,
    min_duration_seconds: float = 0.05,
    max_unbounded_seconds: float = 120.0,
) -> tuple[np.ndarray, int]:
    """Seek and read a single WAV segment into mono float32 without loading the full file."""
    if not wav_path.exists():
        raise ValidationException(
            message="Audio file does not exist for ML analysis",
            error_code="AUDIO_FILE_MISSING",
        )

    try:
        with sf.SoundFile(str(wav_path), mode="r") as audio_file:
            sr = int(audio_file.samplerate)
            total_frames = int(audio_file.frames)
            if sr <= 0 or total_frames <= 0:
                raise ValidationException(
                    message="Audio file contains no usable audio frames",
                    error_code="EMPTY_AUDIO_STREAM",
                )

            if segment is None:
                frames_to_read = min(total_frames, int(round(max_unbounded_seconds * sr)))
                audio_file.seek(0)
                samples = audio_file.read(frames=frames_to_read, dtype="float32", always_2d=False)
            else:
                if segment.start_frame < 0 or segment.start_frame >= total_frames:
                    raise ValidationException(
                        message="Segment start boundary falls outside audio duration",
                        error_code="INVALID_SEGMENT_BOUNDARY",
                    )
                frames_to_read = min(segment.frame_count, total_frames - segment.start_frame)
                if frames_to_read <= 0:
                    raise ValidationException(
                        message="Segment contains zero audio frames",
                        error_code="EMPTY_AUDIO_STREAM",
                    )
                audio_file.seek(segment.start_frame)
                samples = audio_file.read(frames=frames_to_read, dtype="float32", always_2d=False)
    except ValidationException:
        raise
    except (RuntimeError, OSError, wave.Error, EOFError) as exc:
        raise ValidationException(
            message="Processed audio file is not a valid readable audio stream",
            error_code="INVALID_AUDIO_STREAM",
        ) from exc

    return validate_and_normalize_waveform(
        samples,
        sample_rate=sr,
        target_sr=target_sr,
        min_duration_seconds=min_duration_seconds,
    )
