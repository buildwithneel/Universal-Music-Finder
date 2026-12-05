"""Integration tests for AI/ML audio analysis, embedding search, recognition fallback, and jobs."""

import io
import json
import math
from pathlib import Path
import subprocess
import uuid

from fastapi.testclient import TestClient
import numpy as np
import pytest
import soundfile as sf
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audio.extractor import MediaTools
from app.config import Settings
from app.dependencies import get_app_settings, get_recognition_engine
from app.models.audio_analysis import AudioAnalysis, AudioEmbedding
from app.models.job import Job
from app.models.media import MediaFile
from app.recognition.base import MusicRecognitionProvider
from app.recognition.registry import ProviderRegistry
from app.recognition.schemas import NormalizedTrackMatch, ProviderRecognitionResult
from app.recognition.service import RecognitionEngine
from app.services.storage_service import LocalStorageBackend
from app.workers import base as worker_base

AUTH_PREFIX = "/api/v1/auth"
MEDIA_PREFIX = "/api/v1/media"
ANALYSIS_PREFIX = "/api/v1/audio-analysis"
JOBS_PREFIX = "/api/v1/jobs"
REC_PREFIX = "/api/v1/recognitions"


def _make_wav_from_array(samples: np.ndarray, sr: int = 16000) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, samples.astype(np.float32), sr, subtype="PCM_16", format="WAV")
    return buf.getvalue()


def _harmonic_music(freq_hz: float = 261.63, duration_s: float = 3.0, sr: int = 16000) -> np.ndarray:
    t = np.arange(int(duration_s * sr), dtype=np.float32) / float(sr)
    return (
        0.32 * np.sin(2.0 * math.pi * freq_hz * t)
        + 0.20 * np.sin(2.0 * math.pi * (freq_hz * 1.5) * t)
    ).astype(np.float32)


def _speech_like(duration_s: float = 3.0, sr: int = 16000) -> np.ndarray:
    rng = np.random.default_rng(17)
    n = int(duration_s * sr)
    t = np.arange(n, dtype=np.float32) / float(sr)
    gate = np.sin(2.0 * math.pi * 4.2 * t)
    voiced = (gate > 0.15).astype(np.float32) * (0.28 * np.sin(2.0 * math.pi * 130.0 * t))
    fric = ((gate > -0.15) & (gate <= 0.15)).astype(np.float32) * rng.normal(0.0, 0.14, n).astype(np.float32)
    return (voiced + fric).astype(np.float32)


def _register_and_upload_processed(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    *,
    wav_samples: np.ndarray,
    label: str = "mluser",
    headers: dict[str, str] | None = None,
) -> tuple[dict[str, str], str]:
    if headers is None:
        email = f"{label}.{uuid.uuid4().hex[:8]}@example.com"
        reg = client.post(
            f"{AUTH_PREFIX}/register",
            json={"full_name": "ML User", "email": email, "password": "MlUserPass123"},
        )
        assert reg.status_code == 201
        headers = {"Authorization": f"Bearer {reg.json()['tokens']['access_token']}"}

    wav_bytes = _make_wav_from_array(wav_samples, 16000)
    up = client.post(
        f"{MEDIA_PREFIX}/upload",
        headers=headers,
        files={"file": ("sample.wav", wav_bytes, "audio/wav")},
    )
    assert up.status_code == 201
    media_id = up.json()["id"]

    duration = len(wav_samples) / 16000.0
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
    proc = client.post(f"{MEDIA_PREFIX}/{media_id}/process", headers=headers)
    assert proc.status_code == 200
    return headers, media_id


def test_audio_analysis_endpoints_auth_ownership_and_limits(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify POST/GET audio-analysis auth, cross-user ownership, limits, and safe metadata."""
    # Unauthenticated check
    assert client.post(f"{ANALYSIS_PREFIX}/{uuid.uuid4()}").status_code == 401
    assert client.get(f"{ANALYSIS_PREFIX}/{uuid.uuid4()}").status_code == 401
    assert client.post(f"{ANALYSIS_PREFIX}/search", json={"query_vector": [0.1] * 16}).status_code == 401

    samples = np.concatenate([_harmonic_music(261.63, 4.0), _speech_like(4.0), np.zeros(32000, dtype=np.float32)])
    headers_a, media_a = _register_and_upload_processed(client, monkeypatch, wav_samples=samples, label="ownera")
    headers_b, media_b = _register_and_upload_processed(client, monkeypatch, wav_samples=_harmonic_music(440.0, 2.0), label="ownerb")

    # Cross-user analysis invocation forbidden
    forbidden_post = client.post(f"{ANALYSIS_PREFIX}/{media_a}", headers=headers_b)
    assert forbidden_post.status_code == 403

    # Invalid overlap >= window rejected
    bad_cfg = client.post(
        f"{ANALYSIS_PREFIX}/{media_a}",
        headers=headers_a,
        json={"segment_window_seconds": 4.0, "segment_overlap_seconds": 4.0},
    )
    assert bad_cfg.status_code == 422

    # Valid multi-segment analysis with 4s windows
    resp = client.post(
        f"{ANALYSIS_PREFIX}/{media_a}",
        headers=headers_a,
        json={"segment_window_seconds": 4.0, "segment_overlap_seconds": 0.0, "extract_embeddings": True},
    )
    assert resp.status_code == 201
    body = resp.json()
    analysis_id = body["id"]
    assert body["status"] == "completed"
    assert body["total_segments"] == 3
    assert body["silence_segments"] == 1
    assert body["embedding_dimension"] == 128
    assert body["embedding_model_name"] == "torchaudio_mel_stats"
    assert len(body["segments"]) == 3
    assert body["segments"][2]["label"] == "silence"
    assert body["segments"][2]["confidence"] is None
    assert body["segments"][0]["embedding"]["dimension"] == 128
    assert body["segments"][0]["embedding"]["normalized"] is True

    # No internal filesystem paths leaked anywhere in payload
    dumped = json.dumps(body)
    assert "uploads" not in dumped
    assert ".wav" not in dumped

    # GET ownership enforcement
    get_ok = client.get(f"{ANALYSIS_PREFIX}/{analysis_id}", headers=headers_a)
    assert get_ok.status_code == 200
    assert get_ok.json()["id"] == analysis_id

    get_forbidden = client.get(f"{ANALYSIS_PREFIX}/{analysis_id}", headers=headers_b)
    assert get_forbidden.status_code == 403

    # Also verify embedding vector persisted in PostgreSQL with unit norm
    stored_embs = list(
        db_session.scalars(select(AudioEmbedding).where(AudioEmbedding.analysis_id == uuid.UUID(analysis_id))).all()
    )
    assert len(stored_embs) == 3
    assert abs(float(np.linalg.norm(stored_embs[0].vector)) - 1.0) < 1e-3

    # Unprocessed media fails cleanly
    up_unproc = client.post(
        f"{MEDIA_PREFIX}/upload",
        headers=headers_b,
        files={"file": ("raw.wav", _make_wav_from_array(_harmonic_music(440.0, 1.5)), "audio/wav")},
    )
    unproc_resp = client.post(f"{ANALYSIS_PREFIX}/{up_unproc.json()['id']}", headers=headers_b)
    assert unproc_resp.status_code == 422
    assert media_b is not None


def test_audio_similarity_search_ranking_limits_and_ownership_isolation(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Similarity search ranks matching timbre highest, respects user ownership, and includes disclaimer."""
    headers_a, media_a1 = _register_and_upload_processed(
        client, monkeypatch, wav_samples=_harmonic_music(440.0, 3.0), label="searcha1"
    )
    _, media_a2 = _register_and_upload_processed(
        client,
        monkeypatch,
        wav_samples=np.concatenate([_speech_like(3.0), _harmonic_music(440.0, 3.0)]),
        label="searcha2",
        headers=headers_a,
    )
    headers_b, media_b1 = _register_and_upload_processed(
        client, monkeypatch, wav_samples=_harmonic_music(440.0, 3.0), label="searchb1"
    )

    a1 = client.post(
        f"{ANALYSIS_PREFIX}/{media_a1}",
        headers=headers_a,
        json={"segment_window_seconds": 3.0, "segment_overlap_seconds": 0.0},
    ).json()
    a2 = client.post(
        f"{ANALYSIS_PREFIX}/{media_a2}",
        headers=headers_a,
        json={"segment_window_seconds": 3.0, "segment_overlap_seconds": 0.0},
    ).json()
    b1 = client.post(
        f"{ANALYSIS_PREFIX}/{media_b1}",
        headers=headers_b,
        json={"segment_window_seconds": 3.0, "segment_overlap_seconds": 0.0},
    ).json()

    # Search using User A's first analysis -> should match User A's second segment of a2, NEVER User B's b1
    search_resp = client.post(
        f"{ANALYSIS_PREFIX}/search",
        headers=headers_a,
        json={
            "source_analysis_id": a1["id"],
            "source_segment_index": 0,
            "min_similarity": 0.5,
            "limit": 10,
            "exclude_source_analysis": True,
        },
    )
    assert search_resp.status_code == 200
    sbody = search_resp.json()
    assert sbody["vector_backend"] == "postgres_float_array_exact_cosine"
    assert sbody["similarity_metric"] == "cosine"
    assert "does not prove" in sbody["disclaimer"].lower()
    assert sbody["total_matches"] >= 1
    assert sbody["matches"][0]["media_file_id"] == media_a2
    assert sbody["matches"][0]["segment_index"] == 1
    assert all(m["media_file_id"] != media_b1 for m in sbody["matches"])

    # User B cannot search using User A's analysis_id
    cross_search = client.post(
        f"{ANALYSIS_PREFIX}/search",
        headers=headers_b,
        json={"source_analysis_id": a1["id"], "source_segment_index": 0},
    )
    assert cross_search.status_code == 403

    # Limit exceeding configured maximum returns 422
    over_limit = client.post(
        f"{ANALYSIS_PREFIX}/search",
        headers=headers_b,
        json={"source_analysis_id": b1["id"], "source_segment_index": 0, "limit": 199},
    )
    assert over_limit.status_code == 422


def test_background_audio_analysis_job_integration(
    client: TestClient,
    db_session: Session,
    isolated_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /api/v1/jobs supports job_type='audio_analysis' via Celery analyze_media_job."""
    headers, media_id = _register_and_upload_processed(
        client, monkeypatch, wav_samples=_harmonic_music(330.0, 2.5), label="jobml"
    )

    class NonClosingSessionProxy:
        def __init__(self, inner: Session) -> None:
            self._inner = inner

        def __getattr__(self, item: str):
            return getattr(self._inner, item)

        def close(self) -> None:
            pass

    storage = LocalStorageBackend(Path(isolated_settings.media_storage_dir))
    monkeypatch.setattr(worker_base, "get_session_factory", lambda: (lambda: NonClosingSessionProxy(db_session)))
    monkeypatch.setattr("app.workers.analysis_tasks.get_settings", lambda: isolated_settings)
    monkeypatch.setattr("app.workers.analysis_tasks.get_storage_backend", lambda _s: storage)

    eager_settings = isolated_settings.model_copy(update={"celery_task_always_eager": True})
    client.app.dependency_overrides[get_app_settings] = lambda: eager_settings  # type: ignore[union-attr]

    from app.workers import analysis_tasks

    prev_eager = bool(analysis_tasks.analyze_media_job.app.conf.task_always_eager)
    prev_prop = bool(getattr(analysis_tasks.analyze_media_job.app.conf, "task_eager_propagates", False))
    analysis_tasks.analyze_media_job.app.conf.task_always_eager = True
    analysis_tasks.analyze_media_job.app.conf.task_eager_propagates = True

    try:
        job_resp = client.post(
            JOBS_PREFIX,
            headers=headers,
            json={"media_id": media_id, "job_type": "audio_analysis"},
        )
        assert job_resp.status_code == 202
        job_id = job_resp.json()["id"]

        job_row = db_session.scalar(select(Job).where(Job.id == uuid.UUID(job_id)))
        assert job_row is not None
        assert job_row.status == "completed"
        assert job_row.progress == 100
        assert job_row.result_summary is not None
        analysis_id = job_row.result_summary["analysis_id"]

        analysis_get = client.get(f"{ANALYSIS_PREFIX}/{analysis_id}", headers=headers)
        assert analysis_get.status_code == 200
        assert analysis_get.json()["job_id"] == job_id
    finally:
        analysis_tasks.analyze_media_job.app.conf.task_always_eager = prev_eager
        analysis_tasks.analyze_media_job.app.conf.task_eager_propagates = prev_prop


def test_recognition_api_graceful_fallback_when_ml_unavailable(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Recognition API falls back cleanly when ML model weights are unavailable."""
    headers, media_id = _register_and_upload_processed(
        client, monkeypatch, wav_samples=_harmonic_music(440.0, 2.0), label="recml"
    )

    class SimpleMockProvider(MusicRecognitionProvider):
        @property
        def name(self) -> str:
            return "audd"

        def is_available(self) -> bool:
            return True

        def recognize(self, audio_bytes: bytes, *, filename: str = "sample.wav", mime_type: str = "audio/wav") -> ProviderRecognitionResult:
            return ProviderRecognitionResult(
                provider="audd",
                matched=True,
                matches=[NormalizedTrackMatch(title="Fallback Song", artist="Band", provider="audd")],
            )

    registry = ProviderRegistry({"audd": SimpleMockProvider()})
    ml_missing_settings = client.app.dependency_overrides[get_app_settings]().model_copy(  # type: ignore[union-attr]
        update={
            "primary_recognition_provider": "audd",
            "recognition_fallback_enabled": False,
            "ml_classification_enabled": True,
            "ml_classifier_backend": "panns_cnn14",
            "ml_classifier_weights_path": "nonexistent/weights.pth",
        }
    )
    client.app.dependency_overrides[get_recognition_engine] = lambda: RecognitionEngine(  # type: ignore[union-attr]
        registry=registry,
        settings=ml_missing_settings,
    )

    resp = client.post(f"{REC_PREFIX}/{media_id}", headers=headers)
    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "matched"
    assert data["skipped_segments"] == 0
    assert data["analysis_metadata"]["fallback_to_unfiltered"] is True
