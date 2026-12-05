"""Shared database session lifecycle, retry classification, and job state helpers for workers."""

from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any
import uuid

from celery import Task
from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.core.exceptions import (
    AppException,
    BadGatewayException,
    ConflictException,
    ForbiddenException,
    GatewayTimeoutException,
    NotFoundException,
    PayloadTooLargeException,
    ServiceUnavailableException,
    ValidationException,
)
from app.core.logging import get_logger
from app.database.connection import get_session_factory
from app.models.job import Job
from app.models.user import User

logger = get_logger("workers.base")

_PERMANENT_APP_EXCEPTIONS = (
    NotFoundException,
    ForbiddenException,
    ValidationException,
    PayloadTooLargeException,
    ConflictException,
)


@contextmanager
def worker_db_session() -> Generator[Session, None, None]:
    """Create a dedicated SQLAlchemy session per worker task and always close it."""
    factory = get_session_factory()
    db = factory()
    try:
        yield db
    finally:
        db.close()


def is_transient_error(exc: Exception) -> bool:
    """Return True if an exception represents a transient failure safe for bounded retry."""
    if isinstance(exc, SoftTimeLimitExceeded):
        return False
    if isinstance(exc, _PERMANENT_APP_EXCEPTIONS):
        return False
    if isinstance(exc, BadGatewayException):
        return exc.error_code != "PROVIDER_AUTH_ERROR"
    if isinstance(exc, (ServiceUnavailableException, GatewayTimeoutException)):
        return True
    if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
        return True
    return False


def load_job_and_user(db: Session, job_id_str: str) -> tuple[Job, User]:
    """Load Job and its owning User from the worker session."""
    job_uuid = uuid.UUID(job_id_str)
    job = db.scalar(select(Job).where(Job.id == job_uuid))
    if job is None:
        raise NotFoundException("Background job not found", error_code="JOB_NOT_FOUND")
    user = db.scalar(select(User).where(User.id == job.user_id))
    if user is None:
        raise NotFoundException("Job owner user not found", error_code="USER_NOT_FOUND")
    return job, user


def update_job_progress(
    db: Session,
    job: Job,
    *,
    progress: int,
    current_step: str,
    status: str | None = None,
) -> None:
    """Persist intermediate job progress safely."""
    if status is not None:
        job.status = status
    job.progress = max(0, min(100, progress))
    job.current_step = current_step
    db.commit()


def mark_job_completed(
    db: Session,
    job: Job,
    *,
    result_summary: dict[str, Any],
    recognition_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Mark job completed and persist safe result metadata."""
    job.status = "completed"
    job.progress = 100
    job.current_step = "completed"
    job.error_code = None
    job.error_message = None
    job.result_summary = result_summary
    if recognition_id is not None:
        job.recognition_id = recognition_id
    job.completed_at = datetime.now(timezone.utc)
    db.commit()
    return result_summary


def handle_worker_exception(
    *,
    task: Task,
    db: Session,
    job: Job | None,
    exc: Exception,
    settings: Settings,
) -> dict[str, Any]:
    """Classify failure as transient retry or permanent failure and update Job record."""
    if isinstance(exc, AppException):
        error_code = exc.error_code
        error_message = exc.message
    elif isinstance(exc, SoftTimeLimitExceeded):
        error_code = "TASK_TIMEOUT"
        error_message = "Background task exceeded execution time limit"
    else:
        error_code = "WORKER_EXECUTION_ERROR"
        error_message = "Unexpected error during background task execution"

    transient = is_transient_error(exc)
    retries_used = getattr(task.request, "retries", 0) or 0

    if transient and retries_used < settings.celery_max_retries:
        if job is not None:
            db.rollback()
            job.status = "queued"
            job.current_step = "retrying"
            job.error_code = error_code
            job.error_message = error_message
            db.commit()
        countdown = settings.celery_retry_backoff_seconds * (2**retries_used)
        logger.warning(
            "Retrying task=%s job_id=%s attempt=%d/%d code=%s",
            task.name,
            job.id if job else None,
            retries_used + 1,
            settings.celery_max_retries,
            error_code,
        )
        raise task.retry(exc=exc, countdown=countdown)

    if job is not None:
        db.rollback()
        job.status = "failed"
        job.current_step = "failed"
        job.error_code = error_code
        job.error_message = error_message
        job.completed_at = datetime.now(timezone.utc)
        db.commit()

    logger.error(
        "Background job failed permanently task=%s job_id=%s code=%s",
        task.name,
        job.id if job else None,
        error_code,
    )
    return {
        "job_id": str(job.id) if job else None,
        "status": "failed",
        "error_code": error_code,
        "error_message": error_message,
    }
