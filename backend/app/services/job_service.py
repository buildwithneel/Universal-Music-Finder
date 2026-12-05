"""Background job scheduling, tracking, and safe cancellation service."""

from datetime import datetime, timezone
import uuid

from kombu.exceptions import KombuError
from redis.exceptions import RedisError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import (
    ConflictException,
    ForbiddenException,
    NotFoundException,
    ServiceUnavailableException,
    ValidationException,
)
from app.core.logging import get_logger
from app.models.job import Job
from app.models.user import User
from app.schemas.job import JobCreateRequest
from app.services.media_service import get_user_media_file
from app.workers.analysis_tasks import analyze_media_job
from app.workers.celery_app import celery_app
from app.workers.media_tasks import process_media_job
from app.workers.recognition_tasks import full_pipeline_job, recognize_media_job

logger = get_logger("services.jobs")

_JOB_TASK_MAP = {
    "media_processing": process_media_job,
    "recognition": recognize_media_job,
    "full_pipeline": full_pipeline_job,
    "audio_analysis": analyze_media_job,
}

_ACTIVE_JOB_STATUSES = ("queued", "processing")
_TERMINAL_JOB_STATUSES = ("completed", "failed", "cancelled")


def create_and_dispatch_job(
    *,
    db: Session,
    user: User,
    payload: JobCreateRequest,
) -> Job:
    """Validate ownership/state, prevent duplicate active jobs, and enqueue Celery task."""
    media = get_user_media_file(db=db, user=user, media_id=payload.media_id)

    if payload.job_type in ("recognition", "audio_analysis") and media.upload_status != "processed":
        raise ValidationException(
            message=f"Media file must be processed before queueing a {payload.job_type} job",
            error_code="MEDIA_NOT_PROCESSED",
        )

    existing_active = db.scalar(
        select(Job).where(
            Job.user_id == user.id,
            Job.media_file_id == media.id,
            Job.job_type == payload.job_type,
            Job.status.in_(_ACTIVE_JOB_STATUSES),
        )
    )
    if existing_active is not None:
        raise ConflictException(
            message="An active background job of this type already exists for this media file",
            error_code="DUPLICATE_ACTIVE_JOB",
            details={"existing_job_id": str(existing_active.id)},
        )

    job = Job(
        user_id=user.id,
        media_file_id=media.id,
        job_type=payload.job_type,
        status="queued",
        progress=0,
        attempts=0,
        current_step="queued",
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    celery_task = _JOB_TASK_MAP[payload.job_type]
    try:
        async_result = celery_task.apply_async(args=[str(job.id)])
    except (KombuError, RedisError, OSError) as exc:
        logger.error("Failed to enqueue job_id=%s: %s", job.id, type(exc).__name__)
        job.status = "failed"
        job.current_step = "failed"
        job.error_code = "QUEUE_UNAVAILABLE"
        job.error_message = "Background queue service is currently unavailable"
        job.completed_at = datetime.now(timezone.utc)
        db.commit()
        raise ServiceUnavailableException(
            message="Background queue service is currently unavailable",
            error_code="QUEUE_UNAVAILABLE",
        ) from exc

    job.task_id = getattr(async_result, "id", None)
    db.commit()
    db.refresh(job)
    logger.info(
        "Enqueued job_id=%s type=%s task_id=%s user_id=%s",
        job.id,
        job.job_type,
        job.task_id,
        user.id,
    )
    return job


def get_user_job(
    *,
    db: Session,
    user: User,
    job_id: uuid.UUID,
) -> Job:
    """Retrieve a background job by ID while enforcing user ownership."""
    job = db.scalar(select(Job).where(Job.id == job_id))
    if job is None:
        raise NotFoundException(
            message="Background job not found",
            error_code="JOB_NOT_FOUND",
        )
    if job.user_id != user.id:
        raise ForbiddenException(
            message="You do not have permission to access this job",
            error_code="JOB_ACCESS_DENIED",
        )
    return job


def list_user_jobs(
    *,
    db: Session,
    user: User,
    limit: int = 20,
    offset: int = 0,
    status_filter: str | None = None,
    job_type_filter: str | None = None,
) -> tuple[list[Job], int]:
    """List background jobs owned by the authenticated user newest first."""
    filters = [Job.user_id == user.id]
    if status_filter is not None:
        filters.append(Job.status == status_filter)
    if job_type_filter is not None:
        filters.append(Job.job_type == job_type_filter)

    total = db.scalar(select(func.count(Job.id)).where(*filters)) or 0
    stmt = (
        select(Job)
        .where(*filters)
        .order_by(Job.created_at.desc())
        .offset(offset)
        .limit(limit)
    )
    items = list(db.scalars(stmt).all())
    return items, int(total)


def cancel_user_job(
    *,
    db: Session,
    user: User,
    job_id: uuid.UUID,
) -> Job:
    """Safely cancel a queued or cooperatively cancellable background job."""
    job = get_user_job(db=db, user=user, job_id=job_id)

    if job.status in _TERMINAL_JOB_STATUSES:
        raise ConflictException(
            message=f"Job cannot be cancelled because it is already '{job.status}'",
            error_code="JOB_ALREADY_TERMINAL",
        )

    if job.task_id:
        try:
            celery_app.control.revoke(job.task_id, terminate=False)
        except (KombuError, RedisError, OSError) as exc:
            logger.warning(
                "Could not revoke Celery task_id=%s during cancel: %s",
                job.task_id,
                type(exc).__name__,
            )

    job.status = "cancelled"
    job.current_step = "cancelled"
    job.completed_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(job)
    logger.info("Cancelled job_id=%s user_id=%s", job.id, user.id)
    return job
