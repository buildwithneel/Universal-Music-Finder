"""Celery background tasks for multi-segment music recognition and full pipelines."""

from datetime import datetime, timezone
from typing import Any

from app.config import get_settings
from app.core.exceptions import ValidationException
from app.recognition.registry import create_provider_registry
from app.recognition.service import RecognitionEngine
from app.services import audio_service, recognition_service
from app.services.storage_service import get_storage_backend
from app.workers.base import (
    handle_worker_exception,
    load_job_and_user,
    mark_job_completed,
    update_job_progress,
    worker_db_session,
)
from app.workers.celery_app import celery_app


@celery_app.task(bind=True, name="app.workers.recognition_tasks.recognize_media_job")
def recognize_media_job(self, job_id: str) -> dict[str, Any]:
    """Run multi-segment music recognition in the background for processed media."""
    settings = get_settings()
    storage = get_storage_backend(settings)
    engine = RecognitionEngine(
        registry=create_provider_registry(settings),
        settings=settings,
    )

    with worker_db_session() as db:
        job = None
        try:
            job, user = load_job_and_user(db, job_id)
            if job.status in ("completed", "cancelled"):
                return job.result_summary or {"job_id": job_id, "status": job.status}
            if job.media_file_id is None:
                raise ValidationException(
                    message="Recognition job is missing media_file_id",
                    error_code="INVALID_JOB_PAYLOAD",
                )

            job.status = "processing"
            job.attempts = (job.attempts or 0) + 1
            job.started_at = job.started_at or datetime.now(timezone.utc)
            job.error_code = None
            job.error_message = None
            update_job_progress(db, job, progress=25, current_step="recognizing_segments")

            recognition = recognition_service.recognize_media_file(
                db=db,
                user=user,
                media_id=job.media_file_id,
                settings=settings,
                storage=storage,
                engine=engine,
            )

            summary = {
                "job_id": str(job.id),
                "media_id": str(job.media_file_id),
                "recognition_id": str(recognition.id),
                "recognition_status": recognition.status,
                "provider": recognition.provider,
                "matches_count": len(recognition.matches),
                "total_segments": recognition.total_segments,
                "processed_segments": recognition.processed_segments,
                "failed_segments": recognition.failed_segments,
                "skipped_segments": recognition.skipped_segments,
            }
            return mark_job_completed(
                db,
                job,
                result_summary=summary,
                recognition_id=recognition.id,
            )
        except Exception as exc:
            return handle_worker_exception(
                task=self,
                db=db,
                job=job,
                exc=exc,
                settings=settings,
            )


@celery_app.task(bind=True, name="app.workers.recognition_tasks.full_pipeline_job")
def full_pipeline_job(self, job_id: str) -> dict[str, Any]:
    """Run extraction, DSP preprocessing, and multi-segment recognition in one job."""
    settings = get_settings()
    storage = get_storage_backend(settings)
    engine = RecognitionEngine(
        registry=create_provider_registry(settings),
        settings=settings,
    )

    with worker_db_session() as db:
        job = None
        try:
            job, user = load_job_and_user(db, job_id)
            if job.status in ("completed", "cancelled"):
                return job.result_summary or {"job_id": job_id, "status": job.status}
            if job.media_file_id is None:
                raise ValidationException(
                    message="Pipeline job is missing media_file_id",
                    error_code="INVALID_JOB_PAYLOAD",
                )

            job.status = "processing"
            job.attempts = (job.attempts or 0) + 1
            job.started_at = job.started_at or datetime.now(timezone.utc)
            job.error_code = None
            job.error_message = None
            update_job_progress(db, job, progress=15, current_step="extracting_audio")

            media, _ = audio_service.process_user_media_file(
                db=db,
                user=user,
                media_id=job.media_file_id,
                settings=settings,
                storage=storage,
            )

            db.refresh(job)
            if job.status == "cancelled":
                return {"job_id": job_id, "status": "cancelled"}

            update_job_progress(db, job, progress=45, current_step="preprocessing_audio")
            media = audio_service.preprocess_user_media_file(
                db=db,
                user=user,
                media_id=media.id,
                settings=settings,
                storage=storage,
            )

            db.refresh(job)
            if job.status == "cancelled":
                return {"job_id": job_id, "status": "cancelled"}

            update_job_progress(db, job, progress=70, current_step="recognizing_segments")
            recognition = recognition_service.recognize_media_file(
                db=db,
                user=user,
                media_id=media.id,
                settings=settings,
                storage=storage,
                engine=engine,
            )

            summary = {
                "job_id": str(job.id),
                "media_id": str(media.id),
                "recognition_id": str(recognition.id),
                "recognition_status": recognition.status,
                "provider": recognition.provider,
                "matches_count": len(recognition.matches),
                "total_segments": recognition.total_segments,
                "processed_segments": recognition.processed_segments,
                "failed_segments": recognition.failed_segments,
                "skipped_segments": recognition.skipped_segments,
                "preprocessed": bool(media.preprocessed_storage_key),
            }
            return mark_job_completed(
                db,
                job,
                result_summary=summary,
                recognition_id=recognition.id,
            )
        except Exception as exc:
            return handle_worker_exception(
                task=self,
                db=db,
                job=job,
                exc=exc,
                settings=settings,
            )
