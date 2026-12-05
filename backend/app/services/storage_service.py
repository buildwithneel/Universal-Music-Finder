"""Storage abstraction and local filesystem storage implementation."""

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import shutil
import uuid

from fastapi import UploadFile

from app.config import Settings
from app.core.exceptions import BadRequestException, PayloadTooLargeException, ValidationException
from app.core.logging import get_logger

logger = get_logger("storage")


@dataclass(frozen=True)
class StoredFileResult:
    """Metadata produced after streaming a validated file to storage."""

    storage_key: str
    size_bytes: int
    sha256_checksum: str


class StorageBackend(ABC):
    """Abstract storage backend interface so local storage can later swap to cloud storage."""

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


class LocalStorageBackend(StorageBackend):
    """Local filesystem storage backend isolated from public/static directories."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir.resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_path(self, storage_key: str) -> Path:
        """Resolve storage_key inside base_dir and reject any path traversal."""
        if not storage_key or storage_key.startswith(("/", "\\")) or ".." in Path(storage_key).parts:
            raise BadRequestException(
                message="Invalid storage key",
                error_code="INVALID_STORAGE_KEY",
            )
        candidate = (self.base_dir / storage_key).resolve()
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

        hasher = hashlib.sha256()
        total_bytes = 0
        header_buffer = bytearray()
        header_validated = False
        committed = False

        try:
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
                header_validated = True

            os.replace(part_path, target_path)
            committed = True
            return StoredFileResult(
                storage_key=storage_key,
                size_bytes=total_bytes,
                sha256_checksum=hasher.hexdigest(),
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

        hasher = hashlib.sha256()
        total_bytes = 0
        committed = False

        try:
            with src_path.open("rb") as in_file, part_path.open("wb") as out_file:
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
                    out_file.write(chunk)

            if total_bytes == 0:
                raise ValidationException(
                    message="Processed audio file must not be empty",
                    error_code="EMPTY_PROCESSED_AUDIO",
                )

            os.replace(part_path, target_path)
            committed = True
            return StoredFileResult(
                storage_key=storage_key,
                size_bytes=total_bytes,
                sha256_checksum=hasher.hexdigest(),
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


def get_storage_backend(settings: Settings) -> StorageBackend:
    """Construct the configured storage backend instance."""
    if settings.storage_backend == "local":
        return LocalStorageBackend(Path(settings.media_storage_dir))
    raise ValueError(f"Unsupported storage backend: {settings.storage_backend}")
