"""Unit tests for production deployment config, S3StorageBackend, and TLS Celery setup."""

import asyncio
from io import BytesIO
from pathlib import Path
import ssl

from fastapi import UploadFile
import pytest
from starlette.datastructures import Headers

from app.config import Settings, validate_production_configuration
from app.core.exceptions import BadRequestException, PayloadTooLargeException, ValidationException
from app.services.storage_service import S3StorageBackend, get_storage_backend
from app.workers.celery_app import create_celery_app


class _MockClientError(Exception):
    def __init__(self, code: str = "NoSuchKey", status_code: int = 404) -> None:
        super().__init__(code)
        self.response = {
            "Error": {"Code": code},
            "ResponseMetadata": {"HTTPStatusCode": status_code},
        }


class _InMemoryS3Client:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def upload_file(self, filename: str, bucket: str, key: str, ExtraArgs=None) -> None:  # noqa: N803
        self.objects[(bucket, key)] = Path(filename).read_bytes()

    def head_object(self, Bucket: str, Key: str) -> dict[str, str]:  # noqa: N803
        if (Bucket, Key) not in self.objects:
            raise _MockClientError("404", 404)
        return {"ETag": "mock"}

    def download_file(self, bucket: str, key: str, filename: str) -> None:
        if (bucket, key) not in self.objects:
            raise _MockClientError("NoSuchKey", 404)
        Path(filename).write_bytes(self.objects[(bucket, key)])

    def delete_object(self, Bucket: str, Key: str) -> None:  # noqa: N803
        self.objects.pop((Bucket, Key), None)


def _valid_prod_settings(**overrides) -> Settings:
    defaults = {
        "environment": "production",
        "debug": False,
        "jwt_secret_key": "a_very_strong_random_production_secret_key_over_32_chars",
        "database_url": "postgresql+psycopg://user:pass@db.example.com:5432/umf?sslmode=require",
        "cors_origins": ["https://universal-music-finder.vercel.app"],
        "storage_backend": "s3",
        "s3_bucket_name": "umf-media",
        "s3_access_key_id": "test-access-key",
        "s3_secret_access_key": "test-secret-key",
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)


def test_validate_production_configuration_enforces_guardrails() -> None:
    assert validate_production_configuration(_valid_prod_settings()) == []

    with pytest.raises(ValueError, match="DEBUG"):
        validate_production_configuration(_valid_prod_settings(debug=True))

    with pytest.raises(ValueError, match="SQLite"):
        validate_production_configuration(
            _valid_prod_settings(database_url="sqlite:///./dev.db")
        )

    with pytest.raises(ValueError, match="CORS_ORIGINS"):
        validate_production_configuration(_valid_prod_settings(cors_origins=["*"]))

    with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
        validate_production_configuration(
            _valid_prod_settings(
                jwt_secret_key="replace_with_a_cryptographically_secure_random_secret"
            )
        )

    with pytest.raises(ValueError, match="ephemeral"):
        validate_production_configuration(_valid_prod_settings(storage_backend="local"))

    with pytest.raises(ValueError, match="S3_BUCKET_NAME"):
        validate_production_configuration(_valid_prod_settings(s3_bucket_name=None))

    warnings = validate_production_configuration(
        _valid_prod_settings(storage_backend="local", allow_local_storage_in_production=True)
    )
    assert len(warnings) == 1


def test_s3_storage_backend_lifecycle_and_validation(tmp_path: Path) -> None:
    client = _InMemoryS3Client()
    backend = S3StorageBackend(
        bucket_name="umf-prod",
        access_key_id="ak",
        secret_access_key="sk",
        key_prefix="env/prod",
        temp_dir=tmp_path / "staging",
        client=client,
    )

    payload = b"ID3\x04\x00" + b"audio-bytes" * 20
    upload = UploadFile(
        file=BytesIO(payload),
        filename="track.mp3",
        headers=Headers({"content-type": "audio/mpeg"}),
    )

    stored = asyncio.run(
        backend.save_upload(
            upload_file=upload,
            storage_key="user1/raw/track.mp3",
            max_bytes=1024 * 1024,
            chunk_size=128,
            header_validator=lambda hdr: None,
        )
    )

    assert stored.storage_key == "user1/raw/track.mp3"
    assert stored.size_bytes == len(payload)
    assert backend.exists("user1/raw/track.mp3") is True
    assert list((tmp_path / "staging").glob("*.part")) == []

    # Materialize across worker boundary
    dest = tmp_path / "worker" / "input.mp3"
    backend.materialize_to_path("user1/raw/track.mp3", dest)
    assert dest.read_bytes() == payload

    # Save processed artifact back to object storage
    processed_src = tmp_path / "worker" / "processed.wav"
    processed_src.write_bytes(b"RIFF1234WAVEfmt ")
    proc_res = backend.save_from_path(
        src_path=processed_src,
        storage_key="user1/processed/output.wav",
        max_bytes=1024 * 1024,
    )
    assert proc_res.size_bytes == len(b"RIFF1234WAVEfmt ")
    assert backend.exists("user1/processed/output.wav") is True

    # Delete and verify removal
    assert backend.delete("user1/raw/track.mp3") is True
    assert backend.exists("user1/raw/track.mp3") is False
    assert backend.delete("user1/raw/track.mp3") is False

    with pytest.raises(FileNotFoundError):
        backend.materialize_to_path("user1/raw/track.mp3", tmp_path / "missing.mp3")


def test_s3_storage_rejects_empty_oversized_and_traversal_keys(tmp_path: Path) -> None:
    backend = S3StorageBackend(
        bucket_name="umf-prod",
        access_key_id="ak",
        secret_access_key="sk",
        temp_dir=tmp_path / "staging",
        client=_InMemoryS3Client(),
    )

    with pytest.raises(BadRequestException):
        backend.exists("../etc/passwd")

    empty_upload = UploadFile(file=BytesIO(b""), filename="empty.mp3")
    with pytest.raises(ValidationException):
        asyncio.run(
            backend.save_upload(
                upload_file=empty_upload,
                storage_key="u/empty.mp3",
                max_bytes=1024,
                chunk_size=64,
                header_validator=lambda hdr: None,
            )
        )

    big_upload = UploadFile(file=BytesIO(b"x" * 2048), filename="big.mp3")
    with pytest.raises(PayloadTooLargeException):
        asyncio.run(
            backend.save_upload(
                upload_file=big_upload,
                storage_key="u/big.mp3",
                max_bytes=512,
                chunk_size=128,
                header_validator=lambda hdr: None,
            )
        )
    assert list((tmp_path / "staging").glob("*.part")) == []


def test_get_storage_backend_factory_selects_s3() -> None:
    settings = _valid_prod_settings()
    backend = get_storage_backend(settings)
    assert isinstance(backend, S3StorageBackend)


def test_celery_enables_ssl_for_rediss_urls() -> None:
    settings = _valid_prod_settings(redis_url="rediss://:secret@redis.upstash.io:6379/0")
    celery = create_celery_app(settings)
    assert celery.conf.broker_use_ssl == {"ssl_cert_reqs": ssl.CERT_REQUIRED}
    assert celery.conf.redis_backend_use_ssl == {"ssl_cert_reqs": ssl.CERT_REQUIRED}
    assert celery.conf.worker_max_tasks_per_child == 100
    assert celery.conf.broker_pool_limit == 3
