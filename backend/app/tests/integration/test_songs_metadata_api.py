"""Integration tests for Song metadata retrieval/enrichment APIs and non-blocking recognition."""

from datetime import datetime, timezone
import io
import json
import subprocess
import uuid
import wave

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audio.extractor import MediaTools
from app.dependencies import get_recognition_engine
from app.metadata.base import MetadataLookupQuery, MetadataProvider, NormalizedMetadataRecord
from app.models.recognition import RecognitionMatch
from app.models.song import Song
from app.recognition.base import MusicRecognitionProvider
from app.recognition.registry import ProviderRegistry
from app.recognition.schemas import NormalizedTrackMatch, ProviderRecognitionResult
from app.recognition.service import RecognitionEngine
from app.services import metadata_service

AUTH_PREFIX = "/api/v1/auth"
MEDIA_PREFIX = "/api/v1/media"
REC_PREFIX = "/api/v1/recognitions"
SONGS_PREFIX = "/api/v1/songs"


def _make_wav_bytes(duration_s: float = 2.0, sr: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(b"\x01\x02" * int(duration_s * sr))
    return buf.getvalue()


def _register_headers(client: TestClient) -> dict[str, str]:
    reg = client.post(
        f"{AUTH_PREFIX}/register",
        json={
            "full_name": "Meta User",
            "email": f"meta.{uuid.uuid4().hex[:8]}@example.com",
            "password": "MetaPass123",
        },
    )
    assert reg.status_code == 201
    return {"Authorization": f"Bearer {reg.json()['tokens']['access_token']}"}


def test_songs_get_and_enrich_endpoints_with_caching_and_auth(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify GET/POST /api/v1/songs/{id}/enrich auth, ISRC matching, merge, and cache."""
    # Unauthenticated rejected
    assert client.get(f"{SONGS_PREFIX}/{uuid.uuid4()}").status_code == 401
    assert client.post(f"{SONGS_PREFIX}/{uuid.uuid4()}/enrich").status_code == 401

    headers = _register_headers(client)
    unique_isrc = f"US{uuid.uuid4().hex[:3].upper()}{int(uuid.uuid4().int % 10000000):07d}"
    song = Song(
        title="Horizon",
        artist="Pulse Ensemble",
        album=None,
        release_date="2023",
        isrc=unique_isrc,
        original_provider_metadata={"provider": "audd", "isrc": unique_isrc, "release_date": "2023"},
    )
    db_session.add(song)
    db_session.commit()
    db_session.refresh(song)

    calls = 0

    class _MockProvider(MetadataProvider):
        @property
        def name(self) -> str:
            return "musicbrainz"

        def is_available(self) -> bool:
            return True

        def lookup(self, query: MetadataLookupQuery) -> NormalizedMetadataRecord | None:
            nonlocal calls
            calls += 1
            return NormalizedMetadataRecord(
                source="musicbrainz",
                retrieved_at=datetime.now(timezone.utc),
                match_method="isrc",
                match_score=1.0,
                title="Horizon",
                artist="Pulse Ensemble",
                artists=["Pulse Ensemble"],
                album="Solar Sessions",
                release_date="2023-08-19",
                duration_ms=204000,
                label="Starlight Records",
                isrc=query.isrc,
                artwork_url="https://coverartarchive.org/release/abc/front-500",
                spotify_url="https://open.spotify.com/track/horizon",
            )

    monkeypatch.setattr(metadata_service, "create_metadata_providers", lambda _s: [_MockProvider()])

    enrich_resp = client.post(f"{SONGS_PREFIX}/{song.id}/enrich", headers=headers)
    assert enrich_resp.status_code == 200
    body = enrich_resp.json()
    assert body["album"] == "Solar Sessions"
    assert body["release_date"] == "2023-08-19"
    assert body["duration_ms"] == 204000
    assert body["label"] == "Starlight Records"
    assert body["artists"] == ["Pulse Ensemble"]
    assert body["metadata_source"] == "musicbrainz"
    assert body["metadata_enriched_at"] is not None
    assert body["original_provider_metadata"]["provider"] == "audd"
    assert calls == 1

    # Second call uses cache cleanly without hitting provider again unless force_refresh=true
    cached_resp = client.post(f"{SONGS_PREFIX}/{song.id}/enrich", headers=headers)
    assert cached_resp.status_code == 200
    assert calls == 1

    refreshed_resp = client.post(
        f"{SONGS_PREFIX}/{song.id}/enrich?force_refresh=true",
        headers=headers,
    )
    assert refreshed_resp.status_code == 200
    assert calls == 2

    get_resp = client.get(f"{SONGS_PREFIX}/{song.id}", headers=headers)
    assert get_resp.status_code == 200
    assert get_resp.json()["id"] == str(song.id)


def test_recognition_preserves_original_metadata_and_queues_async_enrichment(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Recognition immediately returns matches, saves original_provider_metadata, and dispatches Celery enrichment."""
    headers = _register_headers(client)
    up = client.post(
        f"{MEDIA_PREFIX}/upload",
        headers=headers,
        files={"file": ("track.wav", _make_wav_bytes(2.0), "audio/wav")},
    )
    media_id = up.json()["id"]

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
                    "format": {"format_name": "wav", "duration": "2.0"},
                    "streams": [
                        {
                            "codec_type": "audio",
                            "codec_name": "pcm_s16le",
                            "sample_rate": "16000",
                            "channels": 1,
                            "duration": "2.0",
                        }
                    ],
                }
            ),
            stderr="",
        ),
    )
    assert client.post(f"{MEDIA_PREFIX}/{media_id}/process", headers=headers).status_code == 200

    class _MockRecProvider(MusicRecognitionProvider):
        @property
        def name(self) -> str:
            return "audd"

        def is_available(self) -> bool:
            return True

        def recognize(self, audio_bytes: bytes, *, filename: str = "sample.wav", mime_type: str = "audio/wav") -> ProviderRecognitionResult:
            return ProviderRecognitionResult(
                provider="audd",
                matched=True,
                matches=[
                    NormalizedTrackMatch(
                        title="Async Track",
                        artist="Async Artist",
                        isrc="USASYNC26001",
                        provider="audd",
                        spotify_url="https://open.spotify.com/track/async1",
                    )
                ],
            )

    queued_song_batches: list[list[str]] = []
    from app.workers import metadata_tasks

    monkeypatch.setattr(
        metadata_tasks.enrich_songs_metadata_job,
        "apply_async",
        lambda args=None, **kwargs: queued_song_batches.append(list(args[0])) if args else None,
    )

    from app.dependencies import get_app_settings

    settings = client.app.dependency_overrides[get_app_settings]().model_copy(  # type: ignore[union-attr]
        update={
            "primary_recognition_provider": "audd",
            "recognition_fallback_enabled": False,
            "ml_classification_enabled": False,
            "celery_task_always_eager": False,
        }
    )
    client.app.dependency_overrides[get_recognition_engine] = lambda: RecognitionEngine(  # type: ignore[union-attr]
        registry=ProviderRegistry({"audd": _MockRecProvider()}),
        settings=settings,
    )
    client.app.dependency_overrides[get_app_settings] = lambda: settings  # type: ignore[union-attr]

    rec_resp = client.post(f"{REC_PREFIX}/{media_id}", headers=headers)
    assert rec_resp.status_code == 201
    rec_data = rec_resp.json()
    song_id = rec_data["matches"][0]["song"]["id"]

    assert queued_song_batches == [[song_id]]
    song_row = db_session.scalar(select(Song).where(Song.id == uuid.UUID(song_id)))
    assert song_row is not None
    assert song_row.original_provider_metadata is not None
    assert song_row.original_provider_metadata["provider"] == "audd"
    assert db_session.scalar(select(RecognitionMatch).where(RecognitionMatch.song_id == song_row.id)) is not None
