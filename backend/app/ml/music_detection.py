"""Modular AI/ML music, speech, mixed, and silence classification pipeline."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
import threading
from typing import Any, Literal

import joblib
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
import torchaudio

from app.audio.segmenter import AudioSegmentSpec
from app.config import Settings
from app.core.exceptions import AppException, ValidationException
from app.core.logging import get_logger
from app.ml.feature_extraction import extract_acoustic_features
from app.ml.preprocessing import (
    compute_rms_dbfs,
    read_wav_segment_waveform,
    resolve_torch_device,
    validate_and_normalize_waveform,
)
from app.ml.speech_detection import (
    AUDIOSET_MUSIC_CLASS_INDEX,
    AUDIOSET_SPEECH_CLASS_INDEX,
    inspect_acoustic_activity,
)

logger = get_logger("ml.music_detection")

ClassificationLabel = Literal["music", "speech", "mixed", "silence"]


class ModelWeightsUnavailableError(AppException):
    """Raised when required ML model weights are missing or cannot be loaded."""

    def __init__(
        self,
        message: str = "ML model weights are unavailable",
        error_code: str = "ML_MODEL_UNAVAILABLE",
    ) -> None:
        super().__init__(
            message=message,
            status_code=503,
            error_code=error_code,
        )


@dataclass(frozen=True)
class ClassificationThresholds:
    """Configurable decision thresholds for segment-level music/speech classification."""

    silence_rms_threshold_db: float = -45.0
    music_threshold: float = 0.45
    speech_threshold: float = 0.45
    mixed_music_threshold: float = 0.30
    mixed_speech_threshold: float = 0.30
    skip_speech_only: bool = True
    skip_silence: bool = True
    keep_mixed: bool = True

    @classmethod
    def from_settings(cls, settings: Settings) -> "ClassificationThresholds":
        """Build thresholds directly from application Settings."""
        return cls(
            silence_rms_threshold_db=settings.ml_silence_rms_threshold_db,
            music_threshold=settings.ml_music_threshold,
            speech_threshold=settings.ml_speech_threshold,
            mixed_music_threshold=settings.ml_mixed_music_threshold,
            mixed_speech_threshold=settings.ml_mixed_speech_threshold,
            skip_speech_only=settings.ml_skip_speech_only_segments,
            skip_silence=settings.ml_skip_silent_segments,
            keep_mixed=settings.ml_keep_mixed_segments,
        )


@dataclass(frozen=True)
class SegmentClassificationResult:
    """Segment-level classification prediction and optional model confidence."""

    segment_index: int
    start_time: float
    end_time: float
    label: ClassificationLabel
    confidence: float | None
    music_score: float | None
    speech_score: float | None
    rms_dbfs: float
    confidence_supported: bool
    recognition_recommended: bool
    model_name: str
    model_version: str
    device_used: str
    notes: str | None = None


def should_recommend_recognition(
    label: ClassificationLabel,
    thresholds: ClassificationThresholds,
) -> bool:
    """Determine whether an external recognition provider should inspect a segment."""
    if label == "music":
        return True
    if label == "mixed":
        return thresholds.keep_mixed
    if label == "speech":
        return not thresholds.skip_speech_only
    return not thresholds.skip_silence


def resolve_label_from_probabilities(
    *,
    music_prob: float,
    speech_prob: float,
    thresholds: ClassificationThresholds,
) -> tuple[ClassificationLabel, float]:
    """Map model music/speech probabilities into canonical label and confidence."""
    is_music = music_prob >= thresholds.music_threshold
    is_speech = speech_prob >= thresholds.speech_threshold
    mixed_hit = (
        music_prob >= thresholds.mixed_music_threshold
        and speech_prob >= thresholds.mixed_speech_threshold
    )

    if mixed_hit and (is_music or is_speech):
        return "mixed", round(min(music_prob, speech_prob), 4)
    if is_music and (not is_speech or music_prob >= speech_prob):
        return "music", round(music_prob, 4)
    if is_speech:
        return "speech", round(speech_prob, 4)
    # Below explicit threshold: keep ambiguous non-silent energy biased safely toward mixed if music > mixed gate
    if music_prob >= thresholds.mixed_music_threshold:
        return "mixed" if speech_prob > 0.15 else "music", round(music_prob, 4)
    return "speech" if speech_prob >= music_prob else "music", round(max(music_prob, speech_prob), 4)


class _PANNsConvBlock(nn.Module):
    """Two-layer 2D convolution block used in PANNs Cnn14 (MIT License)."""

    def __init__(self, in_channels: int, out_channels: int) -> None:
        super().__init__()
        self.conv1 = nn.Conv2d(in_channels, out_channels, kernel_size=3, padding=1, bias=False)
        self.conv2 = nn.Conv2d(out_channels, out_channels, kernel_size=3, padding=1, bias=False)
        self.bn1 = nn.BatchNorm2d(out_channels)
        self.bn2 = nn.BatchNorm2d(out_channels)

    def forward(self, x: torch.Tensor, pool_size: tuple[int, int] = (2, 2)) -> torch.Tensor:
        x = F.relu_(self.bn1(self.conv1(x)))
        x = F.relu_(self.bn2(self.conv2(x)))
        return F.avg_pool2d(x, kernel_size=pool_size)


class PANNsCnn14Backbone(nn.Module):
    """Pure-PyTorch PANNs Cnn14 architecture compatible with AudioSet checkpoints (MIT License)."""

    def __init__(self, classes_num: int = 527) -> None:
        super().__init__()
        self.bn0 = nn.BatchNorm2d(64)
        self.conv_block1 = _PANNsConvBlock(1, 64)
        self.conv_block2 = _PANNsConvBlock(64, 128)
        self.conv_block3 = _PANNsConvBlock(128, 256)
        self.conv_block4 = _PANNsConvBlock(256, 512)
        self.conv_block5 = _PANNsConvBlock(512, 1024)
        self.conv_block6 = _PANNsConvBlock(1024, 2048)
        self.fc1 = nn.Linear(2048, 2048, bias=True)
        self.fc_audioset = nn.Linear(2048, classes_num, bias=True)

    def forward(self, log_mel_spec: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        """Forward (batch, 1, time, 64) log-mel input -> (clipwise_probs, 2048-d embedding)."""
        x = log_mel_spec.transpose(1, 3)
        x = self.bn0(x)
        x = x.transpose(1, 3)

        x = self.conv_block1(x, pool_size=(2, 2))
        x = self.conv_block2(x, pool_size=(2, 2))
        x = self.conv_block3(x, pool_size=(2, 2))
        x = self.conv_block4(x, pool_size=(2, 2))
        x = self.conv_block5(x, pool_size=(2, 2))
        x = self.conv_block6(x, pool_size=(1, 1))

        x = torch.mean(x, dim=3)
        x1, _ = torch.max(x, dim=2)
        x2 = torch.mean(x, dim=2)
        x = x1 + x2
        embedding = F.relu_(self.fc1(x))
        clipwise_output = torch.sigmoid(self.fc_audioset(embedding))
        return clipwise_output, embedding


class AudioSegmentClassifier(ABC):
    """Provider-independent interface for segment-level music/speech/silence classification."""

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Identifier of the underlying classification model."""

    @property
    @abstractmethod
    def model_version(self) -> str:
        """Version tag for reproducibility and persistence."""

    @property
    @abstractmethod
    def confidence_supported(self) -> bool:
        """True only when predictions include genuine model probability scores."""

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if model runtime and required weights are ready."""

    @abstractmethod
    def classify_waveform(
        self,
        waveform: np.ndarray,
        sample_rate: int,
        *,
        segment_index: int = 0,
        start_time: float = 0.0,
        end_time: float | None = None,
    ) -> SegmentClassificationResult:
        """Classify an in-memory mono waveform segment."""

    def classify_wav_segments(
        self,
        wav_path: Path,
        segments: list[AudioSegmentSpec],
        *,
        timeline_offset_seconds: float = 0.0,
    ) -> list[SegmentClassificationResult]:
        """Classify WAV segments lazily by seeking each segment without full-file loading."""
        if not segments:
            raise ValidationException(
                message="No audio segments provided for classification",
                error_code="EMPTY_AUDIO_STREAM",
            )
        results: list[SegmentClassificationResult] = []
        for seg in segments:
            waveform, sr = read_wav_segment_waveform(wav_path, seg)
            abs_start = round(seg.start_time + timeline_offset_seconds, 3)
            abs_end = round(seg.end_time + timeline_offset_seconds, 3)
            results.append(
                self.classify_waveform(
                    waveform,
                    sr,
                    segment_index=seg.index,
                    start_time=abs_start,
                    end_time=abs_end,
                )
            )
        return results


_MODEL_CACHE_LOCK = threading.Lock()
_PANNS_MODEL_CACHE: dict[tuple[str, str], PANNsCnn14Backbone] = {}
_SKLEARN_PIPELINE_CACHE: dict[str, Any] = {}
_CLASSIFIER_CACHE: dict[tuple[Any, ...], AudioSegmentClassifier] = {}


def clear_model_caches() -> None:
    """Clear in-memory ML model caches (primarily for isolated tests)."""
    with _MODEL_CACHE_LOCK:
        _PANNS_MODEL_CACHE.clear()
        _SKLEARN_PIPELINE_CACHE.clear()
        _CLASSIFIER_CACHE.clear()


def load_panns_cnn14_backbone(weights_path: str | None, device: torch.device) -> PANNsCnn14Backbone:
    """Load and cache PANNs Cnn14 weights once per (weights_path, device)."""
    if not weights_path or not weights_path.strip():
        raise ModelWeightsUnavailableError(
            message="PANNs Cnn14 weights path is not configured",
            error_code="ML_MODEL_UNAVAILABLE",
        )
    resolved = Path(weights_path).expanduser().resolve()
    if not resolved.is_file():
        raise ModelWeightsUnavailableError(
            message="Configured PANNs Cnn14 weights file could not be found",
            error_code="ML_MODEL_UNAVAILABLE",
        )

    cache_key = (str(resolved), str(device))
    with _MODEL_CACHE_LOCK:
        cached = _PANNS_MODEL_CACHE.get(cache_key)
        if cached is not None:
            return cached

        model = PANNsCnn14Backbone(classes_num=527)
        try:
            checkpoint = torch.load(str(resolved), map_location=device, weights_only=True)
        except Exception as exc:
            raise ModelWeightsUnavailableError(
                message="Failed to deserialize ML model weights safely",
                error_code="ML_MODEL_UNAVAILABLE",
            ) from exc

        state_dict = checkpoint.get("model", checkpoint) if isinstance(checkpoint, dict) else checkpoint
        if not isinstance(state_dict, dict):
            raise ModelWeightsUnavailableError(
                message="Invalid PANNs Cnn14 checkpoint format",
                error_code="ML_MODEL_UNAVAILABLE",
            )

        # Strip optional spectrograms/logmel prefixes if loading full upstream PANNs bundle
        filtered = {
            k: v
            for k, v in state_dict.items()
            if not k.startswith("spectrogram_extractor.")
            and not k.startswith("logmel_extractor.")
        }
        try:
            model.load_state_dict(filtered, strict=True)
        except Exception as exc:
            raise ModelWeightsUnavailableError(
                message="ML checkpoint weights do not match PANNs Cnn14 architecture",
                error_code="ML_MODEL_UNAVAILABLE",
            ) from exc

        model.to(device)
        model.eval()
        _PANNS_MODEL_CACHE[cache_key] = model
        logger.info("Loaded PANNs Cnn14 model on device=%s", device)
        return model


class PANNsCnn14AudioClassifier(AudioSegmentClassifier):
    """PANNs Cnn14 PyTorch/torchaudio AudioSet classifier supporting CPU and CUDA."""

    def __init__(
        self,
        *,
        weights_path: str | None,
        thresholds: ClassificationThresholds | None = None,
        requested_device: str = "auto",
    ) -> None:
        self._weights_path = weights_path
        self._thresholds = thresholds or ClassificationThresholds()
        self._device = resolve_torch_device(requested_device)
        self._mel_transform = torchaudio.transforms.MelSpectrogram(
            sample_rate=32000,
            n_fft=1024,
            hop_length=320,
            n_mels=64,
            f_min=50.0,
            f_max=14000.0,
            power=2.0,
        ).to(self._device)
        self._mel_transform.eval()

    @property
    def model_name(self) -> str:
        return "panns_cnn14"

    @property
    def model_version(self) -> str:
        return "audioset-527"

    @property
    def confidence_supported(self) -> bool:
        return True

    def is_available(self) -> bool:
        if not self._weights_path or not self._weights_path.strip():
            return False
        return Path(self._weights_path).expanduser().is_file()

    def classify_waveform(
        self,
        waveform: np.ndarray,
        sample_rate: int,
        *,
        segment_index: int = 0,
        start_time: float = 0.0,
        end_time: float | None = None,
    ) -> SegmentClassificationResult:
        mono, active_sr = validate_and_normalize_waveform(
            waveform,
            sample_rate=sample_rate,
            target_sr=32000,
            min_duration_seconds=0.05,
        )
        computed_end = end_time if end_time is not None else round(start_time + len(mono) / float(active_sr), 3)
        rms_db = compute_rms_dbfs(mono)

        if rms_db < self._thresholds.silence_rms_threshold_db:
            return SegmentClassificationResult(
                segment_index=segment_index,
                start_time=start_time,
                end_time=computed_end,
                label="silence",
                confidence=None,
                music_score=None,
                speech_score=None,
                rms_dbfs=rms_db,
                confidence_supported=False,
                recognition_recommended=should_recommend_recognition("silence", self._thresholds),
                model_name=self.model_name,
                model_version=self.model_version,
                device_used=str(self._device),
                notes="Below RMS silence gate",
            )

        model = load_panns_cnn14_backbone(self._weights_path, self._device)
        padded = mono if mono.shape[0] >= 1024 else np.pad(mono, (0, 1024 - mono.shape[0]))
        audio_tensor = torch.from_numpy(padded).unsqueeze(0).to(self._device)

        with torch.no_grad():
            mel_spec = self._mel_transform(audio_tensor)  # (1, 64, T)
            log_mel = 10.0 * torch.log10(torch.clamp(mel_spec, min=1e-10))
            log_mel_4d = log_mel.transpose(1, 2).unsqueeze(1)  # (1, 1, T, 64)
            # Cnn14 global spatial/temporal pooling requires width=64 and time >= 32 after 5x (2,2) pooling
            if log_mel_4d.shape[2] < 32:
                log_mel_4d = F.pad(log_mel_4d, (0, 0, 0, 32 - log_mel_4d.shape[2]))
            probs, _ = model(log_mel_4d)
            probs_cpu = probs.squeeze(0).detach().cpu()

        music_prob = float(probs_cpu[AUDIOSET_MUSIC_CLASS_INDEX].item())
        speech_prob = float(probs_cpu[AUDIOSET_SPEECH_CLASS_INDEX].item())
        label, confidence = resolve_label_from_probabilities(
            music_prob=music_prob,
            speech_prob=speech_prob,
            thresholds=self._thresholds,
        )

        return SegmentClassificationResult(
            segment_index=segment_index,
            start_time=start_time,
            end_time=computed_end,
            label=label,
            confidence=confidence,
            music_score=round(music_prob, 4),
            speech_score=round(speech_prob, 4),
            rms_dbfs=rms_db,
            confidence_supported=True,
            recognition_recommended=should_recommend_recognition(label, self._thresholds),
            model_name=self.model_name,
            model_version=self.model_version,
            device_used=str(self._device),
        )


def load_sklearn_pipeline(model_path: str | None) -> Any:
    """Load and cache a serialized scikit-learn audio classifier pipeline."""
    if not model_path or not model_path.strip():
        raise ModelWeightsUnavailableError(
            message="scikit-learn classifier model path is not configured",
            error_code="ML_MODEL_UNAVAILABLE",
        )
    resolved = Path(model_path).expanduser().resolve()
    if not resolved.is_file():
        raise ModelWeightsUnavailableError(
            message="Configured scikit-learn classifier artifact could not be found",
            error_code="ML_MODEL_UNAVAILABLE",
        )
    key = str(resolved)
    with _MODEL_CACHE_LOCK:
        cached = _SKLEARN_PIPELINE_CACHE.get(key)
        if cached is not None:
            return cached
        try:
            loaded = joblib.load(resolved)
        except Exception as exc:
            raise ModelWeightsUnavailableError(
                message="Failed to load scikit-learn audio classifier artifact",
                error_code="ML_MODEL_UNAVAILABLE",
            ) from exc
        _SKLEARN_PIPELINE_CACHE[key] = loaded
        logger.info("Loaded scikit-learn acoustic classifier")
        return loaded


class SklearnAcousticClassifier(AudioSegmentClassifier):
    """scikit-learn music/speech/mixed classifier over PyTorch/torchaudio acoustic descriptors."""

    def __init__(
        self,
        *,
        model_path: str | None = None,
        estimator: Any | None = None,
        thresholds: ClassificationThresholds | None = None,
        requested_device: str = "auto",
        version: str = "acoustic-v1",
    ) -> None:
        self._model_path = model_path
        self._estimator = estimator
        self._thresholds = thresholds or ClassificationThresholds()
        self._device = resolve_torch_device(requested_device)
        self._version = version

    @property
    def model_name(self) -> str:
        return "sklearn_acoustic"

    @property
    def model_version(self) -> str:
        return self._version

    @property
    def confidence_supported(self) -> bool:
        estimator = self._resolve_estimator_or_none()
        return estimator is not None and hasattr(estimator, "predict_proba")

    def _resolve_estimator_or_none(self) -> Any | None:
        if self._estimator is not None:
            return self._estimator
        if self._model_path and Path(self._model_path).expanduser().is_file():
            return load_sklearn_pipeline(self._model_path)
        return None

    def is_available(self) -> bool:
        return self._resolve_estimator_or_none() is not None

    def classify_waveform(
        self,
        waveform: np.ndarray,
        sample_rate: int,
        *,
        segment_index: int = 0,
        start_time: float = 0.0,
        end_time: float | None = None,
    ) -> SegmentClassificationResult:
        mono, active_sr = validate_and_normalize_waveform(
            waveform,
            sample_rate=sample_rate,
            target_sr=16000,
            min_duration_seconds=0.05,
        )
        computed_end = end_time if end_time is not None else round(start_time + len(mono) / float(active_sr), 3)
        rms_db = compute_rms_dbfs(mono)

        if rms_db < self._thresholds.silence_rms_threshold_db:
            return SegmentClassificationResult(
                segment_index=segment_index,
                start_time=start_time,
                end_time=computed_end,
                label="silence",
                confidence=None,
                music_score=None,
                speech_score=None,
                rms_dbfs=rms_db,
                confidence_supported=False,
                recognition_recommended=should_recommend_recognition("silence", self._thresholds),
                model_name=self.model_name,
                model_version=self.model_version,
                device_used=str(self._device),
                notes="Below RMS silence gate",
            )

        estimator = self._estimator or load_sklearn_pipeline(self._model_path)
        features = extract_acoustic_features(mono, sample_rate=active_sr, device=self._device)
        x = features.to_numpy().reshape(1, -1)

        if hasattr(estimator, "predict_proba"):
            proba = estimator.predict_proba(x)[0]
            classes = [str(c).lower() for c in getattr(estimator, "classes_", [])]
            class_map = {cls_name: float(prob) for cls_name, prob in zip(classes, proba)}
            p_mixed = class_map.get("mixed", 0.0)
            music_prob = min(1.0, class_map.get("music", 0.0) + 0.5 * p_mixed)
            speech_prob = min(1.0, class_map.get("speech", 0.0) + 0.5 * p_mixed)

            if p_mixed >= max(class_map.get("music", 0.0), class_map.get("speech", 0.0)) and p_mixed >= self._thresholds.mixed_music_threshold:
                label: ClassificationLabel = "mixed"
                confidence: float | None = round(p_mixed, 4)
            else:
                label, confidence = resolve_label_from_probabilities(
                    music_prob=music_prob,
                    speech_prob=speech_prob,
                    thresholds=self._thresholds,
                )
            return SegmentClassificationResult(
                segment_index=segment_index,
                start_time=start_time,
                end_time=computed_end,
                label=label,
                confidence=confidence,
                music_score=round(music_prob, 4),
                speech_score=round(speech_prob, 4),
                rms_dbfs=rms_db,
                confidence_supported=True,
                recognition_recommended=should_recommend_recognition(label, self._thresholds),
                model_name=self.model_name,
                model_version=self.model_version,
                device_used=str(self._device),
            )

        raw_pred = str(estimator.predict(x)[0]).strip().lower()
        label_pred: ClassificationLabel = (
            raw_pred if raw_pred in ("music", "speech", "mixed", "silence") else "music"  # type: ignore[assignment]
        )
        return SegmentClassificationResult(
            segment_index=segment_index,
            start_time=start_time,
            end_time=computed_end,
            label=label_pred,
            confidence=None,
            music_score=None,
            speech_score=None,
            rms_dbfs=rms_db,
            confidence_supported=False,
            recognition_recommended=should_recommend_recognition(label_pred, self._thresholds),
            model_name=self.model_name,
            model_version=self.model_version,
            device_used=str(self._device),
        )


class AcousticRuleClassifier(AudioSegmentClassifier):
    """Uncalibrated acoustic signal baseline when trained model weights are absent.

    Explicitly omits calibrated probability/confidence fields because predictions
    come from deterministic acoustic cue thresholds rather than trained ML posteriors.
    """

    def __init__(
        self,
        *,
        thresholds: ClassificationThresholds | None = None,
        requested_device: str = "auto",
    ) -> None:
        self._thresholds = thresholds or ClassificationThresholds()
        self._device = resolve_torch_device(requested_device)

    @property
    def model_name(self) -> str:
        return "acoustic_signal_baseline"

    @property
    def model_version(self) -> str:
        return "rules-v1"

    @property
    def confidence_supported(self) -> bool:
        return False

    def is_available(self) -> bool:
        return True

    def classify_waveform(
        self,
        waveform: np.ndarray,
        sample_rate: int,
        *,
        segment_index: int = 0,
        start_time: float = 0.0,
        end_time: float | None = None,
    ) -> SegmentClassificationResult:
        mono, active_sr = validate_and_normalize_waveform(
            waveform,
            sample_rate=sample_rate,
            target_sr=16000,
            min_duration_seconds=0.05,
        )
        computed_end = end_time if end_time is not None else round(start_time + len(mono) / float(active_sr), 3)
        rms_db = compute_rms_dbfs(mono)

        if rms_db < self._thresholds.silence_rms_threshold_db:
            return SegmentClassificationResult(
                segment_index=segment_index,
                start_time=start_time,
                end_time=computed_end,
                label="silence",
                confidence=None,
                music_score=None,
                speech_score=None,
                rms_dbfs=rms_db,
                confidence_supported=False,
                recognition_recommended=should_recommend_recognition("silence", self._thresholds),
                model_name=self.model_name,
                model_version=self.model_version,
                device_used=str(self._device),
                notes="Below RMS silence gate",
            )

        features = extract_acoustic_features(mono, sample_rate=active_sr, device=self._device)
        indicators = inspect_acoustic_activity(features)
        speech_cues = (
            int(indicators.speech_pause_cue)
            + int(indicators.syllabic_modulation_cue)
            + int(indicators.zcr_variability_cue)
        )
        music_cue = indicators.tonal_harmonic_cue

        if music_cue and speech_cues >= 1:
            label: ClassificationLabel = "mixed"
        elif speech_cues >= 2 and not music_cue:
            label = "speech"
        elif music_cue:
            label = "music"
        elif speech_cues == 1:
            label = "mixed"
        else:
            label = "music"

        return SegmentClassificationResult(
            segment_index=segment_index,
            start_time=start_time,
            end_time=computed_end,
            label=label,
            confidence=None,
            music_score=None,
            speech_score=None,
            rms_dbfs=rms_db,
            confidence_supported=False,
            recognition_recommended=should_recommend_recognition(label, self._thresholds),
            model_name=self.model_name,
            model_version=self.model_version,
            device_used=str(self._device),
            notes="Uncalibrated acoustic signal fallback; confidence omitted",
        )


def get_cached_audio_classifier(
    settings: Settings,
    *,
    require_trained_model: bool = False,
) -> AudioSegmentClassifier:
    """Resolve and cache the configured segment classifier without reloading per segment."""
    thresholds = ClassificationThresholds.from_settings(settings)
    backend = settings.ml_classifier_backend
    key = (
        backend,
        settings.ml_classifier_weights_path or "",
        settings.ml_sklearn_model_path or "",
        settings.ml_device,
        require_trained_model,
        settings.ml_allow_heuristic_fallback,
        thresholds,
    )

    with _MODEL_CACHE_LOCK:
        cached = _CLASSIFIER_CACHE.get(key)
        if cached is not None:
            return cached

    resolved: AudioSegmentClassifier
    if backend == "panns_cnn14":
        candidate = PANNsCnn14AudioClassifier(
            weights_path=settings.ml_classifier_weights_path,
            thresholds=thresholds,
            requested_device=settings.ml_device,
        )
        if not candidate.is_available():
            raise ModelWeightsUnavailableError(
                message="PANNs Cnn14 weights are not available",
                error_code="ML_MODEL_UNAVAILABLE",
            )
        resolved = candidate
    elif backend == "sklearn_acoustic":
        candidate_sk = SklearnAcousticClassifier(
            model_path=settings.ml_sklearn_model_path,
            thresholds=thresholds,
            requested_device=settings.ml_device,
        )
        if not candidate_sk.is_available():
            raise ModelWeightsUnavailableError(
                message="scikit-learn classifier weights are not available",
                error_code="ML_MODEL_UNAVAILABLE",
            )
        resolved = candidate_sk
    elif backend == "acoustic_rules":
        if require_trained_model:
            raise ModelWeightsUnavailableError(
                message="No trained ML weights configured for acoustic_rules mode",
                error_code="ML_MODEL_UNAVAILABLE",
            )
        resolved = AcousticRuleClassifier(
            thresholds=thresholds,
            requested_device=settings.ml_device,
        )
    else:
        # auto resolution: prefer PANNs weights -> sklearn artifact -> acoustic rules (if allowed)
        panns = PANNsCnn14AudioClassifier(
            weights_path=settings.ml_classifier_weights_path,
            thresholds=thresholds,
            requested_device=settings.ml_device,
        )
        if panns.is_available():
            resolved = panns
        else:
            sk = SklearnAcousticClassifier(
                model_path=settings.ml_sklearn_model_path,
                thresholds=thresholds,
                requested_device=settings.ml_device,
            )
            if sk.is_available():
                resolved = sk
            elif not require_trained_model and settings.ml_allow_heuristic_fallback:
                resolved = AcousticRuleClassifier(
                    thresholds=thresholds,
                    requested_device=settings.ml_device,
                )
            else:
                raise ModelWeightsUnavailableError(
                    message="No trained audio classification weights are available",
                    error_code="ML_MODEL_UNAVAILABLE",
                )

    with _MODEL_CACHE_LOCK:
        _CLASSIFIER_CACHE[key] = resolved
    return resolved


def get_recognition_segment_classifier(settings: Settings) -> AudioSegmentClassifier | None:
    """Resolve optional classifier for intelligent recognition segment filtering.

    Returns None gracefully when ML classification is disabled or model weights are unavailable,
    allowing recognition to fall back cleanly to the full-segment recognition path.
    """
    if not settings.ml_classification_enabled:
        return None
    require_trained = not settings.ml_filter_recognition_with_heuristics
    try:
        return get_cached_audio_classifier(settings, require_trained_model=require_trained)
    except ModelWeightsUnavailableError as exc:
        logger.warning(
            "ML classifier unavailable for recognition filtering (%s); falling back to all segments",
            exc.message,
        )
        return None
