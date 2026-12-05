"""Integration tests for /api/v1/media endpoints against PostgreSQL and local storage."""

import hashlib
from pathlib import Path
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.dependencies import get_app_settings
from app.main import create_application
from app.models.media import MediaFile

AUTH_PREFIX = "/api/v1/auth"
MEDIA_PREFIX = "/api/v1/media"

VALID_MP3_BYTES = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" + b"\x00" * 64
VALID_MP4_BYTES = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2" + b"\x00" * 64


def _register_and_get_headers(client: TestClient, label: str = "uploader") -> dict[str, str]:
    email = f"{label}.{uuid.uuid4().hex[:8]}@example.com"
    resp = client.post(
        f"{AUTH_PREFIX}/register",
        json={
            "full_name": f"User {label}",
            "email": email,
            "password": "UploadPass123",
        },
    )
    assert resp.status_code == 201
    token = resp.json()["tokens"]["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_successful_audio_upload_and_metadata_retrieval(
    client: TestClient,
    db_session: Session,
    media_tmp_dir: Path,
) -> None:
    """Authenticated user can upload a valid audio file and retrieve its metadata."""
    headers = _register_and_get_headers(client, "audio")
    expected_sha256 = hashlib.sha256(VALID_MP3_BYTES).hexdigest()

    upload_resp = client.post(
        f"{MEDIA_PREFIX}/upload",
        headers=headers,
        files={"file": ("../../evil/My Track.mp3", VALID_MP3_BYTES, "audio/mpeg")},
    )
    assert upload_resp.status_code == 201

    body = upload_resp.json()
    assert body["original_filename"] == "My Track.mp3"
    assert body["media_type"] == "audio"
    assert body["mime_type"] == "audio/mpeg"
    assert body["file_size"] == len(VALID_MP3_BYTES)
    assert body["file_extension"] == ".mp3"
    assert body["sha256_checksum"] == expected_sha256
    assert body["upload_status"] == "uploaded"
    assert "storage_key" not in body
    assert str(media_tmp_dir) not in upload_resp.text

    media_id = uuid.UUID(body["id"])
    db_row = db_session.scalar(select(MediaFile).where(MediaFile.id == media_id))
    assert db_row is not None
    stored_path = media_tmp_dir / db_row.storage_key
    assert stored_path.is_file()
    assert stored_path.read_bytes() == VALID_MP3_BYTES

    get_resp = client.get(f"{MEDIA_PREFIX}/{media_id}", headers=headers)
    assert get_resp.status_code == 200
    assert get_resp.json()["id"] == str(media_id)
    assert "storage_key" not in get_resp.json()


def test_successful_video_upload(
    client: TestClient,
    db_session: Session,
    media_tmp_dir: Path,
) -> None:
    """Authenticated user can upload a valid video file."""
    headers = _register_and_get_headers(client, "video")

    upload_resp = client.post(
        f"{MEDIA_PREFIX}/upload",
        headers=headers,
        files={"file": ("concert_clip.mp4", VALID_MP4_BYTES, "video/mp4")},
    )
    assert upload_resp.status_code == 201
    body = upload_resp.json()
    assert body["media_type"] == "video"
    assert body["file_extension"] == ".mp4"
    assert body["mime_type"] == "video/mp4"

    db_row = db_session.scalar(
        select(MediaFile).where(MediaFile.id == uuid.UUID(body["id"]))
    )
    assert db_row is not None
    assert (media_tmp_dir / db_row.storage_key).is_file()


def test_reject_unsupported_extension_and_invalid_content_with_cleanup(
    client: TestClient,
    media_tmp_dir: Path,
) -> None:
    """Unsupported extensions, wrong MIME types, and invalid signatures are rejected cleanly."""
    headers = _register_and_get_headers(client, "invalid")

    bad_ext = client.post(
        f"{MEDIA_PREFIX}/upload",
        headers=headers,
        files={"file": ("notes.txt", b"hello world", "text/plain")},
    )
    assert bad_ext.status_code == 422
    assert bad_ext.json()["error"]["code"] == "UNSUPPORTED_MEDIA_FORMAT"

    bad_mime = client.post(
        f"{MEDIA_PREFIX}/upload",
        headers=headers,
        files={"file": ("song.mp3", VALID_MP3_BYTES, "text/plain")},
    )
    assert bad_mime.status_code == 422
    assert bad_mime.json()["error"]["code"] == "INVALID_MIME_TYPE"

    bad_sig = client.post(
        f"{MEDIA_PREFIX}/upload",
        headers=headers,
        files={"file": ("spoofed.mp4", b"MZ\x90\x00fake-executable-bytes" * 10, "video/mp4")},
    )
    assert bad_sig.status_code == 422
    assert bad_sig.json()["error"]["code"] == "INVALID_FILE_SIGNATURE"

    # Confirm zero leftover files or .part files in storage
    assert [p for p in media_tmp_dir.rglob("*") if p.is_file()] == []


def test_reject_empty_file_and_cleanup(
    client: TestClient,
    media_tmp_dir: Path,
) -> None:
    """Zero-byte uploads are rejected and leave no files in storage."""
    headers = _register_and_get_headers(client, "empty")

    resp = client.post(
        f"{MEDIA_PREFIX}/upload",
        headers=headers,
        files={"file": ("empty.mp3", b"", "audio/mpeg")},
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "EMPTY_FILE"
    assert [p for p in media_tmp_dir.rglob("*") if p.is_file()] == []


def test_reject_oversized_file_and_cleanup(
    client: TestClient,
    isolated_settings: Settings,
    media_tmp_dir: Path,
) -> None:
    """Uploads exceeding MAX_UPLOAD_SIZE_MB return 413 and clean up partial files."""
    small_limit_settings = isolated_settings.model_copy(
        update={"max_upload_size_mb": 1, "upload_chunk_size_bytes": 65536}
    )
    app = client.app
    app.dependency_overrides[get_app_settings] = lambda: small_limit_settings

    headers = _register_and_get_headers(client, "oversize")
    oversized_payload = b"ID3\x04\x00\x00\x00\x00\x00\x00" + (b"\x00" * (1024 * 1024 + 128))

    resp = client.post(
        f"{MEDIA_PREFIX}/upload",
        headers=headers,
        files={"file": ("too_big.mp3", oversized_payload, "audio/mpeg")},
    )
    assert resp.status_code == 413
    assert resp.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert [p for p in media_tmp_dir.rglob("*") if p.is_file()] == []


def test_unauthenticated_upload_rejected(client: TestClient) -> None:
    """Uploading without authentication fails with 401."""
    resp = client.post(
        f"{MEDIA_PREFIX}/upload",
        files={"file": ("track.mp3", VALID_MP3_BYTES, "audio/mpeg")},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"


def test_user_cannot_access_or_delete_another_users_media(
    client: TestClient,
    db_session: Session,
    media_tmp_dir: Path,
) -> None:
    """A different authenticated user cannot view or delete another user's media."""
    owner_headers = _register_and_get_headers(client, "owner")
    other_headers = _register_and_get_headers(client, "other")

    upload_resp = client.post(
        f"{MEDIA_PREFIX}/upload",
        headers=owner_headers,
        files={"file": ("private.mp3", VALID_MP3_BYTES, "audio/mpeg")},
    )
    assert upload_resp.status_code == 201
    media_id = upload_resp.json()["id"]

    other_get = client.get(f"{MEDIA_PREFIX}/{media_id}", headers=other_headers)
    assert other_get.status_code == 403
    assert other_get.json()["error"]["code"] == "MEDIA_ACCESS_DENIED"

    other_delete = client.delete(f"{MEDIA_PREFIX}/{media_id}", headers=other_headers)
    assert other_delete.status_code == 403
    assert other_delete.json()["error"]["code"] == "MEDIA_ACCESS_DENIED"

    db_row = db_session.scalar(
        select(MediaFile).where(MediaFile.id == uuid.UUID(media_id))
    )
    assert db_row is not None
    assert (media_tmp_dir / db_row.storage_key).is_file()


def test_successful_deletion_and_missing_media_handling(
    client: TestClient,
    db_session: Session,
    media_tmp_dir: Path,
) -> None:
    """Owner can delete media + disk file; missing media returns 404."""
    headers = _register_and_get_headers(client, "deleter")

    upload_resp = client.post(
        f"{MEDIA_PREFIX}/upload",
        headers=headers,
        files={"file": ("to_delete.mp3", VALID_MP3_BYTES, "audio/mpeg")},
    )
    assert upload_resp.status_code == 201
    media_id = upload_resp.json()["id"]

    db_row = db_session.scalar(
        select(MediaFile).where(MediaFile.id == uuid.UUID(media_id))
    )
    assert db_row is not None
    stored_path = media_tmp_dir / db_row.storage_key
    assert stored_path.is_file()

    del_resp = client.delete(f"{MEDIA_PREFIX}/{media_id}", headers=headers)
    assert del_resp.status_code == 200
    assert del_resp.json()["id"] == media_id
    assert not stored_path.exists()

    get_after_del = client.get(f"{MEDIA_PREFIX}/{media_id}", headers=headers)
    assert get_after_del.status_code == 404
    assert get_after_del.json()["error"]["code"] == "MEDIA_NOT_FOUND"

    missing_del = client.delete(f"{MEDIA_PREFIX}/{uuid.uuid4()}", headers=headers)
    assert missing_del.status_code == 404
    assert missing_del.json()["error"]["code"] == "MEDIA_NOT_FOUND"


def test_delete_succeeds_even_if_stored_file_already_missing(
    client: TestClient,
    db_session: Session,
    media_tmp_dir: Path,
) -> None:
    """Deleting a media record whose underlying disk file is missing cleans up DB safely."""
    headers = _register_and_get_headers(client, "orphan")
    upload_resp = client.post(
        f"{MEDIA_PREFIX}/upload",
        headers=headers,
        files={"file": ("orphan.mp3", VALID_MP3_BYTES, "audio/mpeg")},
    )
    media_id = upload_resp.json()["id"]
    db_row = db_session.scalar(
        select(MediaFile).where(MediaFile.id == uuid.UUID(media_id))
    )
    assert db_row is not None
    (media_tmp_dir / db_row.storage_key).unlink()

    del_resp = client.delete(f"{MEDIA_PREFIX}/{media_id}", headers=headers)
    assert del_resp.status_code == 200


def test_storage_cleanup_when_database_commit_fails(
    client: TestClient,
    db_session: Session,
    media_tmp_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If DB commit fails after streaming, stored file must be deleted from disk."""
    headers = _register_and_get_headers(client, "dbfail")

    def failing_commit() -> None:
        raise RuntimeError("Simulated DB commit failure")

    monkeypatch.setattr(db_session, "commit", failing_commit)

    with pytest.raises(RuntimeError, match="Simulated DB commit failure"):
        client.post(
            f"{MEDIA_PREFIX}/upload",
            headers=headers,
            files={"file": ("fail_db.mp3", VALID_MP3_BYTES, "audio/mpeg")},
        )

    assert [p for p in media_tmp_dir.rglob("*") if p.is_file()] == []
