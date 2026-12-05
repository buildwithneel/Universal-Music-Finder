"""Acoustic and log-mel feature extraction built on PyTorch, torchaudio, and NumPy."""

from dataclasses import dataclass
import math

import numpy as np
import torch
import torchaudio

from app.ml.preprocessing import compute_rms_dbfs


FEATURE_NAMES: tuple[str, ...] = (
    "rms_dbfs",
    "log_mel_mean",
    "log_mel_std",
    "low_band_ratio",
    "mid_band_ratio",
    "high_band_ratio",
    "spectral_centroid_hz",
    "spectral_centroid_std",
    "spectral_flatness_mean",
    "spectral_flux_mean",
    "spectral_flux_std",
    "zcr_mean",
    "zcr_std",
    "low_energy_frame_ratio",
    "modulation_4hz_ratio",
    "harmonic_steadiness",
    "delta_mel_std",
)


@dataclass(frozen=True)
class AcousticFeatureVector:
    """Fixed-length acoustic descriptors used for classification and analysis."""

    rms_dbfs: float
    log_mel_mean: float
    log_mel_std: float
    low_band_ratio: float
    mid_band_ratio: float
    high_band_ratio: float
    spectral_centroid_hz: float
    spectral_centroid_std: float
    spectral_flatness_mean: float
    spectral_flux_mean: float
    spectral_flux_std: float
    zcr_mean: float
    zcr_std: float
    low_energy_frame_ratio: float
    modulation_4hz_ratio: float
    harmonic_steadiness: float
    delta_mel_std: float

    def to_numpy(self) -> np.ndarray:
        """Return feature vector in canonical column order matching FEATURE_NAMES."""
        return np.array(
            [getattr(self, name) for name in FEATURE_NAMES],
            dtype=np.float32,
        )


_MEL_TRANSFORM_CACHE: dict[tuple[int, int, int, int, str], torchaudio.transforms.MelSpectrogram] = {}


def get_mel_transform(
    *,
    sample_rate: int,
    n_fft: int = 1024,
    hop_length: int = 320,
    n_mels: int = 64,
    device: torch.device,
) -> torchaudio.transforms.MelSpectrogram:
    """Return a cached torchaudio MelSpectrogram module bound to the target device."""
    key = (sample_rate, n_fft, hop_length, n_mels, str(device))
    transform = _MEL_TRANSFORM_CACHE.get(key)
    if transform is None:
        transform = torchaudio.transforms.MelSpectrogram(
            sample_rate=sample_rate,
            n_fft=n_fft,
            hop_length=hop_length,
            n_mels=n_mels,
            f_min=20.0,
            f_max=min(float(sample_rate) / 2.0, 14000.0),
            power=2.0,
        ).to(device)
        transform.eval()
        _MEL_TRANSFORM_CACHE[key] = transform
    return transform


def extract_acoustic_features(
    waveform: np.ndarray,
    *,
    sample_rate: int,
    device: torch.device | None = None,
) -> AcousticFeatureVector:
    """Extract frame-aggregated spectral, modulation, and mel-band descriptors."""
    target_device = device or torch.device("cpu")
    mono = np.asarray(waveform, dtype=np.float32).reshape(-1)
    rms_dbfs = compute_rms_dbfs(mono)

    # Pad very short segments up to at least n_fft=1024 so STFT windows remain well-defined.
    n_fft = 1024
    hop_length = 320
    if mono.shape[0] < n_fft:
        padded = np.pad(mono, (0, n_fft - mono.shape[0]), mode="constant")
    else:
        padded = mono

    tensor = torch.from_numpy(padded).unsqueeze(0).to(target_device)
    mel_transform = get_mel_transform(
        sample_rate=sample_rate,
        n_fft=n_fft,
        hop_length=hop_length,
        n_mels=64,
        device=target_device,
    )

    with torch.no_grad():
        mel_power = mel_transform(tensor).squeeze(0)  # (64, T)
        log_mel = torch.log(torch.clamp(mel_power, min=1e-7))
        mel_np = mel_power.cpu().numpy()
        log_mel_np = log_mel.cpu().numpy()

    log_mel_mean = float(np.mean(log_mel_np))
    log_mel_std = float(np.std(log_mel_np))
    if log_mel_np.shape[1] > 1:
        delta_mel_std = float(np.std(np.diff(log_mel_np, axis=1)))
    else:
        delta_mel_std = 0.0

    # Band energy ratios across mel bins (low 0..16, mid 16..42, high 42..64)
    total_mel_energy = float(np.sum(mel_np)) + 1e-12
    low_band_ratio = float(np.sum(mel_np[:16, :])) / total_mel_energy
    mid_band_ratio = float(np.sum(mel_np[16:42, :])) / total_mel_energy
    high_band_ratio = float(np.sum(mel_np[42:, :])) / total_mel_energy

    # Frame-level short-time spectral descriptors in NumPy for exact interpretability
    frame_len = min(1024, padded.shape[0])
    hop = min(512, max(128, frame_len // 2))
    num_frames = max(1, 1 + (padded.shape[0] - frame_len) // hop)
    window = np.hanning(frame_len).astype(np.float32)

    frames = np.stack(
        [padded[i * hop : i * hop + frame_len] * window for i in range(num_frames)],
        axis=0,
    )
    mag = np.abs(np.fft.rfft(frames, axis=1)) + 1e-9  # (F, K)
    power_spec = np.square(mag)
    freqs = np.fft.rfftfreq(frame_len, d=1.0 / float(sample_rate))

    mag_sum = np.sum(mag, axis=1) + 1e-12
    centroids = np.sum(mag * freqs[None, :], axis=1) / mag_sum
    spectral_centroid_hz = float(np.mean(centroids))
    spectral_centroid_std = float(np.std(centroids))

    geo_mean = np.exp(np.mean(np.log(np.maximum(power_spec, 1e-12)), axis=1))
    arith_mean = np.mean(power_spec, axis=1) + 1e-12
    flatness = geo_mean / arith_mean
    spectral_flatness_mean = float(np.mean(flatness))

    norm_mag = mag / mag_sum[:, None]
    if norm_mag.shape[0] > 1:
        flux = np.sqrt(np.sum(np.square(np.diff(norm_mag, axis=0)), axis=1))
        spectral_flux_mean = float(np.mean(flux))
        spectral_flux_std = float(np.std(flux))
    else:
        spectral_flux_mean = 0.0
        spectral_flux_std = 0.0

    # Time-domain ZCR & low-energy frame fraction (syllabic pauses elevate both)
    raw_frames = np.stack(
        [padded[i * hop : i * hop + frame_len] for i in range(num_frames)],
        axis=0,
    )
    signs = np.signbit(raw_frames)
    zcr_frames = np.mean(signs[:, 1:] != signs[:, :-1], axis=1)
    zcr_mean = float(np.mean(zcr_frames))
    zcr_std = float(np.std(zcr_frames))

    frame_rms = np.sqrt(np.mean(np.square(raw_frames), axis=1))
    mean_frame_rms = float(np.mean(frame_rms)) + 1e-12
    low_energy_frame_ratio = float(np.mean(frame_rms < (0.5 * mean_frame_rms)))

    # 3-6 Hz envelope modulation captures speech syllabic cadence
    if frame_rms.shape[0] >= 8:
        envelope_rate = float(sample_rate) / float(hop)
        centered_env = frame_rms - np.mean(frame_rms)
        env_spec = np.abs(np.fft.rfft(centered_env))
        env_freqs = np.fft.rfftfreq(centered_env.shape[0], d=1.0 / envelope_rate)
        mod_mask = (env_freqs >= 2.5) & (env_freqs <= 6.5)
        total_env_power = float(np.sum(np.square(env_spec))) + 1e-12
        mod_energy = float(np.sum(np.square(env_spec[mod_mask]))) if np.any(mod_mask) else 0.0
        modulation_4hz_ratio = mod_energy / total_env_power
    else:
        modulation_4hz_ratio = 0.0

    # Harmonic steadiness: median ratio of peak spectral bin to median bin across active frames
    median_bin = np.median(mag, axis=1) + 1e-12
    peak_to_median = np.max(mag, axis=1) / median_bin
    harmonic_steadiness = float(math.tanh(float(np.median(peak_to_median)) / 25.0))

    return AcousticFeatureVector(
        rms_dbfs=round(rms_dbfs, 4),
        log_mel_mean=round(log_mel_mean, 4),
        log_mel_std=round(log_mel_std, 4),
        low_band_ratio=round(low_band_ratio, 4),
        mid_band_ratio=round(mid_band_ratio, 4),
        high_band_ratio=round(high_band_ratio, 4),
        spectral_centroid_hz=round(spectral_centroid_hz, 4),
        spectral_centroid_std=round(spectral_centroid_std, 4),
        spectral_flatness_mean=round(spectral_flatness_mean, 6),
        spectral_flux_mean=round(spectral_flux_mean, 6),
        spectral_flux_std=round(spectral_flux_std, 6),
        zcr_mean=round(zcr_mean, 6),
        zcr_std=round(zcr_std, 6),
        low_energy_frame_ratio=round(low_energy_frame_ratio, 4),
        modulation_4hz_ratio=round(modulation_4hz_ratio, 4),
        harmonic_steadiness=round(harmonic_steadiness, 4),
        delta_mel_std=round(delta_mel_std, 4),
    )
