"""Integration tests for background Job APIs, Celery task execution, and preprocessing timeline preservation."""

import io
import json
import math
from pathlib import Path
import subprocess
from unittest.mock import MagicMock
import uuid
import wave

from fastapi.testclient import TestClient
from kombu.exceptions import OperationalError
import numpy as np
import pytest
import soundfile as sf
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audio.extractor import MediaTools
from app.config import Settings
from app.dependencies import get_app_settings
from app.models.job import Job
from app.models.media import MediaFile
from app.models.recognition import Recognition
from app.recognition.base import MusicRecognitionProvider, ProviderTimeoutError
from app.recognition.registry import ProviderRegistry
from app.recognition.schemas import NormalizedTrackMatch, ProviderRecognitionResult
from app.recognition.service import RecognitionEngine
from app.services.storage_service import LocalStorageBackend
from app.workers import base as worker_base
from app.workers import media_tasks, recognition_tasks

AUTH_PREFIX = "/api/v1/auth"
MEDIA_PREFIX = "/api/v1/media"
JOBS_PREFIX = "/api/v1/jobs"
REC_PREFIX = "/api/v1/recognitions"


def _make_wav_with_leading_silence(
    *,
    leading_silence: float = 2.0,
    active_duration: float = 3.0,
    sample_rate: int = 16000,
) -> bytes:
    lead = np.zeros((int(leading_silence * sample_rate), 1), dtype=np.float32)
    t = np.arange(int(active_duration * sample_rate), dtype=np.float32) / float(sample_rate)
    tone = (0.25 * np.sin(2.0 * math.pi * 440.0 * t))[:, None].astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, np.vstack([lead, tone]), sample_rate, subtype="PCM_16", format="WAV")
    return buf.getvalue()


def _register_headers(client: TestClient, label: str = "jobuser") -> dict[str, str]:
    email = f"{label}.{uuid.uuid4().hex[:8]}@example.com"
    resp = client.post(
        f"{AUTH_PREFIX}/register",
        json={"full_name": "Job User", "email": email, "password": "JobPass123"},
    )
    assert resp.status_code == 201
    return {"Authorization": f"Bearer {resp.json()['tokens']['access_token']}"}


def _upload_wav(client: TestClient, headers: dict[str, str], wav_bytes: bytes, name: str = "track.wav") -> str:
    resp = client.post(
        f"{MEDIA_PREFIX}/upload",
        headers=headers,
        files={"file": (name, wav_bytes, "audio/wav")},
    )
    assert resp.status_code == 201
    return resp.json()["id"]


def _patch_ffmpeg_for_wav(monkeypatch: pytest.MonkeyPatch, duration: float) -> None:
    monkeypatch.setattr(
        "app.services.audio_service.check_ffmpeg_tools",
        lambda _s: MediaTools(ffmpeg_path="ffmpeg", ffprobe_path="ffprobe"),
    )
    probe_payload = {
        "format": {"format_name": "wav", "duration": str(duration)},
        "streams": [
            {
                "codec_type": "audio",
                "codec_name": "pcm_s16le",
                "sample_rate": "16000",
                "channels": 1,
                "duration": str(duration),
            }
        ],
    }
    monkeypatch.setattr(
        "app.audio.extractor.subprocess.run",
        lambda args, **kwargs: subprocess.CompletedProcess(
            args=args, returncode=0, stdout=json.dumps(probe_payload), stderr=""
        ),
    )


def _patch_worker_runtime(
    monkeypatch: pytest.MonkeyPatch,
    *,
    db_session: Session,
    settings: Settings,
) -> None:
    """Route worker tasks to the test's isolated DB session, temp storage, and settings."""
    class NonClosingSessionProxy:
        def __init__(self, inner: Session) -> None:
            self._inner = inner

        def __getattr__(self, item: str):
            return getattr(self._inner, item)

        def close(self) -> None:
            pass

    storage = LocalStorageBackend(Path(settings.media_storage_dir))
    monkeypatch.setattr(
        worker_base,
        "get_session_factory",
        lambda: (lambda: NonClosingSessionProxy(db_session)),
    )
    monkeypatch.setattr(media_tasks, "get_settings", lambda: settings)
    monkeypatch.setattr(media_tasks, "get_storage_backend", lambda _s: storage)
    monkeypatch.setattr(recognition_tasks, "get_settings", lambda: settings)
    monkeypatch.setattr(recognition_tasks, "get_storage_backend", lambda _s: storage)


def test_job_creation_duplicate_prevention_ownership_cancel_and_redis_unavailable(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Tests POST/GET/list/cancel job APIs, duplicate job guard, and Redis failure handling."""
    owner_headers = _register_headers(client, "jobowner")
    other_headers = _register_headers(client, "jobother")

    # Unauthenticated rejection
    assert client.get(JOBS_PREFIX).status_code == 401
    assert client.post(JOBS_PREFIX, json={"media_id": str(uuid.uuid4()), "job_type": "media_processing"}).status_code == 401

    wav_bytes = _make_wav_with_leading_silence(leading_silence=0.5, active_duration=1.5)
    media_id = _upload_wav(client, owner_headers, wav_bytes)

    # Recognition job rejected before media is processed
    premature = client.post(
        JOBS_PREFIX,
        headers=owner_headers,
        json={"media_id": media_id, "job_type": "recognition"},
    )
    assert premature.status_code == 422
    assert premature.json()["error"]["code"] == "MEDIA_NOT_PROCESSED"

    # Other user cannot schedule job on owner's media
    forbidden_create = client.post(
        JOBS_PREFIX,
        headers=other_headers,
        json={"media_id": media_id, "job_type": "media_processing"},
    )
    assert forbidden_create.status_code == 403

    # Redis unavailable during dispatch -> 503 QUEUE_UNAVAILABLE and failed Job record
    def _broken_dispatch(*args, **kwargs):
        raise OperationalError("Redis unavailable")

    monkeypatch.setattr(media_tasks.process_media_job, "apply_async", _broken_dispatch)
    redis_down = client.post(
        JOBS_PREFIX,
        headers=owner_headers,
        json={"media_id": media_id, "job_type": "media_processing"},
    )
    assert redis_down.status_code == 503
    assert redis_down.json()["error"]["code"] == "QUEUE_UNAVAILABLE"

    # Successful dispatch with mocked Celery apply_async
    fake_async = MagicMock()
    fake_async.id = "celery-task-123"
    monkeypatch.setattr(media_tasks.process_media_job, "apply_async", lambda *a, **kw: fake_async)

    created = client.post(
        JOBS_PREFIX,
        headers=owner_headers,
        json={"media_id": media_id, "job_type": "media_processing"},
    )
    assert created.status_code == 202
    job_body = created.json()
    job_id = job_body["id"]
    assert job_body["status"] == "queued"
    assert job_body["task_id"] == "celery-task-123"
    assert job_body["progress"] == 0

    # Duplicate active job prevented -> 409 Conflict
    dup = client.post(
        JOBS_PREFIX,
        headers=owner_headers,
        json={"media_id": media_id, "job_type": "media_processing"},
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "DUPLICATE_ACTIVE_JOB"

    # Ownership enforced on GET and cancel
    assert client.get(f"{JOBS_PREFIX}/{job_id}", headers=other_headers).status_code == 403
    assert client.post(f"{JOBS_PREFIX}/{job_id}/cancel", headers=other_headers).status_code == 403
    assert client.get(JOBS_PREFIX, headers=other_headers).json()["total"] == 0

    # Safe cancellation
    monkeypatch.setattr("app.services.job_service.celery_app.control.revoke", lambda *a, **kw: None)
    cancelled = client.post(f"{JOBS_PREFIX}/{job_id}/cancel", headers=owner_headers)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"

    # Cannot cancel already terminal job -> 409
    recancel = client.post(f"{JOBS_PREFIX}/{job_id}/cancel", headers=owner_headers)
    assert recancel.status_code == 409
    assert recancel.json()["error"]["code"] == "JOB_ALREADY_TERMINAL"


def test_upload_background_processing_preprocessing_and_timeline_recognition(
    client: TestClient,
    db_session: Session,
    isolated_settings: Settings,
    media_tmp_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Upload -> background process+preprocess -> multi-segment recognition preserves original timestamps."""
    headers = _register_headers(client, "e2epipe")
    # 2.0s leading silence + 3.0s active tone = 5.0s total
    wav_bytes = _make_wav_with_leading_silence(leading_silence=2.0, active_duration=3.0)
    media_id = _upload_wav(client, headers, wav_bytes, name="silenced_song.wav")

    _patch_ffmpeg_for_wav(monkeypatch, duration=5.0)
    _patch_worker_runtime(monkeypatch, db_session=db_session, settings=isolated_settings)

    # 1. Queue and execute background media_processing job
    fake_proc_async = MagicMock()
    fake_proc_async.id = "proc-task-1"
    monkeypatch.setattr(media_tasks.process_media_job, "apply_async", lambda *a, **kw: fake_proc_async)

    proc_job_resp = client.post(
        JOBS_PREFIX,
        headers=headers,
        json={"media_id": media_id, "job_type": "media_processing"},
    )
    assert proc_job_resp.status_code == 202
    proc_job_id = proc_job_resp.json()["id"]

    proc_result = media_tasks.process_media_job.run(proc_job_id)
    assert proc_result["upload_status"] == "processed"
    assert proc_result["preprocessed"] is True
    assert 1.9 <= proc_result["trim_offset_seconds"] <= 2.1

    # Verify original upload and extracted files are preserved separately from preprocessed artifact
    media_row = db_session.scalar(select(MediaFile).where(MediaFile.id == uuid.UUID(media_id)))
    assert media_row is not None
    assert media_row.processed_storage_key is not None
    assert media_row.preprocessed_storage_key is not None
    assert (media_tmp_dir / media_row.storage_key).read_bytes() == wav_bytes
    assert (media_tmp_dir / media_row.processed_storage_key).is_file()
    assert (media_tmp_dir / media_row.preprocessed_storage_key).is_file()

    # Check GET /media/{id} reflects preprocessing metadata safely without storage keys
    media_meta = client.get(f"{MEDIA_PREFIX}/{media_id}", headers=headers).json()
    assert media_meta["preprocessed_file_size"] > 0
    assert 1.9 <= media_meta["trim_offset_seconds"] <= 2.1
    assert "storage_key" not in media_meta

    # 2. Queue and execute background recognition job
    class MockMatchProvider(MusicRecognitionProvider):
        @property
        def name(self) -> str:
            return "audd"

        def is_available(self) -> bool:
            return True

        def recognize(self, audio_bytes: bytes, *, filename: str = "sample.wav", mime_type: str = "audio/wav") -> ProviderRecognitionResult:
            return ProviderRecognitionResult(
                "audd",
                True,
                [
                    NormalizedTrackMatch(
                        title="Aligned Song",
                        artist="Timeline Band",
                        isrc="ISRC-TIMELINE-1",
                        provider="audd",
                    )
                ],
            )

    rec_engine = RecognitionEngine(
        registry=ProviderRegistry({"audd": MockMatchProvider()}),
        settings=isolated_settings,
    )
    monkeypatch.setattr(
        recognition_tasks,
        "create_provider_registry",
        lambda _s: ProviderRegistry({"audd": MockMatchProvider()}),
    )

    fake_rec_async = MagicMock()
    fake_rec_async.id = "rec-task-1"
    monkeypatch.setattr(recognition_tasks.recognize_media_job, "apply_async", lambda *a, **kw: fake_rec_async)

    rec_job_resp = client.post(
        JOBS_PREFIX,
        headers=headers,
        json={"media_id": media_id, "job_type": "recognition"},
    )
    assert rec_job_resp.status_code == 202
    rec_job_id = rec_job_resp.json()["id"]

    rec_result = recognition_tasks.recognize_media_job.run(rec_job_id)
    assert rec_result["recognition_status"] == "matched"
    assert rec_result["matches_count"] == 1

    job_status_resp = client.get(f"{JOBS_PREFIX}/{rec_job_id}", headers=headers)
    assert job_status_resp.status_code == 200
    assert job_status_resp.json()["status"] == "completed"
    assert job_status_resp.json()["progress"] == 100

    rec_id = rec_result["recognition_id"]
    rec_detail = client.get(f"{REC_PREFIX}/{rec_id}", headers=headers).json()
    assert rec_detail["status"] == "matched"
    # Segment [0..3] on trimmed audio shifted by trim_offset (~2.0s) back to original timeline (~2.0..5.0)!
    match = rec_detail["matches"][0]
    assert 1.9 <= match["start_time"] <= 2.1
    assert 4.8 <= match["end_time"] <= 5.1


def test_full_pipeline_job_and_transient_retry_behavior(
    client: TestClient,
    db_session: Session,
    isolated_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Tests full_pipeline background job and Celery retry on transient provider timeout."""
    headers = _register_headers(client, "fullpipe")
    wav_bytes = _make_wav_with_leading_silence(leading_silence=0.0, active_duration=2.0)
    media_id = _upload_wav(client, headers, wav_bytes, name="full.wav")

    _patch_ffmpeg_for_wav(monkeypatch, duration=2.0)
    _patch_worker_runtime(monkeypatch, db_session=db_session, settings=isolated_settings)

    class FlakyProvider(MusicRecognitionProvider):
        def __init__(self) -> None:
            self.calls = 0

        @property
        def name(self) -> str:
            return "audd"

        def is_available(self) -> bool:
            return True

        def recognize(self, audio_bytes: bytes, *, filename: str = "sample.wav", mime_type: str = "audio/wav") -> ProviderRecognitionResult:
            self.calls += 1
            if self.calls == 1:
                raise ProviderTimeoutError("audd", "transient timeout")
            return ProviderRecognitionResult(
                "audd",
                True,
                [NormalizedTrackMatch(title="Recovered Track", artist="Retry Band", provider="audd")],
            )

    flaky = FlakyProvider()
    no_fb = isolated_settings.model_copy(update={"recognition_fallback_enabled": False})
    monkeypatch.setattr(recognition_tasks, "get_settings", lambda: no_fb)
    monkeypatch.setattr(
        recognition_tasks,
        "create_provider_registry",
        lambda _s: ProviderRegistry({"audd": flaky}),
    )

    fake_async = MagicMock()
    fake_async.id = "full-task-1"
    monkeypatch.setattr(recognition_tasks.full_pipeline_job, "apply_async", lambda *a, **kw: fake_async)

    resp = client.post(
        JOBS_PREFIX,
        headers=headers,
        json={"media_id": media_id, "job_type": "full_pipeline"},
    )
    assert resp.status_code == 202
    job_id = resp.json()["id"]

    # First attempt hits transient timeout -> Celery retry raises Retry
    with pytest.raises(Exception) as retry_exc:
        recognition_tasks.full_pipeline_job.apply(args=[job_id], throw=True)
    assert "transient timeout" in str(retry_exc.value) or retry_exc.type.__name__ == "Retry"

    # Second attempt succeeds
    job_row = db_session.scalar(select(Job).where(Job.id == uuid.UUID(job_id)))
    assert job_row is not None
    assert job_row.status == "queued"

    result = recognition_tasks.full_pipeline_job.run(job_id)
    assert result["recognition_status"] == "matched"
    assert result["matches_count"] == 1
    db_session.refresh(job_row)
    assert job_row.status == "completed"
    assert job_row.progress == 100
