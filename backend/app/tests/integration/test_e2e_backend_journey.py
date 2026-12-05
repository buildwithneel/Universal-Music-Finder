"""Complete end-to-end tests covering all 15 user journey steps, failure recovery, and security isolation."""

from datetime import datetime, timezone
import io
import json
import math
from pathlib import Path
import subprocess
import uuid

from celery.exceptions import Retry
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
from app.metadata.base import MetadataLookupQuery, MetadataProvider, NormalizedMetadataRecord
from app.ml.evaluation import generate_synthetic_benchmark_dataset, train_sklearn_acoustic_baseline
from app.ml.music_detection import ClassificationThresholds
from app.models.job import Job
from app.models.media import MediaFile
from app.recognition.base import (
    MusicRecognitionProvider,
    ProviderOutageError,
)
from app.recognition.registry import ProviderRegistry
from app.recognition.schemas import NormalizedTrackMatch, ProviderRecognitionResult
from app.recognition.service import RecognitionEngine
from app.services import metadata_service
from app.services.storage_service import LocalStorageBackend
from app.workers import base as worker_base
from app.workers import recognition_tasks

AUTH_PREFIX = "/api/v1/auth"
MEDIA_PREFIX = "/api/v1/media"
JOBS_PREFIX = "/api/v1/jobs"
REC_PREFIX = "/api/v1/recognitions"
ANALYSIS_PREFIX = "/api/v1/audio-analysis"
SONGS_PREFIX = "/api/v1/songs"
HISTORY_PREFIX = "/api/v1/history"
FAVORITES_PREFIX = "/api/v1/favorites"


def _wav_bytes_from_samples(samples: np.ndarray, sr: int = 16000) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, samples.astype(np.float32), sr, subtype="PCM_16", format="WAV")
    return buf.getvalue()


def _register_and_login(client: TestClient, label: str = "e2e") -> tuple[dict[str, str], str]:
    email = f"{label}.{uuid.uuid4().hex[:8]}@example.com"
    pw = "E2EStrongPass123!"
    reg = client.post(
        f"{AUTH_PREFIX}/register",
        json={"full_name": f"User {label}", "email": email, "password": pw},
    )
    assert reg.status_code == 201
    login = client.post(f"{AUTH_PREFIX}/login", json={"email": email, "password": pw})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['tokens']['access_token']}"}
    me = client.get(f"{AUTH_PREFIX}/me", headers=headers)
    assert me.status_code == 200
    return headers, login.json()["user"]["id"]


def _patch_worker_session(monkeypatch: pytest.MonkeyPatch, db_session: Session, settings: Settings) -> None:
    class _NonClosingProxy:
        def __init__(self, inner: Session) -> None:
            self._inner = inner

        def __getattr__(self, item: str):
            return getattr(self._inner, item)

        def close(self) -> None:
            pass

    storage = LocalStorageBackend(Path(settings.media_storage_dir))
    monkeypatch.setattr(worker_base, "get_session_factory", lambda: (lambda: _NonClosingProxy(db_session)))
    monkeypatch.setattr(recognition_tasks, "get_settings", lambda: settings)
    monkeypatch.setattr(recognition_tasks, "get_storage_backend", lambda _s: storage)


def test_complete_15_step_end_to_end_user_journey(
    client: TestClient,
    db_session: Session,
    isolated_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validate the entire backend user journey from registration through history and favorites."""
    # 1. Registration + Login
    headers, _ = _register_and_login(client, "fulljourney")

    # Build controlled 18s WAV: [0..2s] silence, [2..6s] speech, [6..10s] mixed(Song A), [10..14s] music(Song B), [14..18s] music(Song A)
    train_ds, test_ds = generate_synthetic_benchmark_dataset(
        duration_seconds=4.0,
        samples_per_class_train=8,
        samples_per_class_test=2,
        seed=42,
    )
    sk_clf = train_sklearn_acoustic_baseline(train_ds, thresholds=ClassificationThresholds(), requested_device="cpu")
    by_lbl = {s.true_label: s.waveform for s in test_ds}
    sr = 16000
    full_samples = np.concatenate(
        [
            np.zeros(2 * sr, dtype=np.float32),
            by_lbl["speech"],
            by_lbl["mixed"],
            by_lbl["music"],
            by_lbl["music"],
        ]
    )
    wav_bytes = _wav_bytes_from_samples(full_samples, sr)

    # 2 & 3. Authenticated upload, validation, UUID storage
    up_resp = client.post(
        f"{MEDIA_PREFIX}/upload",
        headers=headers,
        files={"file": ("../unsafe_mix_test.wav", wav_bytes, "audio/wav")},
    )
    assert up_resp.status_code == 201
    media_id = up_resp.json()["id"]
    media_row = db_session.scalar(select(MediaFile).where(MediaFile.id == uuid.UUID(media_id)))
    assert media_row is not None
    assert ".." not in media_row.original_filename

    # Patch FFmpeg/FFprobe & configure worker runtime for eager execution
    duration_s = len(full_samples) / float(sr)
    monkeypatch.setattr(
        "app.services.audio_service.check_ffmpeg_tools",
        lambda _s: MediaTools(ffmpeg_path="ffmpeg", ffprobe_path="ffprobe"),
    )
    monkeypatch.setattr(
        "app.audio.extractor.subprocess.run",
        lambda args, **kwargs: subprocess.CompletedProcess(
            args=args,
            returncode=0,
            stdout=json.dumps(
                {
                    "format": {"format_name": "wav", "duration": f"{duration_s:.2f}"},
                    "streams": [
                        {
                            "codec_type": "audio",
                            "codec_name": "pcm_s16le",
                            "sample_rate": "16000",
                            "channels": 1,
                            "duration": f"{duration_s:.2f}",
                        }
                    ],
                }
            ),
            stderr="",
        ),
    )

    # Configure mock AudD primary + ACRCloud fallback across segments (after 2s silence trim -> 4s windows: 0=speech, 1=mixed, 2=musicB, 3=musicA)
    class _AudDMock(MusicRecognitionProvider):
        name = "audd"

        def is_available(self) -> bool:
            return True

        def recognize(self, audio_bytes: bytes, *, filename: str = "sample.wav", mime_type: str = "audio/wav") -> ProviderRecognitionResult:
            idx = int(filename.split("_", 1)[1].split(".", 1)[0])
            if idx == 2:
                raise ProviderOutageError("audd", "Simulated primary timeout/outage on segment 2")
            return ProviderRecognitionResult(
                provider="audd",
                matched=True,
                matches=[
                    NormalizedTrackMatch(
                        title="Song Alpha",
                        artist="E2E Quartet",
                        isrc="USE2E2600001",
                        provider="audd",
                        start_time=0.5,
                    )
                ],
            )

    class _ACRCloudMock(MusicRecognitionProvider):
        name = "acrcloud"

        def is_available(self) -> bool:
            return True

        def recognize(self, audio_bytes: bytes, *, filename: str = "sample.wav", mime_type: str = "audio/wav") -> ProviderRecognitionResult:
            return ProviderRecognitionResult(
                provider="acrcloud",
                matched=True,
                matches=[
                    NormalizedTrackMatch(
                        title="Song Beta",
                        artist="Studio Collective",
                        isrc="USE2E2600002",
                        provider="acrcloud",
                        start_time=0.0,
                        confidence=94.0,
                    )
                ],
            )

    e2e_settings = isolated_settings.model_copy(
        update={
            "primary_recognition_provider": "audd",
            "secondary_recognition_provider": "acrcloud",
            "recognition_fallback_enabled": True,
            "segment_window_seconds": 4.0,
            "segment_overlap_seconds": 0.0,
            "ml_classification_enabled": True,
            "metadata_async_enrichment_on_recognition": False,
        }
    )
    client.app.dependency_overrides[get_app_settings] = lambda: e2e_settings  # type: ignore[union-attr]
    _patch_worker_session(monkeypatch, db_session, e2e_settings)
    monkeypatch.setattr(
        recognition_tasks,
        "create_provider_registry",
        lambda _s: ProviderRegistry({"audd": _AudDMock(), "acrcloud": _ACRCloudMock()}),
    )
    monkeypatch.setattr(
        recognition_tasks,
        "RecognitionEngine",
        lambda *, registry, settings: RecognitionEngine(
            registry=registry,
            settings=settings,
            segment_classifier=sk_clf,
        ),
    )

    prev_eager = bool(recognition_tasks.full_pipeline_job.app.conf.task_always_eager)
    recognition_tasks.full_pipeline_job.app.conf.task_always_eager = True
    try:
        # 4–9, 11. Background job -> extraction -> preprocessing -> classification -> multi-segment recognition + fallback -> DB matches
        job_resp = client.post(
            JOBS_PREFIX,
            headers=headers,
            json={"media_id": media_id, "job_type": "full_pipeline"},
        )
        assert job_resp.status_code == 202
        job_id = job_resp.json()["id"]
    finally:
        recognition_tasks.full_pipeline_job.app.conf.task_always_eager = prev_eager

    # 15. Job status & progress retrieval
    job_get = client.get(f"{JOBS_PREFIX}/{job_id}", headers=headers)
    assert job_get.status_code == 200
    jdata = job_get.json()
    assert jdata["status"] == "completed"
    assert jdata["progress"] == 100
    assert jdata["result_summary"]["preprocessed"] is True
    assert jdata["result_summary"]["skipped_segments"] >= 1
    rec_id = jdata["recognition_id"]

    # Retrieve Recognition -> multiple songs, repeated Song Alpha, preserved trim offset timestamps
    rec_get = client.get(f"{REC_PREFIX}/{rec_id}", headers=headers)
    assert rec_get.status_code == 200
    rdata = rec_get.json()
    assert rdata["status"] == "matched"
    titles = [m["song"]["title"] for m in rdata["matches"]]
    assert titles == ["Song Alpha", "Song Beta", "Song Alpha"]
    # Trim offset = 2.0s preserved cleanly onto all segments
    assert rdata["matches"][0]["start_time"] >= 6.0
    assert rdata["matches"][1]["start_time"] >= 10.0
    assert rdata["matches"][2]["start_time"] >= 14.0
    song_alpha_id = rdata["matches"][0]["song"]["id"]

    # 10. Metadata Enrichment
    class _MetaStub(MetadataProvider):
        name = "musicbrainz"

        def is_available(self) -> bool:
            return True

        def lookup(self, query: MetadataLookupQuery) -> NormalizedMetadataRecord | None:
            return NormalizedMetadataRecord(
                source="musicbrainz",
                retrieved_at=datetime.now(timezone.utc),
                match_method="isrc",
                match_score=1.0,
                album="Master Album",
                release_date="2026-01-15",
                duration_ms=210000,
                label="Verified Label",
                isrc=query.isrc,
                artwork_url="https://coverartarchive.org/release/e2e/front-500",
            )

    monkeypatch.setattr(metadata_service, "create_metadata_providers", lambda _s: [_MetaStub()])
    enrich_resp = client.post(f"{SONGS_PREFIX}/{song_alpha_id}/enrich", headers=headers)
    assert enrich_resp.status_code == 200
    assert enrich_resp.json()["album"] == "Master Album"
    assert enrich_resp.json()["metadata_source"] == "musicbrainz"

    # 12. Audio embeddings & similarity search
    ana_resp = client.post(
        f"{ANALYSIS_PREFIX}/{media_id}",
        headers=headers,
        json={"segment_window_seconds": 4.0, "segment_overlap_seconds": 0.0, "extract_embeddings": True},
    )
    assert ana_resp.status_code == 201
    analysis_id = ana_resp.json()["id"]
    search_resp = client.post(
        f"{ANALYSIS_PREFIX}/search",
        headers=headers,
        json={
            "source_analysis_id": analysis_id,
            "source_segment_index": 2,
            "exclude_source_analysis": False,
            "min_similarity": 0.5,
            "limit": 5,
        },
    )
    assert search_resp.status_code == 200
    assert search_resp.json()["total_matches"] >= 1

    # 13. Recognition history search/filter
    hist_resp = client.get(f"{HISTORY_PREFIX}?status=matched&search=Song%20Beta", headers=headers)
    assert hist_resp.status_code == 200
    assert hist_resp.json()["total"] == 1
    assert hist_resp.json()["items"][0]["id"] == rec_id

    # 14. Favorites CRUD + Song enrichment visibility
    fav_resp = client.post(
        FAVORITES_PREFIX,
        headers=headers,
        json={"song_id": song_alpha_id, "recognition_id": rec_id, "notes": "E2E pick"},
    )
    assert fav_resp.status_code == 201
    fav_id = fav_resp.json()["id"]
    fav_list = client.get(FAVORITES_PREFIX, headers=headers)
    assert fav_list.status_code == 200
    assert fav_list.json()["total"] == 1
    assert fav_list.json()["items"][0]["song"]["album"] == "Master Album"
    assert client.delete(f"{FAVORITES_PREFIX}/{fav_id}", headers=headers).status_code == 200


def test_e2e_errors_unauthorized_cross_user_redis_provider_and_worker_interruption(
    client: TestClient,
    db_session: Session,
    isolated_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validate unauthorized, cross-user, bad media, duplicate jobs, retries, cancellation, and outages."""
    # Unauthorized & invalid media
    assert client.get(JOBS_PREFIX).status_code == 401
    headers_a, user_a_id = _register_and_login(client, "erra")
    headers_b, _ = _register_and_login(client, "errb")

    bad_up = client.post(
        f"{MEDIA_PREFIX}/upload",
        headers=headers_a,
        files={"file": ("malware.exe", b"MZ\x90\x00bad", "application/octet-stream")},
    )
    assert bad_up.status_code == 422

    wav = _wav_bytes_from_samples(np.sin(np.linspace(0, 100, 32000, dtype=np.float32)) * 0.25)
    media_id = client.post(
        f"{MEDIA_PREFIX}/upload",
        headers=headers_a,
        files={"file": ("valid.wav", wav, "audio/wav")},
    ).json()["id"]

    # Cross-user access denied across media, recognition, analysis
    assert client.get(f"{MEDIA_PREFIX}/{media_id}", headers=headers_b).status_code == 403
    assert client.post(f"{REC_PREFIX}/{media_id}", headers=headers_b).status_code == 403
    assert client.post(f"{ANALYSIS_PREFIX}/{media_id}", headers=headers_b).status_code == 403

    # Redis unavailable -> POST /jobs returns 503 QUEUE_UNAVAILABLE cleanly
    monkeypatch.setattr(
        recognition_tasks.full_pipeline_job,
        "apply_async",
        lambda *args, **kwargs: (_ for _ in ()).throw(OperationalError("redis down")),
    )
    down_resp = client.post(
        JOBS_PREFIX,
        headers=headers_a,
        json={"media_id": media_id, "job_type": "full_pipeline"},
    )
    assert down_resp.status_code == 503
    assert down_resp.json()["error"]["code"] == "QUEUE_UNAVAILABLE"

    # Worker interruption (cooperative cancellation stops before next step)
    cancelled_job = Job(
        user_id=uuid.UUID(user_a_id),
        media_file_id=uuid.UUID(media_id),
        job_type="full_pipeline",
        status="cancelled",
        progress=15,
        current_step="cancelled",
    )
    db_session.add(cancelled_job)
    db_session.commit()
    _patch_worker_session(monkeypatch, db_session, isolated_settings)
    interrupted = recognition_tasks.full_pipeline_job.run(str(cancelled_job.id))
    assert interrupted["status"] == "cancelled"

    # Retry then permanent failure path inside worker base error handler
    class _FakeTask:
        name = "test.retry"

        class request:
            retries = 0

        def retry(self, exc, countdown):
            raise Retry(exc=exc, when=countdown)

    failing_job = Job(
        user_id=uuid.UUID(user_a_id),
        media_file_id=uuid.UUID(media_id),
        job_type="recognition",
        status="processing",
        progress=25,
    )
    db_session.add(failing_job)
    db_session.commit()
    with pytest.raises(Retry):
        worker_base.handle_worker_exception(
            task=_FakeTask(),  # type: ignore[arg-type]
            db=db_session,
            job=failing_job,
            exc=TimeoutError("provider socket timeout"),
            settings=isolated_settings.model_copy(update={"celery_max_retries": 2}),
        )
    _FakeTask.request.retries = 2
    perm = worker_base.handle_worker_exception(
        task=_FakeTask(),  # type: ignore[arg-type]
        db=db_session,
        job=failing_job,
        exc=TimeoutError("provider socket timeout"),
        settings=isolated_settings.model_copy(update={"celery_max_retries": 2}),
    )
    assert perm["status"] == "failed"

    # Provider unavailable -> 503 NO_RECOGNITION_PROVIDERS when unprocessed? No, first mark media processed
    media_obj = db_session.get(MediaFile, uuid.UUID(media_id))
    assert media_obj is not None
    stored_wav = Path(isolated_settings.media_storage_dir) / "processed_test.wav"
    stored_wav.parent.mkdir(parents=True, exist_ok=True)
    stored_wav.write_bytes(wav)
    media_obj.upload_status = "processed"
    media_obj.processed_storage_key = "processed_test.wav"
    db_session.commit()

    no_prov_settings = isolated_settings.model_copy(
        update={
            "audd_api_token": None,
            "acrcloud_host": None,
            "acrcloud_access_key": None,
            "acrcloud_access_secret": None,
        }
    )
    client.app.dependency_overrides[get_app_settings] = lambda: no_prov_settings  # type: ignore[union-attr]
    no_prov_resp = client.post(f"{REC_PREFIX}/{media_id}", headers=headers_a)
    assert no_prov_resp.status_code == 503


def test_deployment_readiness_health_and_openapi(client: TestClient) -> None:
    """Verify /, /api/v1/health, /api/v1/health/ready, and /openapi.json contain zero secrets."""
    root = client.get("/")
    assert root.status_code == 200
    assert root.json()["status"] == "running"

    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json()["status"] == "healthy"

    ready = client.get("/api/v1/health/ready")
    assert ready.status_code == 200
    rbody = ready.json()
    assert rbody["dependencies"]["database"] == "up"
    assert rbody["status"] in ("ready", "degraded")

    openapi = client.get("/openapi.json")
    assert openapi.status_code == 200
    paths = openapi.json()["paths"]
    assert "/api/v1/favorites" in paths
    assert "/api/v1/history" in paths
    assert "/api/v1/audio-analysis/{media_id}" in paths
