"""Unit tests for AI/ML music/speech/silence detection, caching, fallback, and evaluation."""

import io
import math
from pathlib import Path
import wave

import numpy as np
import pytest
import soundfile as sf
import torch

from app.audio.segmenter import AudioSegmentSpec, build_segment_plan
from app.config import Settings
from app.core.exceptions import ServiceUnavailableException, ValidationException
from app.ml.evaluation import (
    SYNTHETIC_DATASET_LIMITATION,
    generate_synthetic_benchmark_dataset,
    run_default_synthetic_evaluation,
    train_sklearn_acoustic_baseline,
)
from app.ml.music_detection import (
    AcousticRuleClassifier,
    ClassificationThresholds,
    ModelWeightsUnavailableError,
    PANNsCnn14AudioClassifier,
    PANNsCnn14Backbone,
    SklearnAcousticClassifier,
    clear_model_caches,
    get_cached_audio_classifier,
)
from app.ml.preprocessing import detect_hardware_capabilities, resolve_torch_device
from app.recognition.base import MusicRecognitionProvider
from app.recognition.registry import ProviderRegistry
from app.recognition.schemas import NormalizedTrackMatch, ProviderRecognitionResult
from app.recognition.service import RecognitionEngine


def _make_music_wave(duration_s: float = 3.0, sr: int = 16000) -> np.ndarray:
    t = np.arange(int(duration_s * sr), dtype=np.float32) / float(sr)
    sig = (
        0.30 * np.sin(2.0 * math.pi * 220.0 * t)
        + 0.22 * np.sin(2.0 * math.pi * 275.0 * t)
        + 0.16 * np.sin(2.0 * math.pi * 330.0 * t)
    )
    return sig.astype(np.float32)


def _make_speech_wave(duration_s: float = 3.0, sr: int = 16000) -> np.ndarray:
    rng = np.random.default_rng(7)
    n = int(duration_s * sr)
    t = np.arange(n, dtype=np.float32) / float(sr)
    gate = np.sin(2.0 * math.pi * 4.2 * t)
    voiced = (gate > 0.15).astype(np.float32) * (0.28 * np.sin(2.0 * math.pi * 135.0 * t))
    fric = ((gate > -0.15) & (gate <= 0.15)).astype(np.float32) * rng.normal(0.0, 0.14, n).astype(np.float32)
    return (voiced + fric).astype(np.float32)


def _make_silence_wave(duration_s: float = 2.0, sr: int = 16000) -> np.ndarray:
    rng = np.random.default_rng(11)
    return rng.normal(0.0, 0.0003, int(duration_s * sr)).astype(np.float32)


def _write_wav(path: Path, samples: np.ndarray, sr: int = 16000) -> None:
    sf.write(str(path), samples, sr, subtype="PCM_16", format="WAV")


def test_hardware_detection_and_optional_cuda_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    """CPU works everywhere; CUDA is auto-selected only when available and rejected if forced absent."""
    caps = detect_hardware_capabilities()
    assert caps.cpu_count >= 1
    assert resolve_torch_device("cpu") == torch.device("cpu")

    monkeypatch.setattr("torch.cuda.is_available", lambda: False)
    assert resolve_torch_device("auto") == torch.device("cpu")
    with pytest.raises(ServiceUnavailableException) as exc_info:
        resolve_torch_device("cuda")
    assert exc_info.value.error_code == "ML_CUDA_UNAVAILABLE"

    monkeypatch.setattr("torch.cuda.is_available", lambda: True)
    assert resolve_torch_device("auto") == torch.device("cuda")
    assert resolve_torch_device("cuda") == torch.device("cuda")


def test_missing_model_weights_raise_cleanly() -> None:
    """Missing PANNs or sklearn weight paths fail cleanly without crashing."""
    clear_model_caches()
    panns = PANNsCnn14AudioClassifier(weights_path="nonexistent/Cnn14.pth", requested_device="cpu")
    assert panns.is_available() is False
    with pytest.raises(ModelWeightsUnavailableError) as exc_info:
        panns.classify_waveform(_make_music_wave(), 16000)
    assert exc_info.value.error_code == "ML_MODEL_UNAVAILABLE"

    sk = SklearnAcousticClassifier(model_path="nonexistent/classifier.joblib", requested_device="cpu")
    assert sk.is_available() is False
    with pytest.raises(ModelWeightsUnavailableError):
        sk.classify_waveform(_make_music_wave(), 16000)


def test_panns_cnn14_model_loading_caching_and_probabilities(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PANNs Cnn14 loads checkpoint once via cache and emits sigmoid probabilities & labels."""
    clear_model_caches()
    ckpt_path = tmp_path / "cnn14_test.pth"
    model = PANNsCnn14Backbone(classes_num=527)
    # Bias Speech=0 vs Music=137 outputs deterministically so forward pass probabilities are predictable
    with torch.no_grad():
        model.fc_audioset.weight.zero_()
        model.fc_audioset.bias.fill_(-5.0)
        model.fc_audioset.bias[137] = 2.0  # Music ~ 0.88
        model.fc_audioset.bias[0] = 1.5    # Speech ~ 0.82 -> mixed!
    torch.save({"model": model.state_dict()}, ckpt_path)

    load_calls = 0
    original_load = torch.load

    def counting_load(*args, **kwargs):
        nonlocal load_calls
        load_calls += 1
        return original_load(*args, **kwargs)

    monkeypatch.setattr("torch.load", counting_load)

    wav_path = tmp_path / "two_segments.wav"
    audio = np.concatenate([_make_music_wave(4.0), _make_silence_wave(4.0)])
    _write_wav(wav_path, audio, 16000)
    segments = build_segment_plan(total_frames=len(audio), sample_rate=16000, window_seconds=4.0, overlap_seconds=0.0)

    clf = PANNsCnn14AudioClassifier(
        weights_path=str(ckpt_path),
        thresholds=ClassificationThresholds(),
        requested_device="cpu",
    )
    assert clf.is_available() is True
    assert clf.confidence_supported is True

    results = clf.classify_wav_segments(wav_path, segments)
    assert len(results) == 2
    assert results[0].label == "mixed"
    assert results[0].confidence_supported is True
    assert results[0].confidence is not None and 0.7 <= results[0].confidence <= 1.0
    assert results[0].recognition_recommended is True
    assert results[1].label == "silence"
    assert results[1].confidence is None
    assert results[1].recognition_recommended is False

    # Model checkpoint loaded only once across multiple segments & repeated cached retrieval
    assert load_calls == 1
    clf2 = get_cached_audio_classifier(
        Settings(ml_classifier_backend="panns_cnn14", ml_classifier_weights_path=str(ckpt_path), ml_device="cpu")
    )
    clf2.classify_waveform(_make_music_wave(1.5), 16000)
    assert load_calls == 1


def test_sklearn_and_acoustic_rule_classifiers_and_confidence_contract() -> None:
    """Trained sklearn model classifies music/speech/mixed/silence with confidence; rule fallback omits confidence."""
    train_set, test_set = generate_synthetic_benchmark_dataset(
        samples_per_class_train=8,
        samples_per_class_test=2,
        seed=42,
    )
    thresholds = ClassificationThresholds()
    sk_clf = train_sklearn_acoustic_baseline(train_set, thresholds=thresholds, requested_device="cpu")
    assert sk_clf.confidence_supported is True

    by_label = {sample.true_label: sample for sample in test_set}
    music_pred = sk_clf.classify_waveform(by_label["music"].waveform, by_label["music"].sample_rate)
    speech_pred = sk_clf.classify_waveform(by_label["speech"].waveform, by_label["speech"].sample_rate)
    mixed_pred = sk_clf.classify_waveform(by_label["mixed"].waveform, by_label["mixed"].sample_rate)
    silence_pred = sk_clf.classify_waveform(by_label["silence"].waveform, by_label["silence"].sample_rate)

    assert music_pred.label in ("music", "mixed") and music_pred.recognition_recommended is True
    assert music_pred.confidence is not None
    assert speech_pred.label == "speech" and speech_pred.recognition_recommended is False
    assert speech_pred.confidence is not None
    assert mixed_pred.label in ("mixed", "music") and mixed_pred.recognition_recommended is True
    assert mixed_pred.confidence is not None
    assert silence_pred.label == "silence"
    assert silence_pred.confidence is None
    assert silence_pred.recognition_recommended is False

    # Uncalibrated acoustic rules never claim confidence scores
    rule_clf = AcousticRuleClassifier(thresholds=thresholds, requested_device="cpu")
    assert rule_clf.confidence_supported is False
    rule_pred = rule_clf.classify_waveform(_make_music_wave(2.0), 16000)
    assert rule_pred.confidence is None
    assert rule_pred.music_score is None
    assert rule_pred.speech_score is None


class _CountingMockProvider(MusicRecognitionProvider):
    def __init__(self, name: str = "audd", return_match: bool = True) -> None:
        self._name = name
        self._return_match = return_match
        self.called_filenames: list[str] = []

    @property
    def name(self) -> str:
        return self._name

    def is_available(self) -> bool:
        return True

    def recognize(self, audio_bytes: bytes, *, filename: str = "sample.wav", mime_type: str = "audio/wav") -> ProviderRecognitionResult:
        self.called_filenames.append(filename)
        if not self._return_match:
            return ProviderRecognitionResult(self._name, False, [])
        return ProviderRecognitionResult(
            provider=self._name,
            matched=True,
            matches=[
                NormalizedTrackMatch(
                    title=f"Track {filename}",
                    artist="Artist",
                    provider=self._name,
                    start_time=1.0,
                    confidence=0.95,
                )
            ],
        )


def test_recognition_filters_speech_and_silence_keeps_mixed_and_preserves_timestamps(tmp_path: Path) -> None:
    """Intelligent selection skips speech/silence, keeps mixed/music, preserves fallback & timestamps."""
    train_set, test_set = generate_synthetic_benchmark_dataset(
        duration_seconds=4.0,
        samples_per_class_train=8,
        samples_per_class_test=2,
        seed=42,
    )
    sk_clf = train_sklearn_acoustic_baseline(train_set, thresholds=ClassificationThresholds(), requested_device="cpu")
    by_label = {sample.true_label: sample.waveform for sample in test_set}

    # Seg 0 (0-4s): speech -> skip
    # Seg 1 (4-8s): silence -> skip
    # Seg 2 (8-12s): mixed -> KEEP
    # Seg 3 (12-16s): music -> KEEP
    full_audio = np.concatenate([by_label["speech"], by_label["silence"], by_label["mixed"], by_label["music"]])
    wav_path = tmp_path / "show.wav"
    _write_wav(wav_path, full_audio, 16000)

    segments = build_segment_plan(total_frames=len(full_audio), sample_rate=16000, window_seconds=4.0, overlap_seconds=0.0)
    assert len(segments) == 4

    primary = _CountingMockProvider("audd", return_match=False)
    secondary = _CountingMockProvider("acrcloud", return_match=True)
    registry = ProviderRegistry({"audd": primary, "acrcloud": secondary})
    settings = Settings(
        primary_recognition_provider="audd",
        secondary_recognition_provider="acrcloud",
        recognition_fallback_enabled=True,
        ml_classification_enabled=True,
    )
    engine = RecognitionEngine(registry=registry, settings=settings, segment_classifier=sk_clf)
    outcome = engine.recognize_segments(
        wav_path=wav_path,
        segments=segments,
        timeline_offset_seconds=2.5,
    )

    # Speech (segment_0) and silence (segment_1) were NOT sent to providers
    assert sorted(primary.called_filenames) == ["segment_2.wav", "segment_3.wav"]
    assert sorted(secondary.called_filenames) == ["segment_2.wav", "segment_3.wav"]
    assert outcome.fallback_used is True
    assert outcome.skipped_segments == 2
    assert outcome.processed_segments == 2
    assert outcome.classification_summary is not None
    assert outcome.classification_summary["fallback_to_unfiltered"] is False
    # Timestamps include segment offset + trim timeline_offset_seconds (8.0 + 2.5 + 1.0 = 11.5)
    assert outcome.matches[0].start_time == 11.5
    assert outcome.matches[1].start_time == 15.5


def test_recognition_falls_back_gracefully_when_ml_weights_missing(tmp_path: Path) -> None:
    """When ML weights are missing, RecognitionEngine falls back cleanly to unfiltered recognition."""
    clear_model_caches()
    wav_path = tmp_path / "clip.wav"
    audio = np.concatenate([_make_speech_wave(2.0), _make_music_wave(2.0)])
    _write_wav(wav_path, audio, 16000)
    segments = build_segment_plan(total_frames=len(audio), sample_rate=16000, window_seconds=2.0, overlap_seconds=0.0)

    provider = _CountingMockProvider("audd", return_match=True)
    registry = ProviderRegistry({"audd": provider})
    settings = Settings(
        primary_recognition_provider="audd",
        recognition_fallback_enabled=False,
        ml_classification_enabled=True,
        ml_classifier_backend="panns_cnn14",
        ml_classifier_weights_path="missing/weights.pth",
    )
    engine = RecognitionEngine(registry=registry, settings=settings)
    outcome = engine.recognize_segments(wav_path=wav_path, segments=segments)

    assert sorted(provider.called_filenames) == ["segment_0.wav", "segment_1.wav"]
    assert outcome.skipped_segments == 0
    assert outcome.classification_summary is not None
    assert outcome.classification_summary["fallback_to_unfiltered"] is True


def test_reproducible_evaluation_framework_reports_actual_metrics() -> None:
    """Evaluation script computes real metrics and attaches dataset limitation metadata."""
    reports = run_default_synthetic_evaluation(seed=42)
    assert "sklearn_acoustic" in reports
    assert "acoustic_signal_baseline" in reports
    for report in reports.values():
        assert report.total_samples == 40
        assert 0.0 <= report.accuracy <= 1.0
        assert 0.0 <= report.recognition_false_positive_rate <= 1.0
        assert report.dataset_limitations == SYNTHETIC_DATASET_LIMITATION
        assert len(report.confusion_matrix) == 4
