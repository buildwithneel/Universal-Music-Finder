"""Unit tests for filename sanitization, media format validation, and local storage safety."""

from pathlib import Path
import uuid

import pytest

from app.audio.validator import (
    SUPPORTED_MEDIA_FORMATS,
    validate_file_signature,
    validate_upload_metadata,
)
from app.core.exceptions import BadRequestException, ValidationException
from app.services.storage_service import LocalStorageBackend
from app.utils.file_handler import (
    extract_file_extension,
    generate_storage_key,
    sanitize_filename,
)


def test_sanitize_filename_strips_traversal_and_unsafe_chars() -> None:
    """Path traversal sequences and control chars must be stripped from filenames."""
    assert sanitize_filename("../../etc/passwd.mp3") == "passwd.mp3"
    assert sanitize_filename(r"C:\Users\attacker\evil\song.wav") == "song.wav"
    assert sanitize_filename("track\x00name\n.mp4") == "trackname.mp4"
    assert sanitize_filename("...") == "upload"
    assert sanitize_filename(None) == "upload"


def test_generate_storage_key_uses_uuid_not_original_filename() -> None:
    """Storage keys must be UUID-based and never embed user-provided filenames."""
    user_id = uuid.uuid4()
    key = generate_storage_key(user_id=user_id, media_type="audio", extension=".mp3")
    assert key.startswith(f"audio/{user_id.hex}/")
    assert key.endswith(".mp3")
    assert extract_file_extension("../../Track.MP3") == ".mp3"


@pytest.mark.parametrize(
    ("filename", "mime_type", "header"),
    [
        ("song.mp3", "audio/mpeg", b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 16),
        ("raw.mp3", "audio/mp3", b"\xff\xfb\x90\x00" + b"\x00" * 16),
        ("clip.wav", "audio/wav", b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 8),
        ("track.m4a", "audio/mp4", b"\x00\x00\x00\x20ftypM4A \x00\x00\x00\x00"),
        ("adts.aac", "audio/aac", b"\xff\xf1\x50\x80\x02\x00\xfc" + b"\x00" * 8),
        ("lossless.flac", "audio/flac", b"fLaC\x00\x00\x00\x22" + b"\x00" * 8),
        ("stream.ogg", "audio/ogg", b"OggS\x00\x02" + b"\x00" * 10),
        ("video.mp4", "video/mp4", b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00"),
        ("movie.mov", "video/quicktime", b"\x00\x00\x00\x14ftypqt  \x00\x00\x02\x00"),
        ("clip.mkv", "video/x-matroska", b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01matroska"),
        ("clip.webm", "video/webm", b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01webm"),
    ],
)
def test_supported_audio_and_video_signatures(
    filename: str,
    mime_type: str,
    header: bytes,
) -> None:
    """All 10 supported audio/video formats pass extension, MIME, and signature checks."""
    validated = validate_upload_metadata(filename=filename, content_type=mime_type)
    validate_file_signature(header, validated.spec)
    assert validated.spec.extension in SUPPORTED_MEDIA_FORMATS


def test_local_storage_blocks_path_traversal(tmp_path: Path) -> None:
    """LocalStorageBackend must reject any storage key attempting directory traversal."""
    storage = LocalStorageBackend(tmp_path / "uploads")
    with pytest.raises(BadRequestException):
        storage.exists("../outside.mp3")
    with pytest.raises(BadRequestException):
        storage.delete("/abs/path.mp3")


def test_signature_rejects_mismatched_content() -> None:
    """Fake file content masquerading as MP3 or MP4 must be rejected."""
    mp3_meta = validate_upload_metadata(filename="fake.mp3", content_type="audio/mpeg")
    with pytest.raises(ValidationException) as exc_info:
        validate_file_signature(b"<html>not audio</html>", mp3_meta.spec)
    assert exc_info.value.error_code == "INVALID_FILE_SIGNATURE"
