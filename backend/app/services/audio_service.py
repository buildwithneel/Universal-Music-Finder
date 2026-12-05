"""Modular media-processing service for audio extraction and normalization."""

from datetime import datetime, timezone
from pathlib import Path
import threading
import uuid

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.audio.extractor import check_ffmpeg_tools, probe_media_file
from app.audio.normalizer import normalize_to_wav
from app.audio.preprocessor import preprocess_audio_file
from app.config import Settings
from app.core.exceptions import (
    AppException,
    ConflictException,
    NotFoundException,
    ServiceUnavailableException,
    ValidationException,
)
from app.core.logging import get_logger
from app.models.media import MediaFile
from app.models.user import User
from app.services.media_service import get_user_media_file
from app.services.storage_service import StorageBackend
from app.utils.file_handler import (
    TemporaryProcessingWorkspace,
    generate_preprocessed_storage_key,
    generate_processed_storage_key,
)

logger = get_logger("audio.service")

_semaphore_lock = threading.Lock()
_processing_semaphores: dict[int, threading.BoundedSemaphore] = {}


def _get_processing_semaphore(max_concurrent: int) -> threading.BoundedSemaphore:
    """Return a bounded semaphore enforcing global concurrent FFmpeg execution limits."""
    with _semaphore_lock:
        semaphore = _processing_semaphores.get(max_concurrent)
        if semaphore is None:
            semaphore = threading.BoundedSemaphore(value=max_concurrent)
            _processing_semaphores[max_concurrent] = semaphore
        return semaphore


def process_user_media_file(
    *,
    db: Session,
    user: User,
    media_id: uuid.UUID,
    settings: Settings,
    storage: StorageBackend,
) -> tuple[MediaFile, bool]:
    """Extract and normalize audio from an owned uploaded media file.

    Designed as a synchronous, database-backed pipeline step that can later be
    dispatched asynchronously from Celery workers without modifying core logic.
    """
    media = get_user_media_file(db=db, user=user, media_id=media_id)

    if (
        media.upload_status == "processed"
        and media.processed_storage_key
        and storage.exists(media.processed_storage_key)
    ):
        return media, False

    previous_status = media.upload_status

    # Atomic status transition prevents unsafe concurrent processing of the same media
    claimed_id = db.scalar(
        update(MediaFile)
        .where(
            MediaFile.id == media_id,
            MediaFile.user_id == user.id,
            MediaFile.upload_status != "processing",
        )
        .values(upload_status="processing", processing_error_code=None)
        .returning(MediaFile.id)
    )
    if claimed_id is None:
        raise ConflictException(
            message="Media file is already being processed",
            error_code="MEDIA_ALREADY_PROCESSING",
        )
    db.commit()
    db.refresh(media)

    semaphore = _get_processing_semaphore(settings.max_concurrent_processing_tasks)
    if not semaphore.acquire(blocking=False):
        media.upload_status = previous_status
        db.commit()
        raise ServiceUnavailableException(
            message="Media processing capacity reached; please retry shortly",
            error_code="PROCESSING_CAPACITY_EXCEEDED",
        )

    processed_key = generate_processed_storage_key(
        user_id=user.id,
        media_id=media.id,
    )
    stored_processed = False

    try:
        tools = check_ffmpeg_tools(settings)

        if not storage.exists(media.storage_key):
            raise NotFoundException(
                message="Original uploaded media file is missing from storage",
                error_code="STORED_MEDIA_MISSING",
            )

        with TemporaryProcessingWorkspace(settings.temp_storage_dir) as workspace:
            input_path = workspace / f"source{media.file_extension}"
            output_path = workspace / "normalized.wav"

            storage.materialize_to_path(media.storage_key, input_path)
            probe = probe_media_file(input_path, settings=settings, tools=tools)
            normalized = normalize_to_wav(
                input_path=input_path,
                output_path=output_path,
                probe=probe,
                settings=settings,
                tools=tools,
            )

            stored = storage.save_from_path(
                src_path=normalized.output_path,
                storage_key=processed_key,
                max_bytes=settings.max_processed_audio_size_bytes,
                chunk_size=settings.upload_chunk_size_bytes,
            )
            stored_processed = True

        media.upload_status = "processed"
        media.processed_storage_key = stored.storage_key
        media.processed_file_size = normalized.file_size
        media.duration_seconds = normalized.duration_seconds
        media.sample_rate = normalized.sample_rate
        media.channels = normalized.channels
        media.audio_codec = normalized.audio_codec
        media.processing_error_code = None
        media.processed_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(media)

        logger.info(
            "Processed media id=%s duration=%.2fs sr=%d ch=%d reencoded=%s",
            media.id,
            normalized.duration_seconds,
            normalized.sample_rate,
            normalized.channels,
            normalized.reencoded,
        )
        return media, normalized.reencoded
    except AppException as exc:
        db.rollback()
        if stored_processed:
            try:
                storage.delete(processed_key)
            except OSError:
                logger.warning(
                    "Failed to clean up processed file after error for media_id=%s",
                    media_id,
                )
        media.upload_status = "failed"
        media.processing_error_code = exc.error_code
        db.commit()
        raise
    except Exception:
        db.rollback()
        if stored_processed:
            try:
                storage.delete(processed_key)
            except OSError:
                logger.warning(
                    "Failed to clean up processed file after error for media_id=%s",
                    media_id,
                )
        media.upload_status = "failed"
        media.processing_error_code = "INTERNAL_PROCESSING_ERROR"
        db.commit()
        logger.exception("Unexpected error processing media_id=%s", media_id)
        raise
    finally:
        semaphore.release()


def preprocess_user_media_file(
    *,
    db: Session,
    user: User,
    media_id: uuid.UUID,
    settings: Settings,
    storage: StorageBackend,
) -> MediaFile:
    """Run non-destructive DSP preprocessing on a processed media file (idempotent)."""
    media = get_user_media_file(db=db, user=user, media_id=media_id)

    if media.upload_status != "processed" or not media.processed_storage_key:
        raise ValidationException(
            message="Media file must be extracted before preprocessing",
            error_code="MEDIA_NOT_PROCESSED",
        )

    if not settings.preprocessing_enabled:
        return media

    # Avoid repeated preprocessing when valid artifact already exists
    if media.preprocessed_storage_key and storage.exists(media.preprocessed_storage_key):
        return media

    if not storage.exists(media.processed_storage_key):
        raise NotFoundException(
            message="Processed audio file is missing from storage",
            error_code="PROCESSED_AUDIO_MISSING",
        )

    preprocessed_key = generate_preprocessed_storage_key(
        user_id=user.id,
        media_id=media.id,
    )

    with TemporaryProcessingWorkspace(settings.temp_storage_dir) as workspace:
        src_wav = workspace / "extracted.wav"
        dst_wav = workspace / "preprocessed.wav"
        storage.materialize_to_path(media.processed_storage_key, src_wav)

        result = preprocess_audio_file(src_wav, dst_wav, settings=settings)
        stored = storage.save_from_path(
            src_path=result.output_path,
            storage_key=preprocessed_key,
            max_bytes=settings.max_processed_audio_size_bytes,
            chunk_size=settings.upload_chunk_size_bytes,
        )

    media.preprocessed_storage_key = stored.storage_key
    media.preprocessed_file_size = stored.size_bytes
    media.trim_offset_seconds = result.trim_offset_seconds
    media.preprocessing_metadata = result.to_metadata_dict()
    db.commit()
    db.refresh(media)
    return media
