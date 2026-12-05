"""Media upload, ownership retrieval, and safe deletion business logic."""

import uuid

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audio.validator import validate_file_signature, validate_upload_metadata
from app.config import Settings
from app.core.exceptions import ForbiddenException, NotFoundException
from app.core.logging import get_logger
from app.models.media import MediaFile
from app.models.user import User
from app.services.storage_service import StorageBackend
from app.utils.file_handler import generate_storage_key

logger = get_logger("media")


async def upload_media_file(
    *,
    db: Session,
    user: User,
    upload_file: UploadFile,
    settings: Settings,
    storage: StorageBackend,
) -> MediaFile:
    """Validate, stream to storage, and record a newly uploaded media file."""
    try:
        validated = validate_upload_metadata(
            filename=upload_file.filename,
            content_type=upload_file.content_type,
        )
        storage_key = generate_storage_key(
            user_id=user.id,
            media_type=validated.spec.media_type,
            extension=validated.spec.extension,
        )

        stored = await storage.save_upload(
            upload_file=upload_file,
            storage_key=storage_key,
            max_bytes=settings.max_upload_size_bytes,
            chunk_size=settings.upload_chunk_size_bytes,
            header_validator=lambda header: validate_file_signature(
                header, validated.spec
            ),
        )

        media_record = MediaFile(
            user_id=user.id,
            original_filename=validated.sanitized_filename,
            storage_key=stored.storage_key,
            media_type=validated.spec.media_type,
            mime_type=validated.mime_type,
            file_size=stored.size_bytes,
            file_extension=validated.spec.extension,
            sha256_checksum=stored.sha256_checksum,
            upload_status="uploaded",
        )
        db.add(media_record)
        try:
            db.commit()
            db.refresh(media_record)
        except Exception:
            db.rollback()
            try:
                storage.delete(stored.storage_key)
            except OSError:
                logger.warning(
                    "Failed to clean up stored file after database failure for user_id=%s",
                    user.id,
                )
            raise

        logger.info(
            "Uploaded media id=%s type=%s size=%d user_id=%s",
            media_record.id,
            media_record.media_type,
            media_record.file_size,
            user.id,
        )
        return media_record
    finally:
        await upload_file.close()


def get_user_media_file(
    *,
    db: Session,
    user: User,
    media_id: uuid.UUID,
) -> MediaFile:
    """Retrieve a media record ensuring it exists and belongs to the requesting user."""
    media = db.scalar(select(MediaFile).where(MediaFile.id == media_id))
    if media is None:
        raise NotFoundException(
            message="Media file not found",
            error_code="MEDIA_NOT_FOUND",
        )
    if media.user_id != user.id:
        raise ForbiddenException(
            message="You do not have permission to access this media file",
            error_code="MEDIA_ACCESS_DENIED",
        )
    return media


def delete_user_media_file(
    *,
    db: Session,
    user: User,
    media_id: uuid.UUID,
    storage: StorageBackend,
) -> uuid.UUID:
    """Delete an owned media record and remove its original and processed stored files."""
    media = get_user_media_file(db=db, user=user, media_id=media_id)
    storage_keys = [media.storage_key]
    if media.processed_storage_key:
        storage_keys.append(media.processed_storage_key)
    if media.preprocessed_storage_key:
        storage_keys.append(media.preprocessed_storage_key)

    db.delete(media)
    db.commit()

    for key in storage_keys:
        try:
            removed = storage.delete(key)
            if not removed:
                logger.warning(
                    "Stored file already missing during delete for media_id=%s",
                    media_id,
                )
        except OSError:
            logger.error(
                "I/O error deleting stored file for media_id=%s",
                media_id,
            )

    logger.info("Deleted media id=%s user_id=%s", media_id, user.id)
    return media_id
