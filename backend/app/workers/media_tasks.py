"""Celery background tasks for FFmpeg extraction and DSP audio preprocessing."""

from datetime import datetime, timezone
from typing import Any

from app.config import get_settings
from app.core.exceptions import ValidationException
from app.services import audio_service
from app.services.storage_service import get_storage_backend
from app.workers.base import (
    handle_worker_exception,
    load_job_and_user,
    mark_job_completed,
    update_job_progress,
    worker_db_session,
)
from app.workers.celery_app import celery_app


@celery_app.task(bind=True, name="app.workers.media_tasks.process_media_job")
def process_media_job(self, job_id: str) -> dict[str, Any]:
    """Extract, normalize, and preprocess audio for an uploaded MediaFile."""
    settings = get_settings()
    storage = get_storage_backend(settings)

    with worker_db_session() as db:
        job = None
        try:
            job, user = load_job_and_user(db, job_id)
            if job.status in ("completed", "cancelled"):
                return job.result_summary or {"job_id": job_id, "status": job.status}
            if job.media_file_id is None:
                raise ValidationException(
                    message="Media processing job is missing media_file_id",
                    error_code="INVALID_JOB_PAYLOAD",
                )

            job.status = "processing"
            job.attempts = (job.attempts or 0) + 1
            job.started_at = job.started_at or datetime.now(timezone.utc)
            job.error_code = None
            job.error_message = None
            update_job_progress(db, job, progress=15, current_step="extracting_audio")

            media, reencoded = audio_service.process_user_media_file(
                db=db,
                user=user,
                media_id=job.media_file_id,
                settings=settings,
                storage=storage,
            )

            db.refresh(job)
            if job.status == "cancelled":
                return {"job_id": job_id, "status": "cancelled"}

            update_job_progress(db, job, progress=65, current_step="preprocessing_audio")
            media = audio_service.preprocess_user_media_file(
                db=db,
                user=user,
                media_id=media.id,
                settings=settings,
                storage=storage,
            )

            summary = {
                "job_id": str(job.id),
                "media_id": str(media.id),
                "upload_status": media.upload_status,
                "duration_seconds": media.duration_seconds,
                "sample_rate": media.sample_rate,
                "channels": media.channels,
                "reencoded": reencoded,
                "preprocessed": bool(media.preprocessed_storage_key),
                "trim_offset_seconds": media.trim_offset_seconds or 0.0,
            }
            return mark_job_completed(db, job, result_summary=summary)
        except Exception as exc:
            return handle_worker_exception(
                task=self,
                db=db,
                job=job,
                exc=exc,
                settings=settings,
            )
