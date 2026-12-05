"""Reproducible evaluation framework for music/speech/mixed/silence classifiers.

Computes precision, recall, F1, accuracy, confusion matrices, and recognition-gating
false-positive rates over real labeled WAV directories or deterministic synthetic
acoustic benchmarks. Never fabricates metrics and explicitly documents dataset scope.
"""

from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import confusion_matrix, precision_recall_fscore_support
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from app.ml.feature_extraction import extract_acoustic_features
from app.ml.music_detection import (
    AcousticRuleClassifier,
    AudioSegmentClassifier,
    ClassificationLabel,
    ClassificationThresholds,
    SklearnAcousticClassifier,
)
from app.ml.preprocessing import validate_and_normalize_waveform

SYNTHETIC_DATASET_LIMITATION = (
    "Evaluated on deterministically synthesized acoustic waveforms (harmonic multi-tone/percussive "
    "music proxies, syllabic formant-modulated speech proxies, combined mixed proxies, and "
    "low-level noise floor silence). Real-world polyphonic music, singing vocals, noisy reverberant "
    "rooms, and diverse spoken languages differ materially from synthetic waveforms; benchmark results "
    "validate pipeline behavior rather than real-world AudioSet accuracy."
)


@dataclass(frozen=True)
class LabeledAudioSample:
    """Single labeled waveform sample used in reproducible evaluation."""

    sample_id: str
    true_label: ClassificationLabel
    waveform: np.ndarray
    sample_rate: int
    split: str = "test"


@dataclass(frozen=True)
class ClassMetrics:
    """Precision, recall, F1, and support for one discrete label."""

    label: str
    precision: float
    recall: float
    f1: float
    support: int


@dataclass(frozen=True)
class EvaluationReport:
    """Actual measured evaluation metrics with dataset provenance and limitations."""

    model_name: str
    model_version: str
    dataset_type: str
    dataset_limitations: str
    total_samples: int
    accuracy: float
    macro_precision: float
    macro_recall: float
    macro_f1: float
    recognition_positive_precision: float
    recognition_positive_recall: float
    recognition_positive_f1: float
    recognition_false_positive_rate: float
    recognition_false_negative_rate: float
    per_class: list[ClassMetrics]
    labels_order: list[str]
    confusion_matrix: list[list[int]]

    def to_dict(self) -> dict[str, Any]:
        """Serialize report to plain JSON-compatible dictionary."""
        return asdict(self)


def generate_synthetic_benchmark_dataset(
    *,
    sample_rate: int = 16000,
    duration_seconds: float = 3.0,
    samples_per_class_train: int = 12,
    samples_per_class_test: int = 10,
    seed: int = 42,
) -> tuple[list[LabeledAudioSample], list[LabeledAudioSample]]:
    """Build deterministic synthetic train/test acoustic waveforms for offline benchmarking."""
    rng = np.random.default_rng(seed)
    n_samples = int(round(sample_rate * duration_seconds))
    t = np.arange(n_samples, dtype=np.float32) / float(sample_rate)

    def _make_music(idx: int) -> np.ndarray:
        root_hz = float(rng.uniform(110.0, 392.0))
        chord = (
            0.35 * np.sin(2.0 * math.pi * root_hz * t)
            + 0.25 * np.sin(2.0 * math.pi * (root_hz * 1.25) * t)
            + 0.20 * np.sin(2.0 * math.pi * (root_hz * 1.5) * t)
            + 0.12 * np.sin(2.0 * math.pi * (root_hz * 2.0) * t)
        )
        # Mild steady beat modulation ~1.8-2.2 Hz (108-132 BPM) without full silent pauses
        beat_hz = float(rng.uniform(1.6, 2.3))
        envelope = 0.72 + 0.28 * np.abs(np.sin(math.pi * beat_hz * t))
        sig = (0.35 * chord * envelope + rng.normal(0.0, 0.005, n_samples)).astype(np.float32)
        return np.clip(sig, -0.95, 0.95)

    def _make_speech(idx: int) -> np.ndarray:
        f0 = float(rng.uniform(95.0, 230.0))
        syllable_hz = float(rng.uniform(3.2, 5.4))
        # Word/syllable burst gating producing pauses + voiced/fricative alternating bursts
        raw_gate = np.sin(2.0 * math.pi * syllable_hz * t + float(rng.uniform(0, 3.14)))
        voiced_mask = (raw_gate > 0.15).astype(np.float32)
        fricative_mask = ((raw_gate > -0.15) & (raw_gate <= 0.15)).astype(np.float32)
        f0_contour = f0 * (1.0 + 0.12 * np.sin(2.0 * math.pi * 0.8 * t))
        phase = np.cumsum(2.0 * math.pi * f0_contour / float(sample_rate))
        voiced = 0.28 * np.sin(phase) + 0.14 * np.sin(3.0 * phase)
        fricative = rng.normal(0.0, 0.14, n_samples).astype(np.float32)
        sig = (voiced * voiced_mask + fricative * fricative_mask + rng.normal(0.0, 0.002, n_samples)).astype(np.float32)
        return np.clip(sig, -0.95, 0.95)

    def _make_mixed(idx: int) -> np.ndarray:
        music_part = 0.55 * _make_music(idx)
        speech_part = 0.65 * _make_speech(idx + 100)
        return np.clip((music_part + speech_part).astype(np.float32), -0.95, 0.95)

    def _make_silence(idx: int) -> np.ndarray:
        noise_amp = float(rng.uniform(0.0001, 0.0015))
        return rng.normal(0.0, noise_amp, n_samples).astype(np.float32)

    generators = {
        "music": _make_music,
        "speech": _make_speech,
        "mixed": _make_mixed,
        "silence": _make_silence,
    }

    train_samples: list[LabeledAudioSample] = []
    test_samples: list[LabeledAudioSample] = []
    for label, gen_fn in generators.items():
        for i in range(samples_per_class_train):
            train_samples.append(
                LabeledAudioSample(
                    sample_id=f"train_{label}_{i}",
                    true_label=label,  # type: ignore[arg-type]
                    waveform=gen_fn(i),
                    sample_rate=sample_rate,
                    split="train",
                )
            )
        for j in range(samples_per_class_test):
            test_samples.append(
                LabeledAudioSample(
                    sample_id=f"test_{label}_{j}",
                    true_label=label,  # type: ignore[arg-type]
                    waveform=gen_fn(1000 + j),
                    sample_rate=sample_rate,
                    split="test",
                )
            )
    return train_samples, test_samples


def load_labeled_wav_directory(dataset_dir: Path) -> list[LabeledAudioSample]:
    """Load real labeled `.wav` files arranged as `<dataset_dir>/<label>/*.wav`."""
    samples: list[LabeledAudioSample] = []
    for label in ("music", "speech", "mixed", "silence"):
        subdir = dataset_dir / label
        if not subdir.is_dir():
            continue
        for wav_file in sorted(subdir.glob("*.wav")):
            raw, sr = sf.read(str(wav_file), dtype="float32", always_2d=False)
            mono, clean_sr = validate_and_normalize_waveform(raw, sample_rate=int(sr), target_sr=16000)
            samples.append(
                LabeledAudioSample(
                    sample_id=wav_file.name,
                    true_label=label,  # type: ignore[arg-type]
                    waveform=mono,
                    sample_rate=clean_sr,
                    split="evaluation",
                )
            )
    return samples


def train_sklearn_acoustic_baseline(
    train_samples: list[LabeledAudioSample],
    *,
    thresholds: ClassificationThresholds | None = None,
    requested_device: str = "cpu",
    random_state: int = 42,
) -> SklearnAcousticClassifier:
    """Fit a scikit-learn acoustic pipeline on non-silent labeled samples."""
    active = [s for s in train_samples if s.true_label != "silence"]
    if not active:
        raise ValueError("Training set must include non-silent labeled audio samples")

    x_rows = [
        extract_acoustic_features(s.waveform, sample_rate=s.sample_rate).to_numpy()
        for s in active
    ]
    y_rows = [s.true_label for s in active]

    pipeline = Pipeline(
        [
            ("scaler", StandardScaler()),
            ("clf", LogisticRegression(max_iter=1000, random_state=random_state)),
        ]
    )
    pipeline.fit(np.vstack(x_rows), y_rows)
    return SklearnAcousticClassifier(
        estimator=pipeline,
        thresholds=thresholds,
        requested_device=requested_device,
        version="acoustic-logreg-v1",
    )


def evaluate_classifier(
    classifier: AudioSegmentClassifier,
    samples: list[LabeledAudioSample],
    *,
    dataset_type: str,
    dataset_limitations: str,
) -> EvaluationReport:
    """Run actual inference on labeled samples and compute multi-class & binary gating metrics."""
    if not samples:
        raise ValueError("Evaluation sample list cannot be empty")

    y_true: list[str] = []
    y_pred: list[str] = []
    rec_true: list[int] = []
    rec_pred: list[int] = []

    for idx, sample in enumerate(samples):
        pred = classifier.classify_waveform(
            sample.waveform,
            sample.sample_rate,
            segment_index=idx,
            start_time=0.0,
        )
        y_true.append(sample.true_label)
        y_pred.append(pred.label)
        rec_true.append(1 if sample.true_label in ("music", "mixed") else 0)
        rec_pred.append(1 if pred.recognition_recommended else 0)

    labels_order = ["music", "speech", "mixed", "silence"]
    prec_arr, rec_arr, f1_arr, sup_arr = precision_recall_fscore_support(
        y_true,
        y_pred,
        labels=labels_order,
        zero_division=0,
    )
    cm = confusion_matrix(y_true, y_pred, labels=labels_order)

    per_class = [
        ClassMetrics(
            label=lbl,
            precision=round(float(p), 4),
            recall=round(float(r), 4),
            f1=round(float(f1), 4),
            support=int(sup),
        )
        for lbl, p, r, f1, sup in zip(labels_order, prec_arr, rec_arr, f1_arr, sup_arr)
    ]

    present_indices = [i for i, sup in enumerate(sup_arr) if sup > 0]
    macro_p = float(np.mean([prec_arr[i] for i in present_indices]))
    macro_r = float(np.mean([rec_arr[i] for i in present_indices]))
    macro_f1 = float(np.mean([f1_arr[i] for i in present_indices]))
    accuracy = float(np.mean([t == p for t, p in zip(y_true, y_pred)]))

    tp = sum(1 for t, p in zip(rec_true, rec_pred) if t == 1 and p == 1)
    fp = sum(1 for t, p in zip(rec_true, rec_pred) if t == 0 and p == 1)
    fn = sum(1 for t, p in zip(rec_true, rec_pred) if t == 1 and p == 0)
    tn = sum(1 for t, p in zip(rec_true, rec_pred) if t == 0 and p == 0)

    rec_precision = tp / float(tp + fp) if (tp + fp) > 0 else 0.0
    rec_recall = tp / float(tp + fn) if (tp + fn) > 0 else 0.0
    rec_f1 = (
        (2.0 * rec_precision * rec_recall) / (rec_precision + rec_recall)
        if (rec_precision + rec_recall) > 0
        else 0.0
    )
    rec_fpr = fp / float(fp + tn) if (fp + tn) > 0 else 0.0
    rec_fnr = fn / float(fn + tp) if (fn + tp) > 0 else 0.0

    return EvaluationReport(
        model_name=classifier.model_name,
        model_version=classifier.model_version,
        dataset_type=dataset_type,
        dataset_limitations=dataset_limitations,
        total_samples=len(samples),
        accuracy=round(accuracy, 4),
        macro_precision=round(macro_p, 4),
        macro_recall=round(macro_r, 4),
        macro_f1=round(macro_f1, 4),
        recognition_positive_precision=round(rec_precision, 4),
        recognition_positive_recall=round(rec_recall, 4),
        recognition_positive_f1=round(rec_f1, 4),
        recognition_false_positive_rate=round(rec_fpr, 4),
        recognition_false_negative_rate=round(rec_fnr, 4),
        per_class=per_class,
        labels_order=labels_order,
        confusion_matrix=[[int(v) for v in row] for row in cm.tolist()],
    )


def run_default_synthetic_evaluation(seed: int = 42) -> dict[str, EvaluationReport]:
    """Run reproducible held-out evaluation on synthetic waveforms for built-in baselines."""
    train_set, test_set = generate_synthetic_benchmark_dataset(seed=seed)
    thresholds = ClassificationThresholds()
    sklearn_clf = train_sklearn_acoustic_baseline(train_set, thresholds=thresholds)
    rule_clf = AcousticRuleClassifier(thresholds=thresholds)

    return {
        "sklearn_acoustic": evaluate_classifier(
            sklearn_clf,
            test_set,
            dataset_type="synthetic_held_out_benchmark_v1",
            dataset_limitations=SYNTHETIC_DATASET_LIMITATION,
        ),
        "acoustic_signal_baseline": evaluate_classifier(
            rule_clf,
            test_set,
            dataset_type="synthetic_held_out_benchmark_v1",
            dataset_limitations=SYNTHETIC_DATASET_LIMITATION,
        ),
    }


if __name__ == "__main__":
    reports = run_default_synthetic_evaluation()
    print(json.dumps({k: v.to_dict() for k, v in reports.items()}, indent=2))
