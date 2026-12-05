"""Database-backed multi-segment music recognition orchestration and history service."""

from datetime import datetime, timezone
from typing import Any
import uuid

from kombu.exceptions import KombuError
from redis.exceptions import RedisError
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.audio.segmenter import plan_segments_for_wav
from app.config import Settings
from app.core.exceptions import (
    AppException,
    ForbiddenException,
    NotFoundException,
    ValidationException,
)
from app.core.logging import get_logger
from app.models.recognition import Recognition, RecognitionMatch
from app.models.song import Song
from app.models.user import User
from app.recognition.schemas import NormalizedTrackMatch
from app.recognition.service import RecognitionEngine
from app.services.media_service import get_user_media_file
from app.services.storage_service import StorageBackend
from app.utils.file_handler import TemporaryProcessingWorkspace

logger = get_logger("services.recognition")


def _find_or_create_song(db: Session, match: NormalizedTrackMatch) -> Song:
    """Reuse an existing Song by ISRC or normalized (title, artist) to prevent duplicates."""
    existing: Song | None = None

    if match.isrc:
        normalized_isrc = match.isrc.strip().upper()
        existing = db.scalar(
            select(Song).where(func.upper(Song.isrc) == normalized_isrc)
        )
    else:
        normalized_isrc = None

    if existing is None:
        existing = db.scalar(
            select(Song).where(
                func.lower(Song.title) == match.title.strip().lower(),
                func.lower(Song.artist) == match.artist.strip().lower(),
            )
        )

    if existing is not None:
        # Enrich missing metadata fields without overwriting existing canonical values
        if existing.album is None and match.album is not None:
            existing.album = match.album
        if existing.release_date is None and match.release_date is not None:
            existing.release_date = match.release_date
        if existing.label is None and match.label is not None:
            existing.label = match.label
        if existing.isrc is None and normalized_isrc is not None:
            existing.isrc = normalized_isrc
        if existing.artwork_url is None and match.artwork_url is not None:
            existing.artwork_url = match.artwork_url
        if existing.spotify_url is None and match.spotify_url is not None:
            existing.spotify_url = match.spotify_url
        if existing.youtube_url is None and match.youtube_url is not None:
            existing.youtube_url = match.youtube_url
        if existing.apple_music_url is None and match.apple_music_url is not None:
            existing.apple_music_url = match.apple_music_url
        if existing.song_link is None and match.song_link is not None:
            existing.song_link = match.song_link
        return existing

    song = Song(
        title=match.title.strip(),
        artist=match.artist.strip(),
        album=match.album,
        release_date=match.release_date,
        label=match.label,
        isrc=normalized_isrc,
        artwork_url=match.artwork_url,
        spotify_url=match.spotify_url,
        youtube_url=match.youtube_url,
        apple_music_url=match.apple_music_url,
        song_link=match.song_link,
        original_provider_metadata={
            "provider": match.provider,
            "provider_track_id": match.provider_track_id,
            "title": match.title.strip(),
            "artist": match.artist.strip(),
            "album": match.album,
            "release_date": match.release_date,
            "label": match.label,
            "isrc": normalized_isrc,
            "artwork_url": match.artwork_url,
            "spotify_url": match.spotify_url,
            "apple_music_url": match.apple_music_url,
            "youtube_url": match.youtube_url,
            "song_link": match.song_link,
        },
    )
    db.add(song)
    db.flush()
    return song


def _enqueue_song_enrichment_if_needed(song_ids: list[str], settings: Settings) -> bool:
    """Schedule non-blocking metadata enrichment in Celery without delaying recognition."""
    if (
        not song_ids
        or not settings.metadata_enrichment_enabled
        or not settings.metadata_async_enrichment_on_recognition
        or settings.celery_task_always_eager
    ):
        return False
    try:
        from app.workers.metadata_tasks import enrich_songs_metadata_job

        enrich_songs_metadata_job.apply_async(args=[song_ids])
        return True
    except (KombuError, RedisError, OSError) as exc:
        logger.warning(
            "Skipping async metadata enrichment (broker unavailable: %s)",
            type(exc).__name__,
        )
        return False


def recognize_media_file(
    *,
    db: Session,
    user: User,
    media_id: uuid.UUID,
    settings: Settings,
    storage: StorageBackend,
    engine: RecognitionEngine,
    segment_classifier: Any | None = None,
) -> Recognition:
    """Identify music across all segments of an owned processed MediaFile."""
    media = get_user_media_file(db=db, user=user, media_id=media_id)

    if media.upload_status != "processed" or not media.processed_storage_key:
        raise ValidationException(
            message="Media file must be processed before music recognition can run",
            error_code="MEDIA_NOT_PROCESSED",
        )

    if not storage.exists(media.processed_storage_key):
        raise NotFoundException(
            message="Processed audio file is missing from storage",
            error_code="PROCESSED_AUDIO_MISSING",
        )

    use_preprocessed = bool(
        media.preprocessed_storage_key and storage.exists(media.preprocessed_storage_key)
    )
    active_storage_key = (
        media.preprocessed_storage_key if use_preprocessed else media.processed_storage_key
    )
    timeline_offset = float(media.trim_offset_seconds or 0.0) if use_preprocessed else 0.0

    recognition = Recognition(
        user_id=user.id,
        media_file_id=media.id,
        input_type="upload",
        original_filename=media.original_filename,
        status="processing",
        duration=media.duration_seconds,
    )
    db.add(recognition)
    db.commit()
    db.refresh(recognition)

    try:
        with TemporaryProcessingWorkspace(settings.temp_storage_dir) as workspace:
            local_wav = workspace / "normalized.wav"
            storage.materialize_to_path(active_storage_key, local_wav)

            segments = plan_segments_for_wav(local_wav, settings)
            recognition.total_segments = len(segments)
            db.commit()

            outcome = engine.recognize_segments(
                wav_path=local_wav,
                segments=segments,
                timeline_offset_seconds=timeline_offset,
                segment_classifier=segment_classifier,
            )
    except AppException as exc:
        recognition.status = "failed"
        recognition.error_code = exc.error_code
        recognition.error_message = exc.message
        recognition.recognized_at = datetime.now(timezone.utc)
        db.commit()
        raise
    except Exception:
        recognition.status = "failed"
        recognition.error_code = "RECOGNITION_INTERNAL_ERROR"
        recognition.error_message = "Unexpected error during music recognition"
        recognition.recognized_at = datetime.now(timezone.utc)
        db.commit()
        logger.exception("Unexpected failure recognizing media_id=%s", media_id)
        raise

    now = datetime.now(timezone.utc)
    recognition.status = outcome.status
    recognition.provider = outcome.provider
    recognition.total_segments = outcome.total_segments
    recognition.processed_segments = outcome.processed_segments
    recognition.failed_segments = outcome.failed_segments
    recognition.skipped_segments = outcome.skipped_segments
    recognition.analysis_metadata = outcome.classification_summary
    recognition.recognized_at = now
    recognition.error_code = None
    recognition.error_message = None

    unenriched_song_ids: list[str] = []
    for match in outcome.matches:
        song = _find_or_create_song(db, match)
        if song.metadata_enriched_at is None and str(song.id) not in unenriched_song_ids:
            unenriched_song_ids.append(str(song.id))
        db.add(
            RecognitionMatch(
                recognition_id=recognition.id,
                song_id=song.id,
                start_time=match.start_time,
                end_time=match.end_time,
                segment_start_time=match.segment_start_time,
                segment_end_time=match.segment_end_time,
                provider=match.provider,
                provider_track_id=match.provider_track_id,
                timecode=match.timecode,
                confidence=match.confidence,
                external_metadata=match.provider_metadata or None,
            )
        )

    db.commit()
    from app.services.history_service import invalidate_user_history_cache

    invalidate_user_history_cache(
        user_id=user.id,
        settings=settings,
        recognition_id=recognition.id,
    )
    _enqueue_song_enrichment_if_needed(unenriched_song_ids, settings)
    return get_user_recognition(db=db, user=user, recognition_id=recognition.id)


def get_user_recognition(
    *,
    db: Session,
    user: User,
    recognition_id: uuid.UUID,
) -> Recognition:
    """Retrieve a Recognition with matches ordered chronologically, enforcing ownership."""
    stmt = (
        select(Recognition)
        .options(selectinload(Recognition.matches).selectinload(RecognitionMatch.song))
        .where(Recognition.id == recognition_id)
    )
    recognition = db.scalar(stmt)
    if recognition is None:
        raise NotFoundException(
            message="Recognition record not found",
            error_code="RECOGNITION_NOT_FOUND",
        )
    if recognition.user_id != user.id:
        raise ForbiddenException(
            message="You do not have permission to access this recognition result",
            error_code="RECOGNITION_ACCESS_DENIED",
        )
    return recognition


def list_user_recognitions(
    *,
    db: Session,
    user: User,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Recognition], int]:
    """List recognition history for the authenticated user ordered newest first."""
    total = db.scalar(
        select(func.count(Recognition.id)).where(Recognition.user_id == user.id)
    ) or 0

    stmt = (
        select(Recognition)
        .options(selectinload(Recognition.matches).selectinload(RecognitionMatch.song))
        .where(Recognition.user_id == user.id)
        .order_by(Recognition.created_at.desc())
        .offset(offset)
        .limit(limit)
    )
    items = list(db.scalars(stmt).all())
    return items, int(total)
