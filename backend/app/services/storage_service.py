"""Storage abstraction with local filesystem and S3-compatible object storage backends."""

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
from typing import Any
import uuid

from fastapi import UploadFile

from app.config import Settings
from app.core.exceptions import (
    BadRequestException,
    PayloadTooLargeException,
    ServiceUnavailableException,
    ValidationException,
)
from app.core.logging import get_logger

logger = get_logger("storage")


@dataclass(frozen=True)
class StoredFileResult:
    """Metadata produced after streaming a validated file to storage."""

    storage_key: str
    size_bytes: int
    sha256_checksum: str


class StorageBackend(ABC):
    """Abstract storage backend interface supporting local and S3-compatible object storage."""

    @abstractmethod
    async def save_upload(
        self,
        *,
        upload_file: UploadFile,
        storage_key: str,
        max_bytes: int,
        chunk_size: int,
        header_validator: Callable[[bytes], None],
    ) -> StoredFileResult:
        """Stream an uploaded file to storage while validating size and header bytes."""

    @abstractmethod
    def exists(self, storage_key: str) -> bool:
        """Return True if the object identified by storage_key exists."""

    @abstractmethod
    def delete(self, storage_key: str) -> bool:
        """Delete the object identified by storage_key; return True if removed."""

    @abstractmethod
    def materialize_to_path(self, storage_key: str, dest_path: Path) -> Path:
        """Copy the stored object to a local working path without altering the original."""

    @abstractmethod
    def save_from_path(
        self,
        *,
        src_path: Path,
        storage_key: str,
        max_bytes: int,
        chunk_size: int = 1048576,
    ) -> StoredFileResult:
        """Store a local file under storage_key while verifying size and SHA-256."""


def _validate_relative_storage_key(storage_key: str) -> str:
    """Reject empty, absolute, or traversal storage keys."""
    if not storage_key or storage_key.startswith(("/", "\\")) or ".." in Path(storage_key).parts:
        raise BadRequestException(
            message="Invalid storage key",
            error_code="INVALID_STORAGE_KEY",
        )
    return storage_key.replace("\\", "/")


async def _stream_upload_to_part_file(
    *,
    upload_file: UploadFile,
    part_path: Path,
    max_bytes: int,
    chunk_size: int,
    header_validator: Callable[[bytes], None],
) -> tuple[int, str]:
    """Stream an UploadFile to part_path while verifying size, empty check, headers, and SHA-256."""
    hasher = hashlib.sha256()
    total_bytes = 0
    header_buffer = bytearray()
    header_validated = False

    with part_path.open("wb") as out_file:
        while True:
            chunk = await upload_file.read(chunk_size)
            if not chunk:
                break

            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                limit_label = (
                    f"{max_bytes // (1024 * 1024)} MB"
                    if max_bytes >= 1024 * 1024
                    else f"{max_bytes} bytes"
                )
                raise PayloadTooLargeException(
                    message=f"Uploaded file exceeds maximum allowed size of {limit_label}",
                    error_code="PAYLOAD_TOO_LARGE",
                )

            if len(header_buffer) < 64:
                needed = 64 - len(header_buffer)
                header_buffer.extend(chunk[:needed])

            if not header_validated and len(header_buffer) >= 64:
                header_validator(bytes(header_buffer))
                header_validated = True

            hasher.update(chunk)
            out_file.write(chunk)

    if total_bytes == 0:
        raise ValidationException(
            message="Uploaded file must not be empty",
            error_code="EMPTY_FILE",
        )

    if not header_validated:
        header_validator(bytes(header_buffer))

    return total_bytes, hasher.hexdigest()


def _inspect_local_file(src_path: Path, max_bytes: int, chunk_size: int) -> tuple[int, str]:
    """Compute byte size and SHA-256 of a local file while enforcing max_bytes."""
    hasher = hashlib.sha256()
    total_bytes = 0
    with src_path.open("rb") as in_file:
        while True:
            chunk = in_file.read(chunk_size)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                raise PayloadTooLargeException(
                    message=(
                        f"Processed file exceeds maximum allowed size of "
                        f"{max(1, max_bytes // (1024 * 1024))} MB"
                    ),
                    error_code="PROCESSED_AUDIO_TOO_LARGE",
                )
            hasher.update(chunk)

    if total_bytes == 0:
        raise ValidationException(
            message="Processed audio file must not be empty",
            error_code="EMPTY_PROCESSED_AUDIO",
        )
    return total_bytes, hasher.hexdigest()


class LocalStorageBackend(StorageBackend):
    """Local filesystem storage backend isolated from public/static directories."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir.resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_path(self, storage_key: str) -> Path:
        """Resolve storage_key inside base_dir and reject any path traversal."""
        safe_key = _validate_relative_storage_key(storage_key)
        candidate = (self.base_dir / safe_key).resolve()
        if not candidate.is_relative_to(self.base_dir):
            raise BadRequestException(
                message="Invalid storage path",
                error_code="INVALID_STORAGE_KEY",
            )
        return candidate

    async def save_upload(
        self,
        *,
        upload_file: UploadFile,
        storage_key: str,
        max_bytes: int,
        chunk_size: int,
        header_validator: Callable[[bytes], None],
    ) -> StoredFileResult:
        """Stream UploadFile chunks to disk with incremental SHA-256 and cleanup on failure."""
        target_path = self._resolve_path(storage_key)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        part_path = target_path.with_name(f"{target_path.name}.{uuid.uuid4().hex}.part")
        committed = False

        try:
            total_bytes, digest = await _stream_upload_to_part_file(
                upload_file=upload_file,
                part_path=part_path,
                max_bytes=max_bytes,
                chunk_size=chunk_size,
                header_validator=header_validator,
            )
            os.replace(part_path, target_path)
            committed = True
            return StoredFileResult(
                storage_key=storage_key,
                size_bytes=total_bytes,
                sha256_checksum=digest,
            )
        finally:
            if not committed:
                for path in (part_path, target_path):
                    try:
                        if path.exists():
                            path.unlink()
                    except OSError:
                        logger.warning(
                            "Failed to clean up incomplete file for storage_key=%s",
                            storage_key,
                        )

    def exists(self, storage_key: str) -> bool:
        """Return True if the stored file exists on disk."""
        target_path = self._resolve_path(storage_key)
        return target_path.is_file()

    def delete(self, storage_key: str) -> bool:
        """Delete a stored file from disk safely without exposing filesystem paths."""
        target_path = self._resolve_path(storage_key)
        if not target_path.exists():
            return False
        target_path.unlink()
        return True

    def materialize_to_path(self, storage_key: str, dest_path: Path) -> Path:
        """Copy a stored file to dest_path without mutating the original upload."""
        src_path = self._resolve_path(storage_key)
        if not src_path.is_file():
            raise FileNotFoundError("Stored media file not found")
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src_path, dest_path)
        return dest_path

    def save_from_path(
        self,
        *,
        src_path: Path,
        storage_key: str,
        max_bytes: int,
        chunk_size: int = 1048576,
    ) -> StoredFileResult:
        """Stream a local file into managed storage atomically with size verification."""
        target_path = self._resolve_path(storage_key)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        part_path = target_path.with_name(f"{target_path.name}.{uuid.uuid4().hex}.part")
        committed = False

        try:
            total_bytes, digest = _inspect_local_file(src_path, max_bytes, chunk_size)
            shutil.copyfile(src_path, part_path)
            os.replace(part_path, target_path)
            committed = True
            return StoredFileResult(
                storage_key=storage_key,
                size_bytes=total_bytes,
                sha256_checksum=digest,
            )
        finally:
            if not committed:
                for path in (part_path, target_path):
                    try:
                        if path.exists():
                            path.unlink()
                    except OSError:
                        logger.warning(
                            "Failed to clean up partial processed file for storage_key=%s",
                            storage_key,
                        )


class S3StorageBackend(StorageBackend):
    """S3-compatible persistent object storage backend (AWS S3, Cloudflare R2, Backblaze B2, MinIO)."""

    def __init__(
        self,
        *,
        bucket_name: str,
        access_key_id: str,
        secret_access_key: str,
        endpoint_url: str | None = None,
        region_name: str = "auto",
        key_prefix: str = "umf",
        force_path_style: bool = True,
        temp_dir: Path | None = None,
        client: Any = None,
    ) -> None:
        self.bucket_name = bucket_name
        self.key_prefix = key_prefix.strip("/")
        self.temp_dir = (temp_dir or Path(tempfile.gettempdir()) / "umf-s3-staging").resolve()
        self.temp_dir.mkdir(parents=True, exist_ok=True)

        if client is not None:
            self._client = client
        else:
            import boto3
            from botocore.config import Config

            boto_cfg = Config(
                s3={"addressing_style": "path" if force_path_style else "auto"},
                retries={"max_attempts": 3, "mode": "standard"},
            )
            self._client = boto3.client(
                "s3",
                endpoint_url=endpoint_url,
                region_name=region_name or "auto",
                aws_access_key_id=access_key_id,
                aws_secret_access_key=secret_access_key,
                config=boto_cfg,
            )

    def _object_key(self, storage_key: str) -> str:
        safe_key = _validate_relative_storage_key(storage_key)
        return f"{self.key_prefix}/{safe_key}" if self.key_prefix else safe_key

    @staticmethod
    def _is_not_found_error(exc: Exception) -> bool:
        response = getattr(exc, "response", None)
        if not isinstance(response, dict):
            return False
        err = response.get("Error") or {}
        code = str(err.get("Code", ""))
        status = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        return code in {"404", "NoSuchKey", "NotFound"} or status == 404

    async def save_upload(
        self,
        *,
        upload_file: UploadFile,
        storage_key: str,
        max_bytes: int,
        chunk_size: int,
        header_validator: Callable[[bytes], None],
    ) -> StoredFileResult:
        """Validate uploaded stream via temporary staging file and upload to S3 object storage."""
        object_key = self._object_key(storage_key)
        part_path = self.temp_dir / f"upload-{uuid.uuid4().hex}.part"

        try:
            total_bytes, digest = await _stream_upload_to_part_file(
                upload_file=upload_file,
                part_path=part_path,
                max_bytes=max_bytes,
                chunk_size=chunk_size,
                header_validator=header_validator,
            )
            extra_args = {"ContentType": upload_file.content_type} if upload_file.content_type else None
            try:
                self._client.upload_file(
                    str(part_path),
                    self.bucket_name,
                    object_key,
                    ExtraArgs=extra_args,
                )
            except Exception as exc:
                logger.warning("Failed to upload object storage_key=%s: %s", storage_key, exc)
                raise ServiceUnavailableException(
                    message="Object storage upload failed; please retry shortly",
                    error_code="STORAGE_UNAVAILABLE",
                ) from exc

            return StoredFileResult(
                storage_key=storage_key,
                size_bytes=total_bytes,
                sha256_checksum=digest,
            )
        finally:
            try:
                if part_path.exists():
                    part_path.unlink()
            except OSError:
                logger.warning("Failed to remove temporary staging upload file")

    def exists(self, storage_key: str) -> bool:
        """Return True if object exists in S3 bucket."""
        object_key = self._object_key(storage_key)
        try:
            self._client.head_object(Bucket=self.bucket_name, Key=object_key)
            return True
        except Exception as exc:
            if self._is_not_found_error(exc):
                return False
            logger.warning("S3 head_object failed for storage_key=%s: %s", storage_key, exc)
            return False

    def delete(self, storage_key: str) -> bool:
        """Delete object from S3 bucket cleanly."""
        object_key = self._object_key(storage_key)
        if not self.exists(storage_key):
            return False
        self._client.delete_object(Bucket=self.bucket_name, Key=object_key)
        return True

    def materialize_to_path(self, storage_key: str, dest_path: Path) -> Path:
        """Download S3 object to a local working path for FFmpeg or ML processing."""
        object_key = self._object_key(storage_key)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._client.download_file(self.bucket_name, object_key, str(dest_path))
        except Exception as exc:
            if self._is_not_found_error(exc):
                raise FileNotFoundError("Stored media file not found") from exc
            logger.warning("Failed to download object storage_key=%s: %s", storage_key, exc)
            raise ServiceUnavailableException(
                message="Object storage download failed; please retry shortly",
                error_code="STORAGE_UNAVAILABLE",
            ) from exc
        return dest_path

    def save_from_path(
        self,
        *,
        src_path: Path,
        storage_key: str,
        max_bytes: int,
        chunk_size: int = 1048576,
    ) -> StoredFileResult:
        """Verify local processed artifact and upload to S3 bucket."""
        object_key = self._object_key(storage_key)
        total_bytes, digest = _inspect_local_file(src_path, max_bytes, chunk_size)
        try:
            self._client.upload_file(str(src_path), self.bucket_name, object_key)
        except Exception as exc:
            logger.warning("Failed to store processed object storage_key=%s: %s", storage_key, exc)
            raise ServiceUnavailableException(
                message="Object storage upload failed; please retry shortly",
                error_code="STORAGE_UNAVAILABLE",
            ) from exc
        return StoredFileResult(
            storage_key=storage_key,
            size_bytes=total_bytes,
            sha256_checksum=digest,
        )


def get_storage_backend(settings: Settings) -> StorageBackend:
    """Construct the configured storage backend instance."""
    if settings.storage_backend == "local":
        return LocalStorageBackend(Path(settings.media_storage_dir))
    if settings.storage_backend == "s3":
        if not settings.s3_bucket_name:
            raise ValueError("S3_BUCKET_NAME must be configured when STORAGE_BACKEND=s3.")
        if not settings.s3_access_key_id or not settings.s3_secret_access_key:
            raise ValueError(
                "S3_ACCESS_KEY_ID and S3_SECRET_ACCESS_KEY must be configured when STORAGE_BACKEND=s3."
            )
        return S3StorageBackend(
            bucket_name=settings.s3_bucket_name,
            access_key_id=settings.s3_access_key_id.get_secret_value().strip(),
            secret_access_key=settings.s3_secret_access_key.get_secret_value().strip(),
            endpoint_url=settings.s3_endpoint_url,
            region_name=settings.s3_region,
            key_prefix=settings.s3_key_prefix,
            force_path_style=settings.s3_force_path_style,
            temp_dir=Path(settings.temp_storage_dir),
        )
    raise ValueError(f"Unsupported storage backend: {settings.storage_backend}")
