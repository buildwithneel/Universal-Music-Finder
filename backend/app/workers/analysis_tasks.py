"""Celery background tasks for AI/ML audio classification and embedding extraction."""

from datetime import datetime, timezone
from typing import Any

from app.config import get_settings
from app.core.exceptions import ValidationException
from app.services import audio_analysis_service
from app.services.storage_service import get_storage_backend
from app.workers.base import (
    handle_worker_exception,
    load_job_and_user,
    mark_job_completed,
    update_job_progress,
    worker_db_session,
)
from app.workers.celery_app import celery_app


@celery_app.task(bind=True, name="app.workers.analysis_tasks.analyze_media_job")
def analyze_media_job(self, job_id: str) -> dict[str, Any]:
    """Run ML music/speech classification and embedding extraction in the background."""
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
                    message="Audio analysis job is missing media_file_id",
                    error_code="INVALID_JOB_PAYLOAD",
                )

            job.status = "processing"
            job.attempts = (job.attempts or 0) + 1
            job.started_at = job.started_at or datetime.now(timezone.utc)
            job.error_code = None
            job.error_message = None
            update_job_progress(db, job, progress=30, current_step="analyzing_audio_segments")

            analysis = audio_analysis_service.analyze_media_file(
                db=db,
                user=user,
                media_id=job.media_file_id,
                settings=settings,
                storage=storage,
                job_id=job.id,
            )

            summary = {
                "job_id": str(job.id),
                "media_id": str(job.media_file_id),
                "analysis_id": str(analysis.id),
                "analysis_status": analysis.status,
                "classifier_model": analysis.classifier_model_name,
                "embedding_model": analysis.embedding_model_name,
                "embedding_dimension": analysis.embedding_dimension,
                "total_segments": analysis.total_segments,
                "music_segments": analysis.music_segments,
                "speech_segments": analysis.speech_segments,
                "mixed_segments": analysis.mixed_segments,
                "silence_segments": analysis.silence_segments,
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
