"""Integration tests for multi-segment music detection endpoints and PostgreSQL persistence."""

import io
import json
import subprocess
import uuid
import wave

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.audio.extractor import MediaTools
from app.dependencies import get_app_settings, get_recognition_engine
from app.models.recognition import RecognitionMatch
from app.models.song import Song
from app.recognition.base import (
    MusicRecognitionProvider,
    ProviderOutageError,
    ProviderRateLimitError,
    ProviderTimeoutError,
)
from app.recognition.registry import ProviderRegistry
from app.recognition.schemas import NormalizedTrackMatch, ProviderRecognitionResult
from app.recognition.service import RecognitionEngine

AUTH_PREFIX = "/api/v1/auth"
MEDIA_PREFIX = "/api/v1/media"
REC_PREFIX = "/api/v1/recognitions"


def _make_wav_bytes(*, duration_seconds: float, sample_rate: int = 16000) -> bytes:
    frames = int(round(duration_seconds * sample_rate))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x01\x02" * frames)
    return buf.getvalue()


class SegmentDispatchProvider(MusicRecognitionProvider):
    """Mocked provider dispatching per-segment results by segment filename index."""

    def __init__(self, name: str, handlers: dict[int, ProviderRecognitionResult | Exception]) -> None:
        self._name = name
        self._handlers = handlers

    @property
    def name(self) -> str:
        return self._name

    def is_available(self) -> bool:
        return True

    def recognize(
        self,
        audio_bytes: bytes,
        *,
        filename: str = "sample.wav",
        mime_type: str = "audio/wav",
    ) -> ProviderRecognitionResult:
        # filename is formatted as "segment_{index}.wav"
        idx = int(filename.split("_", 1)[1].split(".", 1)[0])
        action = self._handlers.get(idx, ProviderRecognitionResult(self._name, False, []))
        if isinstance(action, Exception):
            raise action
        return action


def _register_and_upload_processed(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    *,
    duration_seconds: float,
    label: str = "multiseg",
) -> tuple[dict[str, str], str]:
    email = f"{label}.{uuid.uuid4().hex[:8]}@example.com"
    reg = client.post(
        f"{AUTH_PREFIX}/register",
        json={"full_name": "Multi Seg", "email": email, "password": "MultiPass123"},
    )
    assert reg.status_code == 201
    headers = {"Authorization": f"Bearer {reg.json()['tokens']['access_token']}"}

    wav_bytes = _make_wav_bytes(duration_seconds=duration_seconds)
    up = client.post(
        f"{MEDIA_PREFIX}/upload",
        headers=headers,
        files={"file": ("mix.wav", wav_bytes, "audio/wav")},
    )
    assert up.status_code == 201
    media_id = up.json()["id"]

    monkeypatch.setattr(
        "app.services.audio_service.check_ffmpeg_tools",
        lambda _s: MediaTools(ffmpeg_path="ffmpeg", ffprobe_path="ffprobe"),
    )
    probe_payload = {
        "format": {"format_name": "wav", "duration": str(duration_seconds)},
        "streams": [
            {
                "codec_type": "audio",
                "codec_name": "pcm_s16le",
                "sample_rate": "16000",
                "channels": 1,
                "duration": str(duration_seconds),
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


def test_long_multi_song_mix_with_overlap_partial_tail_and_repeated_song(
    client: TestClient,
    db_session: Session,
    isolated_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Detects multiple songs, deduplicates overlapping segments, and keeps genuine repeats."""
    # 52s audio with 15s window, 3s overlap (step 12s):
    # seg 0: [0..15], seg 1: [12..27], seg 2: [24..39], seg 3: [36..51], seg 4: [48..52] (partial)
    headers, media_id = _register_and_upload_processed(
        client,
        monkeypatch,
        duration_seconds=52.0,
        label="mix",
    )
    seg_settings = isolated_settings.model_copy(
        update={
            "segment_window_seconds": 15.0,
            "segment_overlap_seconds": 3.0,
            "recognition_dedup_gap_seconds": 5.0,
            "max_concurrent_recognition_requests": 2,
        }
    )

    song_a = NormalizedTrackMatch(
        title="Opening Anthem",
        artist="Artist Alpha",
        album="First LP",
        isrc="ISRC-ALPHA-1",
        provider="audd",
    )
    song_b = NormalizedTrackMatch(
        title="Middle Groove",
        artist="Artist Beta",
        isrc="ISRC-BETA-2",
        confidence=91.0,
        provider="acrcloud",
    )

    audd_provider = SegmentDispatchProvider(
        "audd",
        {
            0: ProviderRecognitionResult("audd", True, [song_a]),  # [0..15]
            1: ProviderRecognitionResult("audd", True, [song_a]),  # [12..27] overlaps -> merge!
            2: ProviderRecognitionResult("audd", False, []),       # no_match -> falls back to acrcloud
            3: ProviderRecognitionResult("audd", False, []),       # genuine no_match gap
            4: ProviderRecognitionResult("audd", True, [song_a]),  # [48..52] repeated Song A!
        },
    )
    acr_provider = SegmentDispatchProvider(
        "acrcloud",
        {
            2: ProviderRecognitionResult("acrcloud", True, [song_b]),  # [24..39] fallback match
            3: ProviderRecognitionResult("acrcloud", False, []),
        },
    )

    engine = RecognitionEngine(
        registry=ProviderRegistry({"audd": audd_provider, "acrcloud": acr_provider}),
        settings=seg_settings,
    )
    client.app.dependency_overrides[get_app_settings] = lambda: seg_settings
    client.app.dependency_overrides[get_recognition_engine] = lambda: engine

    resp = client.post(f"{REC_PREFIX}/{media_id}", headers=headers)
    assert resp.status_code == 201
    body = resp.json()

    assert body["status"] == "matched"
    assert body["total_segments"] == 5
    assert body["processed_segments"] == 5
    assert body["failed_segments"] == 0
    assert body["provider"] == "audd,acrcloud"

    matches = body["matches"]
    assert len(matches) == 3
    assert [(m["song"]["title"], m["start_time"], m["end_time"], m["provider"]) for m in matches] == [
        ("Opening Anthem", 0.0, 27.0, "audd"),
        ("Middle Groove", 24.0, 39.0, "acrcloud"),
        ("Opening Anthem", 48.0, 52.0, "audd"),
    ]
    assert matches[0]["confidence"] is None
    assert matches[1]["confidence"] == 91.0
    assert matches[2]["segment_start_time"] == 48.0
    assert matches[2]["segment_end_time"] == 52.0

    # Verify GET /{recognition_id} returns chronologically ordered matches and only 2 Song rows
    get_resp = client.get(f"{REC_PREFIX}/{body['id']}", headers=headers)
    assert get_resp.status_code == 200
    assert [m["start_time"] for m in get_resp.json()["matches"]] == [0.0, 24.0, 48.0]
    assert db_session.scalar(select(func.count(Song.id))) == 2
    assert db_session.scalar(select(func.count(RecognitionMatch.id))) == 3


def test_partial_segment_failures_do_not_block_valid_segments(
    client: TestClient,
    isolated_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Timeout or rate limit on one segment does not prevent other valid segments from succeeding."""
    # 38s audio -> 3 segments: [0..15], [12..27], [24..38]
    headers, media_id = _register_and_upload_processed(
        client,
        monkeypatch,
        duration_seconds=38.0,
        label="partialfail",
    )
    seg_settings = isolated_settings.model_copy(
        update={
            "segment_window_seconds": 15.0,
            "segment_overlap_seconds": 3.0,
            "recognition_fallback_enabled": False,
        }
    )

    song_c = NormalizedTrackMatch(title="Survivor Track", artist="Artist C", provider="audd")
    audd_provider = SegmentDispatchProvider(
        "audd",
        {
            0: ProviderTimeoutError("audd", "timeout on seg 0"),
            1: ProviderRateLimitError("audd", "rate limited on seg 1"),
            2: ProviderRecognitionResult("audd", True, [song_c]),
        },
    )
    engine = RecognitionEngine(
        registry=ProviderRegistry({"audd": audd_provider, "acrcloud": SegmentDispatchProvider("acrcloud", {})}),
        settings=seg_settings,
    )
    client.app.dependency_overrides[get_app_settings] = lambda: seg_settings
    client.app.dependency_overrides[get_recognition_engine] = lambda: engine

    resp = client.post(f"{REC_PREFIX}/{media_id}", headers=headers)
    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == "matched"
    assert body["total_segments"] == 3
    assert body["processed_segments"] == 1
    assert body["failed_segments"] == 2
    assert len(body["matches"]) == 1
    assert body["matches"][0]["song"]["title"] == "Survivor Track"
    assert body["matches"][0]["start_time"] == 24.0
    assert body["matches"][0]["end_time"] == 38.0
