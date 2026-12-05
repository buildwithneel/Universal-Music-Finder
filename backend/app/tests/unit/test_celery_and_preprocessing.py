"""Unit tests for Celery configuration, task registration, worker sessions, and DSP preprocessing."""

import math
from pathlib import Path
from unittest.mock import MagicMock
import uuid

from celery.exceptions import Retry, SoftTimeLimitExceeded
import numpy as np
import pytest
import soundfile as sf

from app.audio.preprocessor import (
    convert_channels,
    peak_normalize_with_clipping_protection,
    preprocess_audio_file,
    resample_audio,
    trim_leading_trailing_silence,
)
from app.audio.waveform import analyze_audio_quality
from app.config import Settings
from app.core.exceptions import ServiceUnavailableException, ValidationException
from app.workers import base as worker_base
from app.workers.celery_app import celery_app, create_celery_app


def _write_sine_audio(
    path: Path,
    *,
    sample_rate: int = 44100,
    duration: float = 2.0,
    channels: int = 2,
    amplitude: float = 0.2,
    leading_silence: float = 0.0,
    trailing_silence: float = 0.0,
    fmt: str = "WAV",
) -> None:
    lead_n = int(round(leading_silence * sample_rate))
    active_n = int(round(duration * sample_rate))
    trail_n = int(round(trailing_silence * sample_rate))

    t = np.arange(active_n, dtype=np.float32) / float(sample_rate)
    tone = amplitude * np.sin(2.0 * math.pi * 440.0 * t)
    if channels == 2:
        active = np.stack([tone, tone * 0.8], axis=1)
    else:
        active = tone[:, None]

    parts = []
    if lead_n > 0:
        parts.append(np.zeros((lead_n, channels), dtype=np.float32))
    parts.append(active)
    if trail_n > 0:
        parts.append(np.zeros((trail_n, channels), dtype=np.float32))

    data = np.vstack(parts)
    sf.write(str(path), data, sample_rate, format=fmt)


def test_celery_configuration_and_task_registration(test_settings: Settings) -> None:
    """Celery app uses JSON serialization, UTC, timeouts, and registers all expected tasks."""
    cfg = test_settings.model_copy(
        update={"redis_url": "redis://localhost:6379/1"}
    )
    app = create_celery_app(cfg)
    assert app.conf.task_serializer == "json"
    assert app.conf.result_serializer == "json"
    assert app.conf.accept_content == ["json"]
    assert app.conf.timezone == "UTC"
    assert app.conf.enable_utc is True
    assert app.conf.task_acks_late is True
    assert app.conf.worker_prefetch_multiplier == 1
    assert app.conf.task_soft_time_limit == cfg.celery_task_soft_time_limit_seconds
    assert app.conf.task_time_limit == cfg.celery_task_time_limit_seconds

    import app.workers.cleanup_tasks  # noqa: F401
    import app.workers.media_tasks  # noqa: F401
    import app.workers.recognition_tasks  # noqa: F401

    expected_tasks = {
        "app.workers.media_tasks.process_media_job",
        "app.workers.recognition_tasks.recognize_media_job",
        "app.workers.recognition_tasks.full_pipeline_job",
        "app.workers.cleanup_tasks.cleanup_temp_workspaces",
    }
    assert expected_tasks.issubset(set(celery_app.tasks.keys()))


def test_worker_db_session_always_closes_on_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """worker_db_session must close the SQLAlchemy session even when tasks fail."""
    mock_db = MagicMock()
    monkeypatch.setattr(worker_base, "get_session_factory", lambda: (lambda: mock_db))

    with pytest.raises(RuntimeError):
        with worker_base.worker_db_session() as db:
            assert db is mock_db
            raise RuntimeError("worker crash")

    mock_db.close.assert_called_once()


def test_worker_retry_vs_permanent_error_classification(test_settings: Settings) -> None:
    """Transient errors trigger bounded retry; permanent errors fail immediately."""
    mock_db = MagicMock()
    mock_job = MagicMock()
    mock_job.id = uuid.uuid4()

    class DummyRetry(Exception):
        pass

    mock_task = MagicMock()
    mock_task.name = "dummy"
    mock_task.request.retries = 0
    mock_task.retry.side_effect = DummyRetry()

    # Transient error -> triggers retry
    with pytest.raises(DummyRetry):
        worker_base.handle_worker_exception(
            task=mock_task,
            db=mock_db,
            job=mock_job,
            exc=ServiceUnavailableException("temporary outage"),
            settings=test_settings,
        )
    assert mock_job.status == "queued"
    assert mock_job.current_step == "retrying"

    # Retries exhausted -> permanently failed
    mock_task.request.retries = test_settings.celery_max_retries
    res_exhausted = worker_base.handle_worker_exception(
        task=mock_task,
        db=mock_db,
        job=mock_job,
        exc=ServiceUnavailableException("still down"),
        settings=test_settings,
    )
    assert res_exhausted["status"] == "failed"
    assert mock_job.status == "failed"

    # Permanent validation / timeout errors -> never retried even at retries=0
    mock_task.request.retries = 0
    mock_task.retry.reset_mock()
    res_perm = worker_base.handle_worker_exception(
        task=mock_task,
        db=mock_db,
        job=mock_job,
        exc=ValidationException("bad audio", error_code="INVALID_AUDIO_STREAM"),
        settings=test_settings,
    )
    assert res_perm["status"] == "failed"
    assert res_perm["error_code"] == "INVALID_AUDIO_STREAM"
    mock_task.retry.assert_not_called()

    res_soft = worker_base.handle_worker_exception(
        task=mock_task,
        db=mock_db,
        job=mock_job,
        exc=SoftTimeLimitExceeded(),
        settings=test_settings,
    )
    assert res_soft["error_code"] == "TASK_TIMEOUT"


@pytest.mark.parametrize(
    ("filename", "fmt"),
    [
        ("tone.wav", "WAV"),
        ("tone.flac", "FLAC"),
        ("tone.ogg", "OGG"),
    ],
)
def test_preprocessing_supports_formats_resampling_and_mono_downmix(
    test_settings: Settings,
    tmp_path: Path,
    filename: str,
    fmt: str,
) -> None:
    """Decodes WAV/FLAC/OGG, downmixes stereo to mono, resamples 44.1kHz -> 16kHz."""
    src_path = tmp_path / filename
    out_path = tmp_path / f"{filename}.out.wav"
    _write_sine_audio(
        src_path,
        sample_rate=44100,
        duration=2.0,
        channels=2,
        amplitude=0.1,
        fmt=fmt,
    )

    cfg = test_settings.model_copy(
        update={
            "preprocessing_target_sample_rate": 16000,
            "preprocessing_target_channels": 1,
            "preprocessing_trim_silence": False,
        }
    )
    res = preprocess_audio_file(src_path, out_path, settings=cfg)
    assert out_path.is_file()
    assert res.sample_rate == 16000
    assert res.channels == 1
    assert abs(res.duration_seconds - 2.0) < 0.05
    assert "channels:1" in res.applied_transforms
    assert "resample:16000Hz" in res.applied_transforms
    assert res.metrics_after.clipping_detected is False
    assert abs(res.metrics_after.peak_dbfs - (-1.0)) < 0.1


def test_silence_trimming_clipping_protection_filters_and_noise_estimation(
    test_settings: Settings,
    tmp_path: Path,
) -> None:
    """Trims leading/trailing silence accurately, prevents clipping, and estimates noise floor."""
    src_path = tmp_path / "noisy_silence.wav"
    out_path = tmp_path / "cleaned.wav"

    # Build 1.5s quiet noise floor + 2.0s active tone + 1.0s silence
    sr = 16000
    rng = np.random.default_rng(42)
    lead = rng.normal(0.0, 0.0005, size=(int(1.5 * sr), 1)).astype(np.float32)
    t = np.arange(int(2.0 * sr), dtype=np.float32) / float(sr)
    active = (0.3 * np.sin(2.0 * math.pi * 300.0 * t))[:, None].astype(np.float32)
    trail = np.zeros((int(1.0 * sr), 1), dtype=np.float32)
    sf.write(str(src_path), np.vstack([lead, active, trail]), sr, subtype="PCM_16")

    cfg = test_settings.model_copy(
        update={
            "preprocessing_highpass_hz": 80.0,
            "preprocessing_lowpass_hz": 4000.0,
            "preprocessing_trim_silence": True,
            "preprocessing_silence_threshold_db": -40.0,
        }
    )
    res = preprocess_audio_file(src_path, out_path, settings=cfg)
    assert 1.4 <= res.trim_offset_seconds <= 1.6
    assert 0.9 <= res.trimmed_trailing_seconds <= 1.1
    assert res.metrics_before.estimated_noise_floor_dbfs < -50.0
    assert res.metrics_before.estimated_snr_db > 20.0
    assert "highpass:80Hz" in res.applied_transforms
    assert "lowpass:4000Hz" in res.applied_transforms
    assert "trim_silence" in res.applied_transforms
    assert res.metrics_after.clipping_detected is False

    # Pure silence is NOT amplified or trimmed away
    silent_path = tmp_path / "pure_silence.wav"
    silent_out = tmp_path / "silent_out.wav"
    sf.write(str(silent_path), np.zeros((sr * 2, 1), dtype=np.float32), sr, subtype="PCM_16")
    silent_res = preprocess_audio_file(silent_path, silent_out, settings=test_settings)
    assert silent_res.is_mostly_silent is True
    assert silent_res.trim_offset_seconds == 0.0
    assert silent_res.duration_seconds == 2.0

    # Clipping protection on overly hot signal
    hot = np.array([[2.5], [-3.0], [0.5]], dtype=np.float32)
    norm_hot, applied = peak_normalize_with_clipping_protection(hot, target_peak_dbfs=-1.0)
    assert applied is True
    assert float(np.max(np.abs(norm_hot))) <= 0.999


def test_empty_and_invalid_audio_rejected_in_preprocessing(
    test_settings: Settings,
    tmp_path: Path,
) -> None:
    """Empty and corrupted audio files raise clear ValidationExceptions."""
    empty_wav = tmp_path / "empty.wav"
    sf.write(str(empty_wav), np.zeros((0, 1), dtype=np.float32), 16000)
    with pytest.raises(ValidationException) as empty_exc:
        preprocess_audio_file(empty_wav, tmp_path / "o1.wav", settings=test_settings)
    assert empty_exc.value.error_code == "EMPTY_AUDIO_STREAM"

    corrupt = tmp_path / "corrupt.wav"
    corrupt.write_bytes(b"corrupted-audio-payload")
    with pytest.raises(ValidationException) as bad_exc:
        preprocess_audio_file(corrupt, tmp_path / "o2.wav", settings=test_settings)
    assert bad_exc.value.error_code == "INVALID_AUDIO_STREAM"
