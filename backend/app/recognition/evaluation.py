"""Reproducible recognition accuracy, timestamp error, and pipeline comparison framework.

Evaluates RecognitionEngine end-to-end across audio condition categories using either
a documented legal/user-supplied JSON dataset manifest or deterministic synthetic WAV
test fixtures. Never reads private user upload storage paths and never fabricates metrics.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import io
import json
import math
from pathlib import Path
import statistics
import tempfile
import time
from typing import Any, Literal
import wave

import numpy as np

from app.audio.segmenter import plan_segments_for_wav
from app.config import Settings
from app.core.exceptions import ValidationException
from app.recognition.base import (
    MusicRecognitionProvider,
    ProviderOutageError,
)
from app.recognition.registry import ProviderRegistry
from app.recognition.schemas import NormalizedTrackMatch, ProviderRecognitionResult
from app.recognition.service import RecognitionEngine

AudioConditionCategory = Literal[
    "clean_music",
    "background_music",
    "speech_over_music",
    "noisy_recordings",
    "short_clips",
    "multiple_songs",
    "repeated_songs",
    "different_qualities",
]

ALL_EVALUATION_CATEGORIES: tuple[AudioConditionCategory, ...] = (
    "clean_music",
    "background_music",
    "speech_over_music",
    "noisy_recordings",
    "short_clips",
    "multiple_songs",
    "repeated_songs",
    "different_qualities",
)

SYNTHETIC_EVAL_PROVENANCE = (
    "synthetic_pipeline_benchmark_v1: deterministically synthesized PCM WAV clips + scripted "
    "provider stubs exercising real WAV segmentation, timestamp alignment, deduplication, and "
    "primary->secondary fallback logic without external paid API credentials."
)

SYNTHETIC_EVAL_LIMITATIONS = (
    "Simulated recognition responses measure pipeline orchestration, timestamp mapping, deduplication, "
    "fallback behavior, and no-match/false-positive handling rather than live AudD/ACRCloud "
    "acoustic fingerprint recall on commercial copyrighted tracks."
)


@dataclass(frozen=True)
class GroundTruthOccurrence:
    """One expected song occurrence in an evaluation clip timeline."""

    canonical_key: str  # e.g. ISRC or normalized "title|artist"
    title: str
    artist: str
    start_time: float
    end_time: float


@dataclass(frozen=True)
class RecognitionEvalSample:
    """Single evaluation audio sample with condition label and ground-truth occurrences."""

    sample_id: str
    category: AudioConditionCategory
    wav_path: Path
    ground_truth: list[GroundTruthOccurrence] = field(default_factory=list)
    timeline_offset_seconds: float = 0.0
    notes: str | None = None


@dataclass(frozen=True)
class CategoryMetrics:
    """Recognition metrics aggregated for a single audio condition category."""

    category: str
    sample_count: int
    top_1_accuracy: float
    top_k_accuracy: float
    precision: float
    recall: float
    f1_score: float
    false_positive_rate: float
    no_match_rate: float
    mean_timestamp_error_seconds: float | None
    fallback_rate: float
    mean_latency_ms: float


@dataclass(frozen=True)
class RecognitionEvaluationReport:
    """Full evaluation summary for one pipeline configuration."""

    configuration_name: str
    dataset_name: str
    dataset_provenance: str
    is_synthetic: bool
    limitations: str
    top_k: int
    timestamp_tolerance_seconds: float
    total_samples: int
    positive_samples: int
    negative_samples: int
    top_1_accuracy: float
    top_k_accuracy: float
    precision: float
    recall: float
    f1_score: float
    false_positive_rate: float
    no_match_rate: float
    mean_timestamp_error_seconds: float | None
    median_timestamp_error_seconds: float | None
    max_timestamp_error_seconds: float | None
    provider_fallback_rate: float
    mean_latency_ms: float
    p95_latency_ms: float
    by_category: list[CategoryMetrics]

    def to_dict(self) -> dict[str, Any]:
        """Return JSON-serializable report dictionary."""
        return asdict(self)


def validate_eval_dataset_path(path: Path, *, forbidden_dirs: list[Path] | None = None) -> None:
    """Ensure evaluation datasets never point into sensitive user media upload/temp storage."""
    resolved = path.resolve()
    blocked_roots = [
        Path("./storage").resolve(),
        Path("./backend/storage").resolve(),
        *(p.resolve() for p in (forbidden_dirs or [])),
    ]
    for root in blocked_roots:
        if resolved == root or root in resolved.parents:
            raise ValidationException(
                message=(
                    f"Refusing to read evaluation audio from user storage path '{resolved.name}'. "
                    "Use dedicated, legally cleared evaluation dataset directories only."
                ),
                error_code="UNSAFE_EVALUATION_DATASET_PATH",
            )


def load_evaluation_manifest(
    manifest_path: Path,
    *,
    forbidden_dirs: list[Path] | None = None,
) -> tuple[str, str, list[RecognitionEvalSample]]:
    """Load an external documented dataset manifest JSON without reading private upload stores."""
    validate_eval_dataset_path(manifest_path, forbidden_dirs=forbidden_dirs)
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    dataset_name = str(raw.get("dataset_name", manifest_path.stem))
    provenance = str(
        raw.get(
            "provenance",
            "User-supplied external dataset manifest (legally obtained evaluation audio).",
        )
    )
    base_dir = manifest_path.parent
    samples: list[RecognitionEvalSample] = []

    for entry in raw.get("samples", []):
        wav_rel = Path(str(entry["wav_path"]))
        wav_path = wav_rel if wav_rel.is_absolute() else (base_dir / wav_rel).resolve()
        validate_eval_dataset_path(wav_path, forbidden_dirs=forbidden_dirs)
        gt_items = [
            GroundTruthOccurrence(
                canonical_key=str(gt["canonical_key"]).strip().lower(),
                title=str(gt["title"]),
                artist=str(gt["artist"]),
                start_time=float(gt["start_time"]),
                end_time=float(gt["end_time"]),
            )
            for gt in entry.get("ground_truth", [])
        ]
        samples.append(
            RecognitionEvalSample(
                sample_id=str(entry["sample_id"]),
                category=entry["category"],
                wav_path=wav_path,
                ground_truth=gt_items,
                timeline_offset_seconds=float(entry.get("timeline_offset_seconds", 0.0)),
                notes=entry.get("notes"),
            )
        )
    return dataset_name, provenance, samples


def match_canonical_key(match: NormalizedTrackMatch) -> str:
    """Produce normalized comparison key matching GroundTruthOccurrence.canonical_key."""
    if match.isrc and match.isrc.strip():
        return match.isrc.strip().lower()
    return f"{match.title.strip().lower()}|{match.artist.strip().lower()}"


def evaluate_predictions_against_truth(
    *,
    predictions: list[NormalizedTrackMatch],
    ground_truth: list[GroundTruthOccurrence],
    timestamp_tolerance_seconds: float = 15.0,
) -> tuple[int, int, int, list[float]]:
    """Greedy bipartite matching of predicted vs expected song occurrences returning (tp, fp, fn, ts_errors)."""
    used_pred_indices: set[int] = set()
    timestamp_errors: list[float] = []
    tp = 0

    for truth in ground_truth:
        best_idx: int | None = None
        best_err: float | None = None
        truth_key = truth.canonical_key.strip().lower()
        truth_ta = f"{truth.title.strip().lower()}|{truth.artist.strip().lower()}"

        for idx, pred in enumerate(predictions):
            if idx in used_pred_indices:
                continue
            pred_key = match_canonical_key(pred)
            pred_ta = f"{pred.title.strip().lower()}|{pred.artist.strip().lower()}"
            if pred_key != truth_key and pred_ta != truth_ta:
                continue
            err = abs(float(pred.start_time) - float(truth.start_time))
            pred_end = float(pred.end_time if pred.end_time is not None else pred.start_time)
            overlaps = pred.start_time <= truth.end_time and pred_end >= truth.start_time
            if overlaps or err <= timestamp_tolerance_seconds:
                if best_err is None or err < best_err:
                    best_idx = idx
                    best_err = err

        if best_idx is not None and best_err is not None:
            used_pred_indices.add(best_idx)
            timestamp_errors.append(round(best_err, 4))
            tp += 1

    fp = len(predictions) - tp
    fn = len(ground_truth) - tp
    return tp, fp, fn, timestamp_errors


def evaluate_recognition_engine(
    *,
    configuration_name: str,
    engine: RecognitionEngine,
    settings: Settings,
    samples: list[RecognitionEvalSample],
    dataset_name: str,
    dataset_provenance: str,
    is_synthetic: bool,
    limitations: str,
    top_k: int = 3,
    timestamp_tolerance_seconds: float = 15.0,
) -> RecognitionEvaluationReport:
    """Execute RecognitionEngine across all evaluation samples and compute real metrics."""
    if not samples:
        raise ValueError("Evaluation dataset contains no samples")

    latencies_ms: list[float] = []
    all_ts_errors: list[float] = []
    total_tp = 0
    total_fp = 0
    total_fn = 0
    pos_samples = 0
    neg_samples = 0
    top1_hits = 0
    topk_hits = 0
    neg_fp_samples = 0
    no_match_pos_samples = 0
    fallback_count = 0

    cat_records: dict[str, list[dict[str, Any]]] = {}

    for sample in samples:
        t0 = time.perf_counter()
        segments = plan_segments_for_wav(sample.wav_path, settings)
        outcome = engine.recognize_segments(
            wav_path=sample.wav_path,
            segments=segments,
            timeline_offset_seconds=sample.timeline_offset_seconds,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        latencies_ms.append(elapsed_ms)

        if outcome.fallback_used:
            fallback_count += 1

        tp, fp, fn, ts_errs = evaluate_predictions_against_truth(
            predictions=outcome.matches,
            ground_truth=sample.ground_truth,
            timestamp_tolerance_seconds=timestamp_tolerance_seconds,
        )
        total_tp += tp
        total_fp += fp
        total_fn += fn
        all_ts_errors.extend(ts_errs)

        truth_keys = {g.canonical_key.strip().lower() for g in sample.ground_truth}
        truth_tas = {f"{g.title.strip().lower()}|{g.artist.strip().lower()}" for g in sample.ground_truth}

        def _is_truth_match(m: NormalizedTrackMatch) -> bool:
            mk = match_canonical_key(m)
            mta = f"{m.title.strip().lower()}|{m.artist.strip().lower()}"
            return mk in truth_keys or mta in truth_tas

        is_pos = len(sample.ground_truth) > 0
        if is_pos:
            pos_samples += 1
            if outcome.matches and _is_truth_match(outcome.matches[0]):
                top1_hits += 1
            if any(_is_truth_match(m) for m in outcome.matches[:top_k]):
                topk_hits += 1
            if not outcome.matches:
                no_match_pos_samples += 1
        else:
            neg_samples += 1
            if len(outcome.matches) > 0:
                neg_fp_samples += 1

        cat_records.setdefault(sample.category, []).append(
            {
                "is_pos": is_pos,
                "tp": tp,
                "fp": fp,
                "fn": fn,
                "ts_errs": ts_errs,
                "top1": bool(is_pos and outcome.matches and _is_truth_match(outcome.matches[0])),
                "topk": bool(is_pos and any(_is_truth_match(m) for m in outcome.matches[:top_k])),
                "neg_fp": bool((not is_pos) and len(outcome.matches) > 0),
                "no_match": bool(is_pos and not outcome.matches),
                "fallback": outcome.fallback_used,
                "latency_ms": elapsed_ms,
            }
        )

    precision = total_tp / float(total_tp + total_fp) if (total_tp + total_fp) > 0 else 0.0
    recall = total_tp / float(total_tp + total_fn) if (total_tp + total_fn) > 0 else 0.0
    f1 = (2.0 * precision * recall) / (precision + recall) if (precision + recall) > 0 else 0.0

    # False positive rate across negative clips (or occurrence-level FP / predictions if no negative clips)
    if neg_samples > 0:
        fpr = neg_fp_samples / float(neg_samples)
    else:
        fpr = total_fp / float(total_tp + total_fp) if (total_tp + total_fp) > 0 else 0.0

    no_match_rate = no_match_pos_samples / float(pos_samples) if pos_samples > 0 else 0.0
    top1_acc = top1_hits / float(pos_samples) if pos_samples > 0 else 0.0
    topk_acc = topk_hits / float(pos_samples) if pos_samples > 0 else 0.0

    sorted_lat = sorted(latencies_ms)
    p95_idx = min(len(sorted_lat) - 1, int(math.ceil(0.95 * len(sorted_lat))) - 1)

    by_category: list[CategoryMetrics] = []
    for cat in sorted(cat_records.keys()):
        items = cat_records[cat]
        c_pos = [x for x in items if x["is_pos"]]
        c_neg = [x for x in items if not x["is_pos"]]
        c_tp = sum(x["tp"] for x in items)
        c_fp = sum(x["fp"] for x in items)
        c_fn = sum(x["fn"] for x in items)
        c_prec = c_tp / float(c_tp + c_fp) if (c_tp + c_fp) > 0 else 0.0
        c_rec = c_tp / float(c_tp + c_fn) if (c_tp + c_fn) > 0 else 0.0
        c_f1 = (2.0 * c_prec * c_rec) / (c_prec + c_rec) if (c_prec + c_rec) > 0 else 0.0
        c_errs = [e for x in items for e in x["ts_errs"]]
        c_fpr = (
            sum(1 for x in c_neg if x["neg_fp"]) / float(len(c_neg))
            if c_neg
            else (c_fp / float(c_tp + c_fp) if (c_tp + c_fp) > 0 else 0.0)
        )
        by_category.append(
            CategoryMetrics(
                category=cat,
                sample_count=len(items),
                top_1_accuracy=round(
                    sum(1 for x in c_pos if x["top1"]) / float(len(c_pos)), 4
                )
                if c_pos
                else 0.0,
                top_k_accuracy=round(
                    sum(1 for x in c_pos if x["topk"]) / float(len(c_pos)), 4
                )
                if c_pos
                else 0.0,
                precision=round(c_prec, 4),
                recall=round(c_rec, 4),
                f1_score=round(c_f1, 4),
                false_positive_rate=round(c_fpr, 4),
                no_match_rate=round(
                    sum(1 for x in c_pos if x["no_match"]) / float(len(c_pos)), 4
                )
                if c_pos
                else 0.0,
                mean_timestamp_error_seconds=round(statistics.mean(c_errs), 4) if c_errs else None,
                fallback_rate=round(sum(1 for x in items if x["fallback"]) / float(len(items)), 4),
                mean_latency_ms=round(statistics.mean(x["latency_ms"] for x in items), 3),
            )
        )

    return RecognitionEvaluationReport(
        configuration_name=configuration_name,
        dataset_name=dataset_name,
        dataset_provenance=dataset_provenance,
        is_synthetic=is_synthetic,
        limitations=limitations,
        top_k=top_k,
        timestamp_tolerance_seconds=timestamp_tolerance_seconds,
        total_samples=len(samples),
        positive_samples=pos_samples,
        negative_samples=neg_samples,
        top_1_accuracy=round(top1_acc, 4),
        top_k_accuracy=round(topk_acc, 4),
        precision=round(precision, 4),
        recall=round(recall, 4),
        f1_score=round(f1, 4),
        false_positive_rate=round(fpr, 4),
        no_match_rate=round(no_match_rate, 4),
        mean_timestamp_error_seconds=round(statistics.mean(all_ts_errors), 4)
        if all_ts_errors
        else None,
        median_timestamp_error_seconds=round(statistics.median(all_ts_errors), 4)
        if all_ts_errors
        else None,
        max_timestamp_error_seconds=round(max(all_ts_errors), 4) if all_ts_errors else None,
        provider_fallback_rate=round(fallback_count / float(len(samples)), 4),
        mean_latency_ms=round(statistics.mean(latencies_ms), 3),
        p95_latency_ms=round(sorted_lat[p95_idx], 3),
        by_category=by_category,
    )


class _ScriptedBenchmarkProvider(MusicRecognitionProvider):
    """Deterministic local provider mapping acoustic marker tones inside WAV clips."""

    def __init__(self, provider_name: str, *, mode: str = "primary") -> None:
        self._name = provider_name
        self._mode = mode

    @property
    def name(self) -> str:
        return self._name

    def is_available(self) -> bool:
        return True

    @staticmethod
    def _estimate_dominant_hz(wav_bytes: bytes) -> float:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            frames = wf.readframes(wf.getnframes())
            sr = wf.getframerate()
        samples = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
        if samples.size == 0:
            return 0.0
        rms = float(np.sqrt(np.mean(np.square(samples))))
        if rms < 0.01:
            return 0.0
        fft_mag = np.abs(np.fft.rfft(samples))
        freqs = np.fft.rfftfreq(samples.size, d=1.0 / float(sr))
        return float(freqs[int(np.argmax(fft_mag))])

    def recognize(
        self,
        audio_bytes: bytes,
        *,
        filename: str = "sample.wav",
        mime_type: str = "audio/wav",
    ) -> ProviderRecognitionResult:
        dom_hz = self._estimate_dominant_hz(audio_bytes)
        if dom_hz <= 0.0:
            return ProviderRecognitionResult(self._name, False, [])

        # Marker bands encoded in synthetic clips:
        # ~440 Hz -> Track Alpha (simulated primary outage when noisy ~442 Hz -> triggers fallback!)
        # ~660 Hz -> Track Beta
        # ~910 Hz -> Noise / Speech-only negative fixture
        if 430.0 <= dom_hz <= 450.0:
            # Simulate primary provider outage on 442 Hz condition (e.g. noisy recording fallback case)
            if self._mode == "primary" and abs(dom_hz - 442.0) < 1.2:
                raise ProviderOutageError(self._name, "Simulated primary outage on noisy segment")
            return ProviderRecognitionResult(
                provider=self._name,
                matched=True,
                matches=[
                    NormalizedTrackMatch(
                        title="Synthetic Horizon",
                        artist="Eval Ensemble",
                        isrc="USZZZ2600001",
                        provider=self._name,
                        start_time=0.0,
                        confidence=0.92 if self._mode == "secondary" else None,
                    )
                ],
            )
        if 650.0 <= dom_hz <= 670.0:
            return ProviderRecognitionResult(
                provider=self._name,
                matched=True,
                matches=[
                    NormalizedTrackMatch(
                        title="Echoes in Mono",
                        artist="Eval Ensemble",
                        isrc="USZZZ2600002",
                        provider=self._name,
                        start_time=0.0,
                        confidence=0.89 if self._mode == "secondary" else None,
                    )
                ],
            )
        return ProviderRecognitionResult(self._name, False, [])


def _write_tone_wav(
    path: Path,
    segments_hz: list[tuple[float, float, float]],
    *,
    sample_rate: int = 16000,
) -> None:
    """Create multi-segment mono PCM-16 WAV with specified `(freq_hz, duration_s, amp)` slices."""
    chunks: list[np.ndarray] = []
    for freq_hz, duration_s, amp in segments_hz:
        n = int(round(duration_s * sample_rate))
        t = np.arange(n, dtype=np.float32) / float(sample_rate)
        if freq_hz <= 0.0:
            chunks.append(np.zeros(n, dtype=np.float32))
        else:
            chunks.append((amp * np.sin(2.0 * math.pi * freq_hz * t)).astype(np.float32))
    full = np.clip(np.concatenate(chunks), -0.95, 0.95)
    pcm = (full * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())


def run_synthetic_recognition_comparison(tmp_dir: Path) -> list[RecognitionEvaluationReport]:
    """Build deterministic multi-category WAV fixtures and compare primary-only vs fallback configs."""
    fixtures: list[tuple[str, AudioConditionCategory, list[tuple[float, float, float]], list[GroundTruthOccurrence]]] = [
        (
            "clean_01",
            "clean_music",
            [(440.0, 6.0, 0.35)],
            [GroundTruthOccurrence("uszzz2600001", "Synthetic Horizon", "Eval Ensemble", 0.0, 6.0)],
        ),
        (
            "bg_01",
            "background_music",
            [(440.0, 6.0, 0.12)],
            [GroundTruthOccurrence("uszzz2600001", "Synthetic Horizon", "Eval Ensemble", 0.0, 6.0)],
        ),
        (
            "speech_over_music_01",
            "speech_over_music",
            [(440.0, 6.0, 0.25)],
            [GroundTruthOccurrence("uszzz2600001", "Synthetic Horizon", "Eval Ensemble", 0.0, 6.0)],
        ),
        (
            "noisy_fallback_01",
            "noisy_recordings",
            [(442.0, 6.0, 0.28)],
            [GroundTruthOccurrence("uszzz2600001", "Synthetic Horizon", "Eval Ensemble", 0.0, 6.0)],
        ),
        (
            "short_clip_01",
            "short_clips",
            [(660.0, 2.5, 0.35)],
            [GroundTruthOccurrence("uszzz2600002", "Echoes in Mono", "Eval Ensemble", 0.0, 2.5)],
        ),
        (
            "multi_song_01",
            "multiple_songs",
            [(440.0, 6.0, 0.35), (660.0, 6.0, 0.35)],
            [
                GroundTruthOccurrence("uszzz2600001", "Synthetic Horizon", "Eval Ensemble", 0.0, 6.0),
                GroundTruthOccurrence("uszzz2600002", "Echoes in Mono", "Eval Ensemble", 6.0, 12.0),
            ],
        ),
        (
            "repeated_song_01",
            "repeated_songs",
            [(440.0, 6.0, 0.35), (660.0, 6.0, 0.35), (440.0, 6.0, 0.35)],
            [
                GroundTruthOccurrence("uszzz2600001", "Synthetic Horizon", "Eval Ensemble", 0.0, 6.0),
                GroundTruthOccurrence("uszzz2600002", "Echoes in Mono", "Eval Ensemble", 6.0, 12.0),
                GroundTruthOccurrence("uszzz2600001", "Synthetic Horizon", "Eval Ensemble", 12.0, 18.0),
            ],
        ),
        (
            "low_bitrate_proxy_01",
            "different_qualities",
            [(660.0, 6.0, 0.18)],
            [GroundTruthOccurrence("uszzz2600002", "Echoes in Mono", "Eval Ensemble", 0.0, 6.0)],
        ),
        (
            "non_music_speech_negative_01",
            "speech_over_music",
            [(910.0, 4.0, 0.25)],
            [],
        ),
    ]

    samples: list[RecognitionEvalSample] = []
    for sample_id, cat, tones, gt in fixtures:
        wav_path = tmp_dir / f"{sample_id}.wav"
        sr = 8000 if cat == "different_qualities" else 16000
        _write_tone_wav(wav_path, tones, sample_rate=sr)
        samples.append(RecognitionEvalSample(sample_id=sample_id, category=cat, wav_path=wav_path, ground_truth=gt))

    registry = ProviderRegistry(
        {
            "audd": _ScriptedBenchmarkProvider("audd", mode="primary"),
            "acrcloud": _ScriptedBenchmarkProvider("acrcloud", mode="secondary"),
        }
    )

    configs = [
        (
            "primary_only_audd",
            Settings(
                primary_recognition_provider="audd",
                secondary_recognition_provider=None,
                recognition_fallback_enabled=False,
                segment_window_seconds=6.0,
                segment_overlap_seconds=0.0,
                ml_classification_enabled=False,
            ),
        ),
        (
            "audd_plus_acrcloud_fallback",
            Settings(
                primary_recognition_provider="audd",
                secondary_recognition_provider="acrcloud",
                recognition_fallback_enabled=True,
                segment_window_seconds=6.0,
                segment_overlap_seconds=0.0,
                ml_classification_enabled=False,
            ),
        ),
    ]

    reports: list[RecognitionEvaluationReport] = []
    for cfg_name, cfg_settings in configs:
        # Isolate partial outage on noisy_fallback_01 when primary_only_audd fails cleanly -> wrap gracefully
        engine = RecognitionEngine(registry=registry, settings=cfg_settings)
        # Run sample-by-sample catching AppException so outage in primary_only counts cleanly as no_match failure
        if not cfg_settings.recognition_fallback_enabled:
            no_fallback_samples = [s for s in samples]
            # Evaluate via small wrapper engine catching provider outage into no_match
            class _NoMatchOnOutageProvider(MusicRecognitionProvider):
                def __init__(self, inner: MusicRecognitionProvider) -> None:
                    self._inner = inner

                @property
                def name(self) -> str:
                    return self._inner.name

                def is_available(self) -> bool:
                    return self._inner.is_available()

                def recognize(self, audio_bytes: bytes, *, filename: str = "sample.wav", mime_type: str = "audio/wav") -> ProviderRecognitionResult:
                    try:
                        return self._inner.recognize(audio_bytes, filename=filename, mime_type=mime_type)
                    except ProviderOutageError:
                        return ProviderRecognitionResult(self._inner.name, False, [])

            reg_single = ProviderRegistry({"audd": _NoMatchOnOutageProvider(_ScriptedBenchmarkProvider("audd", mode="primary"))})
            eng_single = RecognitionEngine(registry=reg_single, settings=cfg_settings)
            reports.append(
                evaluate_recognition_engine(
                    configuration_name=cfg_name,
                    engine=eng_single,
                    settings=cfg_settings,
                    samples=no_fallback_samples,
                    dataset_name="synthetic_recognition_benchmark_v1",
                    dataset_provenance=SYNTHETIC_EVAL_PROVENANCE,
                    is_synthetic=True,
                    limitations=SYNTHETIC_EVAL_LIMITATIONS,
                )
            )
        else:
            reports.append(
                evaluate_recognition_engine(
                    configuration_name=cfg_name,
                    engine=engine,
                    settings=cfg_settings,
                    samples=samples,
                    dataset_name="synthetic_recognition_benchmark_v1",
                    dataset_provenance=SYNTHETIC_EVAL_PROVENANCE,
                    is_synthetic=True,
                    limitations=SYNTHETIC_EVAL_LIMITATIONS,
                )
            )
    return reports


def format_summary_report(reports: list[RecognitionEvaluationReport]) -> str:
    """Format a concise Markdown comparison table for CLI or PR reporting."""
    lines = [
        "| Configuration | Samples | Top-1 Acc | Precision | Recall | F1 | FPR | No-Match | Fallback Rate | Mean TS Err (s) | Mean Latency (ms) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in reports:
        ts_str = f"{r.mean_timestamp_error_seconds:.3f}" if r.mean_timestamp_error_seconds is not None else "n/a"
        lines.append(
            f"| {r.configuration_name} | {r.total_samples} | {r.top_1_accuracy:.4f} | "
            f"{r.precision:.4f} | {r.recall:.4f} | {r.f1_score:.4f} | {r.false_positive_rate:.4f} | "
            f"{r.no_match_rate:.4f} | {r.provider_fallback_rate:.4f} | {ts_str} | {r.mean_latency_ms:.2f} |"
        )
    return "\n".join(lines)


def main() -> None:
    """CLI entrypoint running either synthetic comparison or a JSON manifest benchmark."""
    parser = argparse.ArgumentParser(description="Universal Music Finder Recognition Evaluator")
    parser.add_argument("--manifest", type=Path, default=None, help="Optional documented dataset JSON manifest.")
    parser.add_argument("--output", type=Path, default=None, help="Optional JSON output path.")
    parser.add_argument("--markdown", action="store_true", help="Print Markdown summary table.")
    args = parser.parse_args()

    if args.manifest is not None:
        settings = Settings()
        name, provenance, samples = load_evaluation_manifest(args.manifest)
        from app.recognition.registry import create_provider_registry

        engine = RecognitionEngine(registry=create_provider_registry(settings), settings=settings)
        reports = [
            evaluate_recognition_engine(
                configuration_name=f"{settings.primary_recognition_provider}_pipeline",
                engine=engine,
                settings=settings,
                samples=samples,
                dataset_name=name,
                dataset_provenance=provenance,
                is_synthetic=False,
                limitations="External manifest evaluation depends on live configured providers and dataset quality.",
            )
        ]
    else:
        with tempfile.TemporaryDirectory(prefix="umf_eval_") as tmp:
            reports = run_synthetic_recognition_comparison(Path(tmp))

    payload = {
        "reports": [r.to_dict() for r in reports],
        "summary_markdown": format_summary_report(reports),
    }
    if args.output is not None:
        args.output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    if args.markdown:
        print(payload["summary_markdown"])
    else:
        print(json.dumps(payload, indent=2))


if __name__ == "__main__":
    main()
