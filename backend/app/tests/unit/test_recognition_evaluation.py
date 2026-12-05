"""Unit tests for recognition evaluation metrics, timestamp error, comparison, and dataset safety."""

import json
from pathlib import Path

import pytest

from app.core.exceptions import ValidationException
from app.recognition.evaluation import (
    GroundTruthOccurrence,
    SYNTHETIC_EVAL_LIMITATIONS,
    evaluate_predictions_against_truth,
    format_summary_report,
    load_evaluation_manifest,
    run_synthetic_recognition_comparison,
    validate_eval_dataset_path,
)
from app.recognition.schemas import NormalizedTrackMatch


def test_timestamp_error_and_occurrence_matching_calculations() -> None:
    """Verify exact TP/FP/FN counts and start timestamp error calculation."""
    truth = [
        GroundTruthOccurrence("uszzz1", "Song A", "Artist A", 10.0, 25.0),
        GroundTruthOccurrence("uszzz2", "Song B", "Artist B", 40.0, 55.0),
    ]
    preds = [
        NormalizedTrackMatch(title="Song A", artist="Artist A", isrc="USZZZ1", provider="audd", start_time=11.5, end_time=24.0),
        NormalizedTrackMatch(title="False Track", artist="Wrong", provider="audd", start_time=28.0, end_time=35.0),
    ]
    tp, fp, fn, ts_errors = evaluate_predictions_against_truth(
        predictions=preds,
        ground_truth=truth,
        timestamp_tolerance_seconds=10.0,
    )
    assert tp == 1
    assert fp == 1
    assert fn == 1
    assert ts_errors == [1.5]


def test_dataset_path_guard_blocks_user_upload_directories(tmp_path: Path) -> None:
    """Evaluation loader refuses paths inside user upload/temp storage directories."""
    uploads = Path("./storage/uploads").resolve()
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "dataset_name": "unsafe_test",
                "samples": [
                    {
                        "sample_id": "bad1",
                        "category": "clean_music",
                        "wav_path": str(uploads / "private_user.wav"),
                        "ground_truth": [],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValidationException) as exc_info:
        load_evaluation_manifest(manifest, forbidden_dirs=[uploads])
    assert exc_info.value.error_code == "UNSAFE_EVALUATION_DATASET_PATH"
    with pytest.raises(ValidationException):
        validate_eval_dataset_path(Path("./storage/tmp/file.wav"))


def test_synthetic_recognition_comparison_reports_actual_fallback_improvement(tmp_path: Path) -> None:
    """Fallback config resolves simulated primary outage accurately and lowers no-match rate."""
    reports = run_synthetic_recognition_comparison(tmp_path)
    assert len(reports) == 2
    primary_only, with_fallback = reports
    assert primary_only.configuration_name == "primary_only_audd"
    assert with_fallback.configuration_name == "audd_plus_acrcloud_fallback"
    assert primary_only.is_synthetic is True
    assert primary_only.limitations == SYNTHETIC_EVAL_LIMITATIONS
    assert with_fallback.recall > primary_only.recall
    assert with_fallback.no_match_rate < primary_only.no_match_rate
    assert with_fallback.provider_fallback_rate > 0.0
    assert with_fallback.false_positive_rate == 0.0
    assert with_fallback.mean_timestamp_error_seconds == 0.0
    assert len(with_fallback.by_category) == 8

    md = format_summary_report(reports)
    assert "audd_plus_acrcloud_fallback" in md
    assert "primary_only_audd" in md
