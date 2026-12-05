"""Integration tests for /api/v1/recognitions endpoints and PostgreSQL persistence."""

import io
import json
from pathlib import Path
import subprocess
import uuid
import wave

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audio.extractor import MediaTools
from app.config import Settings
from app.dependencies import get_recognition_engine
from app.models.recognition import Recognition, RecognitionMatch
from app.models.song import Song
from app.recognition.base import (
    MusicRecognitionProvider,
    ProviderAuthError,
    ProviderOutageError,
    ProviderRateLimitError,
    ProviderResponseError,
    ProviderTimeoutError,
)
from app.recognition.registry import ProviderRegistry
from app.recognition.schemas import NormalizedTrackMatch, ProviderRecognitionResult
from app.recognition.service import RecognitionEngine

AUTH_PREFIX = "/api/v1/auth"
MEDIA_PREFIX = "/api/v1/media"
REC_PREFIX = "/api/v1/recognitions"


def _make_wav_bytes(*, sample_rate: int = 16000, channels: int = 1, frames: int = 1600) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x01" * frames * channels)
    return buf.getvalue()


class FakeProvider(MusicRecognitionProvider):
    """Configurable mocked provider for integration testing."""

    def __init__(
        self,
        name: str,
        *,
        available: bool = True,
        result: ProviderRecognitionResult | None = None,
        error: Exception | None = None,
    ) -> None:
        self._name = name
        self._available = available
        self._result = result
        self._error = error

    @property
    def name(self) -> str:
        return self._name

    def is_available(self) -> bool:
        return self._available

    def recognize(
        self,
        audio_bytes: bytes,
        *,
        filename: str = "sample.wav",
        mime_type: str = "audio/wav",
    ) -> ProviderRecognitionResult:
        assert audio_bytes.startswith(b"RIFF")
        if self._error is not None:
            raise self._error
        assert self._result is not None
        return self._result


def _register_headers(client: TestClient, label: str = "rec") -> dict[str, str]:
    email = f"{label}.{uuid.uuid4().hex[:8]}@example.com"
    resp = client.post(
        f"{AUTH_PREFIX}/register",
        json={
            "full_name": f"Recognizer {label}",
            "email": email,
            "password": "RecognizePass123",
        },
    )
    assert resp.status_code == 201
    return {"Authorization": f"Bearer {resp.json()['tokens']['access_token']}"}


def _upload_and_process_wav(
    client: TestClient,
    headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    *,
    filename: str = "sample.wav",
) -> str:
    wav_bytes = _make_wav_bytes()
    up_resp = client.post(
        f"{MEDIA_PREFIX}/upload",
        headers=headers,
        files={"file": (filename, wav_bytes, "audio/wav")},
    )
    assert up_resp.status_code == 201
    media_id = up_resp.json()["id"]

    monkeypatch.setattr(
        "app.services.audio_service.check_ffmpeg_tools",
        lambda _s: MediaTools(ffmpeg_path="ffmpeg", ffprobe_path="ffprobe"),
    )
    probe_payload = {
        "format": {"format_name": "wav", "duration": "0.1"},
        "streams": [
            {
                "codec_type": "audio",
                "codec_name": "pcm_s16le",
                "sample_rate": "16000",
                "channels": 1,
                "duration": "0.1",
            }
        ],
    }
    monkeypatch.setattr(
        "app.audio.extractor.subprocess.run",
        lambda args, **kwargs: subprocess.CompletedProcess(
            args=args, returncode=0, stdout=json.dumps(probe_payload), stderr=""
        ),
    )

    proc_resp = client.post(f"{MEDIA_PREFIX}/{media_id}/process", headers=headers)
    assert proc_resp.status_code == 200
    return media_id


def _override_engine(
    client: TestClient,
    settings: Settings,
    *,
    audd: MusicRecognitionProvider,
    acrcloud: MusicRecognitionProvider,
) -> None:
    registry = ProviderRegistry({"audd": audd, "acrcloud": acrcloud})
    engine = RecognitionEngine(registry=registry, settings=settings)
    client.app.dependency_overrides[get_recognition_engine] = lambda: engine


def test_successful_recognition_persists_song_match_and_history(
    client: TestClient,
    db_session: Session,
    isolated_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Successful recognition saves Recognition, RecognitionMatch, and Song in PostgreSQL."""
    headers = _register_headers(client, "success")
    media_id = _upload_and_process_wav(client, headers, monkeypatch)

    match = NormalizedTrackMatch(
        title="Midnight City",
        artist="M83",
        album="Hurry Up, We're Dreaming",
        release_date="2011-08-16",
        label="Mute",
        isrc="FR9W11103736",
        timecode="00:42",
        start_time=42.0,
        confidence=None,
        provider="audd",
        provider_track_id="track-m83",
        spotify_url="https://open.spotify.com/track/1eyzqe2QqGZUmfcPZtrIyt",
        song_link="https://lis.tn/MidnightCity",
    )
    _override_engine(
        client,
        isolated_settings,
        audd=FakeProvider("audd", result=ProviderRecognitionResult("audd", True, [match])),
        acrcloud=FakeProvider("acrcloud", available=False),
    )

    resp = client.post(f"{REC_PREFIX}/{media_id}", headers=headers)
    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == "matched"
    assert body["provider"] == "audd"
    assert body["media_file_id"] == media_id
    assert len(body["matches"]) == 1
    assert body["matches"][0]["confidence"] is None
    assert body["matches"][0]["song"]["title"] == "Midnight City"
    assert body["matches"][0]["song"]["artist"] == "M83"
    assert body["matches"][0]["song"]["release_date"] == "2011-08-16"
    assert body["matches"][0]["song"]["isrc"] == "FR9W11103736"

    rec_id = body["id"]
    get_resp = client.get(f"{REC_PREFIX}/{rec_id}", headers=headers)
    assert get_resp.status_code == 200
    assert get_resp.json()["id"] == rec_id

    list_resp = client.get(REC_PREFIX, headers=headers)
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 1
    assert list_resp.json()["items"][0]["id"] == rec_id

    assert db_session.scalar(select(func.count(Recognition.id))) == 1
    assert db_session.scalar(select(func.count(RecognitionMatch.id))) == 1


def test_duplicate_song_prevention_reuses_existing_song(
    client: TestClient,
    db_session: Session,
    isolated_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Recognizing the same track twice reuses the Song record instead of duplicating it."""
    headers = _register_headers(client, "dedup")
    media_1 = _upload_and_process_wav(client, headers, monkeypatch, filename="clip1.wav")
    media_2 = _upload_and_process_wav(client, headers, monkeypatch, filename="clip2.wav")

    first_match = NormalizedTrackMatch(
        title="Starboy",
        artist="The Weeknd",
        isrc="USUG11600976",
        provider="audd",
    )
    second_match = NormalizedTrackMatch(
        title="Starboy",
        artist="The Weeknd",
        album="Starboy",
        release_date="2016-09-21",
        isrc="USUG11600976",
        confidence=94.0,
        provider="acrcloud",
    )

    _override_engine(
        client,
        isolated_settings,
        audd=FakeProvider("audd", result=ProviderRecognitionResult("audd", True, [first_match])),
        acrcloud=FakeProvider("acrcloud", available=False),
    )
    r1 = client.post(f"{REC_PREFIX}/{media_1}", headers=headers)
    assert r1.status_code == 201
    song_id_1 = r1.json()["matches"][0]["song"]["id"]

    _override_engine(
        client,
        isolated_settings,
        audd=FakeProvider("audd", result=ProviderRecognitionResult("audd", False, [])),
        acrcloud=FakeProvider("acrcloud", result=ProviderRecognitionResult("acrcloud", True, [second_match])),
    )
    r2 = client.post(f"{REC_PREFIX}/{media_2}", headers=headers)
    assert r2.status_code == 201
    assert r2.json()["provider"] == "acrcloud"
    song_id_2 = r2.json()["matches"][0]["song"]["id"]

    assert song_id_1 == song_id_2
    assert r2.json()["matches"][0]["song"]["album"] == "Starboy"
    assert db_session.scalar(select(func.count(Song.id)).where(Song.isrc == "USUG11600976")) == 1


def test_no_match_and_primary_fallback_on_outage(
    client: TestClient,
    isolated_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Distinguishes no_match from provider error and falls back to ACRCloud on AudD outage."""
    headers = _register_headers(client, "fallback")
    media_id = _upload_and_process_wav(client, headers, monkeypatch)

    # 1. Both return no match -> status == 'no_match'
    _override_engine(
        client,
        isolated_settings,
        audd=FakeProvider("audd", result=ProviderRecognitionResult("audd", False, [])),
        acrcloud=FakeProvider("acrcloud", result=ProviderRecognitionResult("acrcloud", False, [])),
    )
    no_match_resp = client.post(f"{REC_PREFIX}/{media_id}", headers=headers)
    assert no_match_resp.status_code == 201
    assert no_match_resp.json()["status"] == "no_match"
    assert no_match_resp.json()["matches"] == []

    # 2. Primary AudD outage -> falls back to ACRCloud match
    fb_match = NormalizedTrackMatch(
        title="Time",
        artist="Hans Zimmer",
        confidence=88.0,
        provider="acrcloud",
    )
    _override_engine(
        client,
        isolated_settings,
        audd=FakeProvider("audd", error=ProviderOutageError("audd", "503")),
        acrcloud=FakeProvider("acrcloud", result=ProviderRecognitionResult("acrcloud", True, [fb_match])),
    )
    fb_resp = client.post(f"{REC_PREFIX}/{media_id}", headers=headers)
    assert fb_resp.status_code == 201
    assert fb_resp.json()["status"] == "matched"
    assert fb_resp.json()["provider"] == "acrcloud"


def test_provider_failures_recorded_and_never_treated_as_no_match(
    client: TestClient,
    db_session: Session,
    isolated_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unavailable providers, bad credentials, rate limits, timeouts, and malformed payloads fail clearly."""
    headers = _register_headers(client, "failures")
    media_id = _upload_and_process_wav(client, headers, monkeypatch)

    cases = [
        (
            FakeProvider("audd", available=False),
            FakeProvider("acrcloud", available=False),
            503,
            "NO_RECOGNITION_PROVIDERS",
        ),
        (
            FakeProvider("audd", error=ProviderAuthError("audd", "invalid token")),
            FakeProvider("acrcloud", available=False),
            502,
            "PROVIDER_AUTH_ERROR",
        ),
        (
            FakeProvider("audd", error=ProviderRateLimitError("audd", "rate limited")),
            FakeProvider("acrcloud", available=False),
            503,
            "PROVIDER_RATE_LIMITED",
        ),
        (
            FakeProvider("audd", error=ProviderTimeoutError("audd", "timeout")),
            FakeProvider("acrcloud", available=False),
            504,
            "PROVIDER_TIMEOUT",
        ),
        (
            FakeProvider("audd", error=ProviderResponseError("audd", "bad json")),
            FakeProvider("acrcloud", available=False),
            502,
            "PROVIDER_INVALID_RESPONSE",
        ),
    ]

    for audd_p, acr_p, expected_status, expected_code in cases:
        _override_engine(client, isolated_settings, audd=audd_p, acrcloud=acr_p)
        resp = client.post(f"{REC_PREFIX}/{media_id}", headers=headers)
        assert resp.status_code == expected_status
        assert resp.json()["error"]["code"] == expected_code

    failed_rows = list(db_session.scalars(select(Recognition)).all())
    assert len(failed_rows) == len(cases)
    assert all(r.status == "failed" for r in failed_rows)


def test_unprocessed_media_auth_and_ownership_enforcement(
    client: TestClient,
    isolated_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Enforces authentication, processed-media check, media ownership, and history ownership."""
    owner_headers = _register_headers(client, "owner")
    other_headers = _register_headers(client, "other")

    # Unauthenticated rejections
    assert client.post(f"{REC_PREFIX}/{uuid.uuid4()}").status_code == 401
    assert client.get(f"{REC_PREFIX}/{uuid.uuid4()}").status_code == 401
    assert client.get(REC_PREFIX).status_code == 401

    # Unprocessed media cannot be recognized
    up_resp = client.post(
        f"{MEDIA_PREFIX}/upload",
        headers=owner_headers,
        files={"file": ("unprocessed.wav", _make_wav_bytes(), "audio/wav")},
    )
    assert up_resp.status_code == 201
    unprocessed_id = up_resp.json()["id"]
    unproc_rec = client.post(f"{REC_PREFIX}/{unprocessed_id}", headers=owner_headers)
    assert unproc_rec.status_code == 422
    assert unproc_rec.json()["error"]["code"] == "MEDIA_NOT_PROCESSED"

    # Process media and run recognition as owner
    processed_id = _upload_and_process_wav(client, owner_headers, monkeypatch)

    # Other user cannot trigger recognition on owner's media
    other_trigger = client.post(f"{REC_PREFIX}/{processed_id}", headers=other_headers)
    assert other_trigger.status_code == 403
    assert other_trigger.json()["error"]["code"] == "MEDIA_ACCESS_DENIED"

    _override_engine(
        client,
        isolated_settings,
        audd=FakeProvider(
            "audd",
            result=ProviderRecognitionResult(
                "audd",
                True,
                [NormalizedTrackMatch(title="Owned Song", artist="Artist", provider="audd")],
            ),
        ),
        acrcloud=FakeProvider("acrcloud", available=False),
    )
    owner_rec = client.post(f"{REC_PREFIX}/{processed_id}", headers=owner_headers)
    assert owner_rec.status_code == 201
    rec_id = owner_rec.json()["id"]

    # Other user cannot view owner's recognition or see it in history
    other_get = client.get(f"{REC_PREFIX}/{rec_id}", headers=other_headers)
    assert other_get.status_code == 403
    assert other_get.json()["error"]["code"] == "RECOGNITION_ACCESS_DENIED"

    other_list = client.get(REC_PREFIX, headers=other_headers)
    assert other_list.status_code == 200
    assert other_list.json()["total"] == 0
    assert other_list.json()["items"] == []
