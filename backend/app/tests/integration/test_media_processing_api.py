"""Integration tests for POST /api/v1/media/{media_id}/process and FFmpeg pipeline."""

import io
import json
from pathlib import Path
import shutil
import subprocess
import uuid
import wave

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audio.extractor import MediaTools
from app.config import Settings
from app.dependencies import get_app_settings
from app.models.media import MediaFile

AUTH_PREFIX = "/api/v1/auth"
MEDIA_PREFIX = "/api/v1/media"


def _make_wav_bytes(*, sample_rate: int = 44100, channels: int = 2, frames: int = 4410) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x01\x02" * frames * channels)
    return buf.getvalue()


VALID_MP4_HEADER = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2" + b"\x00" * 64


def _register_headers(client: TestClient, label: str = "proc") -> dict[str, str]:
    email = f"{label}.{uuid.uuid4().hex[:8]}@example.com"
    resp = client.post(
        f"{AUTH_PREFIX}/register",
        json={
            "full_name": f"Processor {label}",
            "email": email,
            "password": "ProcessPass123",
        },
    )
    assert resp.status_code == 201
    return {"Authorization": f"Bearer {resp.json()['tokens']['access_token']}"}


def _upload_sample(
    client: TestClient,
    headers: dict[str, str],
    *,
    filename: str,
    content: bytes,
    mime_type: str,
) -> dict:
    resp = client.post(
        f"{MEDIA_PREFIX}/upload",
        headers=headers,
        files={"file": (filename, content, mime_type)},
    )
    assert resp.status_code == 201
    return resp.json()


def _install_mock_ffmpeg(
    monkeypatch: pytest.MonkeyPatch,
    *,
    input_probe: dict,
    output_wav_bytes: bytes | None = None,
    output_probe: dict | None = None,
    ffmpeg_returncode: int = 0,
    timeout_on_ffmpeg: bool = False,
) -> list[list[str]]:
    """Patch tool discovery and subprocess.run for deterministic end-to-end tests."""
    invoked_cmds: list[list[str]] = []
    target_wav = output_wav_bytes or _make_wav_bytes(sample_rate=16000, channels=1, frames=1600)
    default_out_probe = output_probe or {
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
        "app.services.audio_service.check_ffmpeg_tools",
        lambda _settings: MediaTools(ffmpeg_path="ffmpeg", ffprobe_path="ffprobe"),
    )

    def _fake_run(args: list[str], **kwargs):
        assert kwargs.get("shell") is False
        invoked_cmds.append(list(args))
        exe = args[0]
        if exe == "ffprobe":
            target = Path(args[-1])
            payload = default_out_probe if target.name == "normalized.wav" else input_probe
            return subprocess.CompletedProcess(
                args=args,
                returncode=0,
                stdout=json.dumps(payload),
                stderr="",
            )
        if timeout_on_ffmpeg:
            raise subprocess.TimeoutExpired(cmd=args, timeout=kwargs["timeout"])
        if ffmpeg_returncode != 0:
            return subprocess.CompletedProcess(
                args=args,
                returncode=ffmpeg_returncode,
                stdout="",
                stderr="Invalid data found when processing input",
            )
        Path(args[-1]).write_bytes(target_wav)
        return subprocess.CompletedProcess(args=args, returncode=0, stdout="", stderr="")

    monkeypatch.setattr("app.audio.extractor.subprocess.run", _fake_run)
    return invoked_cmds


def test_audio_only_processing_normalizes_and_preserves_original(
    client: TestClient,
    db_session: Session,
    media_tmp_dir: Path,
    processing_tmp_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stereo 44.1 kHz WAV is normalized to 16 kHz mono pcm_s16le while keeping original intact."""
    headers = _register_headers(client, "audionorm")
    stereo_wav = _make_wav_bytes(sample_rate=44100, channels=2, frames=4410)
    uploaded = _upload_sample(
        client,
        headers,
        filename="stereo.wav",
        content=stereo_wav,
        mime_type="audio/wav",
    )
    media_id = uuid.UUID(uploaded["id"])

    _install_mock_ffmpeg(
        monkeypatch,
        input_probe={
            "format": {"format_name": "wav", "duration": "0.1"},
            "streams": [
                {
                    "codec_type": "audio",
                    "codec_name": "pcm_s16le",
                    "sample_rate": "44100",
                    "channels": 2,
                    "duration": "0.1",
                }
            ],
        },
    )

    proc_resp = client.post(f"{MEDIA_PREFIX}/{media_id}/process", headers=headers)
    assert proc_resp.status_code == 200
    body = proc_resp.json()
    assert body["upload_status"] == "processed"
    assert body["sample_rate"] == 16000
    assert body["channels"] == 1
    assert body["audio_codec"] == "pcm_s16le"
    assert body["duration_seconds"] == 0.1
    assert body["reencoded"] is True
    assert str(media_tmp_dir) not in proc_resp.text
    assert str(processing_tmp_dir) not in proc_resp.text

    db_row = db_session.scalar(select(MediaFile).where(MediaFile.id == media_id))
    assert db_row is not None
    assert db_row.processed_storage_key is not None
    assert (media_tmp_dir / db_row.storage_key).read_bytes() == stereo_wav
    assert (media_tmp_dir / db_row.processed_storage_key).is_file()
    assert list(processing_tmp_dir.iterdir()) == []


def test_video_audio_extraction_and_repeated_processing_idempotency(
    client: TestClient,
    db_session: Session,
    media_tmp_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Video audio stream extracts cleanly; repeating /process returns cached result without re-running."""
    headers = _register_headers(client, "videoproc")
    uploaded = _upload_sample(
        client,
        headers,
        filename="clip.mp4",
        content=VALID_MP4_HEADER,
        mime_type="video/mp4",
    )
    media_id = uploaded["id"]

    cmds = _install_mock_ffmpeg(
        monkeypatch,
        input_probe={
            "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "3.5"},
            "streams": [
                {"codec_type": "video", "codec_name": "h264"},
                {
                    "codec_type": "audio",
                    "codec_name": "aac",
                    "sample_rate": "48000",
                    "channels": 2,
                    "duration": "3.5",
                },
            ],
        },
        output_probe={
            "format": {"format_name": "wav", "duration": "3.5"},
            "streams": [
                {
                    "codec_type": "audio",
                    "codec_name": "pcm_s16le",
                    "sample_rate": "16000",
                    "channels": 1,
                    "duration": "3.5",
                }
            ],
        },
    )

    first_resp = client.post(f"{MEDIA_PREFIX}/{media_id}/process", headers=headers)
    assert first_resp.status_code == 200
    assert first_resp.json()["duration_seconds"] == 3.5
    assert first_resp.json()["reencoded"] is True
    assert len(cmds) == 3  # ffprobe input, ffmpeg extract, ffprobe output

    # Repeated processing skips FFmpeg and keeps original/processed files intact
    second_resp = client.post(f"{MEDIA_PREFIX}/{media_id}/process", headers=headers)
    assert second_resp.status_code == 200
    assert second_resp.json()["upload_status"] == "processed"
    assert second_resp.json()["reencoded"] is False
    assert len(cmds) == 3


def test_video_without_audio_sets_failed_status_and_cleans_temp(
    client: TestClient,
    db_session: Session,
    processing_tmp_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Video without an audio stream fails cleanly with NO_AUDIO_STREAM and removes temp files."""
    headers = _register_headers(client, "silentvid")
    uploaded = _upload_sample(
        client,
        headers,
        filename="silent.mp4",
        content=VALID_MP4_HEADER,
        mime_type="video/mp4",
    )
    media_id = uuid.UUID(uploaded["id"])

    _install_mock_ffmpeg(
        monkeypatch,
        input_probe={
            "format": {"format_name": "mp4", "duration": "4.0"},
            "streams": [{"codec_type": "video", "codec_name": "h264"}],
        },
    )

    resp = client.post(f"{MEDIA_PREFIX}/{media_id}/process", headers=headers)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "NO_AUDIO_STREAM"
    assert list(processing_tmp_dir.iterdir()) == []

    db_row = db_session.scalar(select(MediaFile).where(MediaFile.id == media_id))
    assert db_row is not None
    assert db_row.upload_status == "failed"
    assert db_row.processing_error_code == "NO_AUDIO_STREAM"


def test_corrupted_media_duration_limit_and_timeout_handling(
    client: TestClient,
    db_session: Session,
    isolated_settings: Settings,
    processing_tmp_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Corrupted media, duration-exceeded media, and FFmpeg timeouts fail cleanly."""
    headers = _register_headers(client, "errors")
    uploaded = _upload_sample(
        client,
        headers,
        filename="broken.mp4",
        content=VALID_MP4_HEADER,
        mime_type="video/mp4",
    )
    media_id = uuid.UUID(uploaded["id"])

    # 1. FFmpeg decode failure (corrupted stream)
    _install_mock_ffmpeg(
        monkeypatch,
        input_probe={
            "format": {"format_name": "mp4", "duration": "2.0"},
            "streams": [
                {
                    "codec_type": "audio",
                    "codec_name": "aac",
                    "sample_rate": "44100",
                    "channels": 2,
                    "duration": "2.0",
                }
            ],
        },
        ffmpeg_returncode=1,
    )
    corrupt_resp = client.post(f"{MEDIA_PREFIX}/{media_id}/process", headers=headers)
    assert corrupt_resp.status_code == 422
    assert corrupt_resp.json()["error"]["code"] == "FFMPEG_PROCESSING_FAILED"
    assert list(processing_tmp_dir.iterdir()) == []

    # 2. Duration exceeds configured limit (retry on previously failed record is allowed)
    short_settings = isolated_settings.model_copy(update={"max_media_duration_seconds": 5})
    client.app.dependency_overrides[get_app_settings] = lambda: short_settings
    _install_mock_ffmpeg(
        monkeypatch,
        input_probe={
            "format": {"format_name": "mp4", "duration": "25.0"},
            "streams": [
                {
                    "codec_type": "audio",
                    "codec_name": "aac",
                    "sample_rate": "44100",
                    "channels": 2,
                    "duration": "25.0",
                }
            ],
        },
    )
    dur_resp = client.post(f"{MEDIA_PREFIX}/{media_id}/process", headers=headers)
    assert dur_resp.status_code == 422
    assert dur_resp.json()["error"]["code"] == "MEDIA_DURATION_EXCEEDED"

    # 3. Processing timeout
    client.app.dependency_overrides[get_app_settings] = lambda: isolated_settings
    _install_mock_ffmpeg(
        monkeypatch,
        input_probe={
            "format": {"format_name": "mp4", "duration": "2.0"},
            "streams": [
                {
                    "codec_type": "audio",
                    "codec_name": "aac",
                    "sample_rate": "44100",
                    "channels": 2,
                    "duration": "2.0",
                }
            ],
        },
        timeout_on_ffmpeg=True,
    )
    timeout_resp = client.post(f"{MEDIA_PREFIX}/{media_id}/process", headers=headers)
    assert timeout_resp.status_code == 504
    assert timeout_resp.json()["error"]["code"] == "FFMPEG_TIMEOUT"
    assert list(processing_tmp_dir.iterdir()) == []


def test_ownership_and_concurrent_processing_protection(
    client: TestClient,
    db_session: Session,
    isolated_settings: Settings,
) -> None:
    """Process endpoint enforces ownership and rejects concurrent processing of the same media."""
    owner_headers = _register_headers(client, "procowner")
    other_headers = _register_headers(client, "procother")

    uploaded = _upload_sample(
        client,
        owner_headers,
        filename="track.wav",
        content=_make_wav_bytes(sample_rate=16000, channels=1, frames=800),
        mime_type="audio/wav",
    )
    media_id = uuid.UUID(uploaded["id"])

    # Unauthenticated -> 401
    unauth = client.post(f"{MEDIA_PREFIX}/{media_id}/process")
    assert unauth.status_code == 401

    # Different user -> 403
    other_resp = client.post(f"{MEDIA_PREFIX}/{media_id}/process", headers=other_headers)
    assert other_resp.status_code == 403
    assert other_resp.json()["error"]["code"] == "MEDIA_ACCESS_DENIED"

    # Simulate in-flight processing lock -> 409 Conflict
    db_row = db_session.scalar(select(MediaFile).where(MediaFile.id == media_id))
    assert db_row is not None
    db_row.upload_status = "processing"
    db_session.commit()

    conflict_resp = client.post(f"{MEDIA_PREFIX}/{media_id}/process", headers=owner_headers)
    assert conflict_resp.status_code == 409
    assert conflict_resp.json()["error"]["code"] == "MEDIA_ALREADY_PROCESSING"

    # Simulate global concurrency semaphore saturation -> 503 and status restored
    db_row.upload_status = "uploaded"
    db_session.commit()

    from app.services.audio_service import _get_processing_semaphore

    cap_settings = isolated_settings.model_copy(update={"max_concurrent_processing_tasks": 1})
    client.app.dependency_overrides[get_app_settings] = lambda: cap_settings
    sem = _get_processing_semaphore(1)
    assert sem.acquire(blocking=False) is True
    try:
        busy_resp = client.post(f"{MEDIA_PREFIX}/{media_id}/process", headers=owner_headers)
        assert busy_resp.status_code == 503
        assert busy_resp.json()["error"]["code"] == "PROCESSING_CAPACITY_EXCEEDED"
        db_session.refresh(db_row)
        assert db_row.upload_status == "uploaded"
    finally:
        sem.release()


def _ffmpeg_available() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


@pytest.mark.skipif(
    not _ffmpeg_available(),
    reason="FFmpeg and FFprobe executables are not installed on PATH",
)
def test_real_ffmpeg_audio_and_video_processing(
    client: TestClient,
    db_session: Session,
    media_tmp_dir: Path,
    tmp_path: Path,
) -> None:
    """End-to-end processing with real FFmpeg/FFprobe binaries when available."""
    headers = _register_headers(client, "realffmpeg")

    # Generate a real 1-second stereo 44.1 kHz WAV and extract/normalize it with real FFmpeg
    stereo_wav = _make_wav_bytes(sample_rate=44100, channels=2, frames=44100)
    uploaded_wav = _upload_sample(
        client,
        headers,
        filename="real_stereo.wav",
        content=stereo_wav,
        mime_type="audio/wav",
    )
    resp = client.post(f"{MEDIA_PREFIX}/{uploaded_wav['id']}/process", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["sample_rate"] == 16000
    assert body["channels"] == 1
    assert body["audio_codec"] == "pcm_s16le"
    assert abs(body["duration_seconds"] - 1.0) < 0.1

    # Generate a real 1-second MP4 with AAC audio via FFmpeg and test video extraction
    mp4_path = tmp_path / "generated.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=160x120:d=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            str(mp4_path),
        ],
        check=True,
        capture_output=True,
    )
    uploaded_mp4 = _upload_sample(
        client,
        headers,
        filename="real_video.mp4",
        content=mp4_path.read_bytes(),
        mime_type="video/mp4",
    )
    vid_resp = client.post(f"{MEDIA_PREFIX}/{uploaded_mp4['id']}/process", headers=headers)
    assert vid_resp.status_code == 200
    assert vid_resp.json()["sample_rate"] == 16000
    assert vid_resp.json()["channels"] == 1
    assert vid_resp.json()["audio_codec"] == "pcm_s16le"
