"""Authenticated background job management endpoints."""

from typing import Annotated, Literal
import uuid

from fastapi import APIRouter, Query, status

from app.core.rate_limit import rate_limit_dependency
from app.dependencies import CurrentUserDep, DBSessionDep
from app.schemas.job import JobCreateRequest, JobListResponse, JobResponse
from app.services import job_service

router = APIRouter(prefix="/jobs", tags=["Jobs"])


@router.post(
    "",
    response_model=JobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[rate_limit_dependency("expensive_analysis")],
    summary="Queue a background processing or recognition job",
    description=(
        "Schedule a Celery background job (`media_processing`, `recognition`, or "
        "`full_pipeline`) for an owned MediaFile."
    ),
)
def create_job(
    payload: JobCreateRequest,
    current_user: CurrentUserDep,
    db: DBSessionDep,
) -> JobResponse:
    """Create and enqueue a background processing/recognition job."""
    job = job_service.create_and_dispatch_job(
        db=db,
        user=current_user,
        payload=payload,
    )
    return JobResponse.model_validate(job)


@router.get(
    "/{job_id}",
    response_model=JobResponse,
    status_code=status.HTTP_200_OK,
    summary="Get background job status",
    description="Retrieve progress, status, and result summary for an owned job.",
)
def get_job(
    job_id: uuid.UUID,
    current_user: CurrentUserDep,
    db: DBSessionDep,
) -> JobResponse:
    """Return status and progress for an owned background job."""
    job = job_service.get_user_job(
        db=db,
        user=current_user,
        job_id=job_id,
    )
    return JobResponse.model_validate(job)


@router.get(
    "",
    response_model=JobListResponse,
    status_code=status.HTTP_200_OK,
    summary="List background jobs",
    description="List paginated background jobs owned by the authenticated user.",
)
def list_jobs(
    current_user: CurrentUserDep,
    db: DBSessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    job_status: Annotated[
        Literal["queued", "processing", "completed", "failed", "cancelled"] | None,
        Query(alias="status"),
    ] = None,
    job_type: Annotated[
        Literal["media_processing", "recognition", "full_pipeline", "audio_analysis"] | None,
        Query(),
    ] = None,
) -> JobListResponse:
    """Return paginated background job history for the authenticated user."""
    items, total = job_service.list_user_jobs(
        db=db,
        user=current_user,
        limit=limit,
        offset=offset,
        status_filter=job_status,
        job_type_filter=job_type,
    )
    return JobListResponse(
        items=[JobResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/{job_id}/cancel",
    response_model=JobResponse,
    status_code=status.HTTP_200_OK,
    summary="Cancel a queued or active background job",
    description="Safely cancel an owned job if it has not yet reached a terminal state.",
)
def cancel_job(
    job_id: uuid.UUID,
    current_user: CurrentUserDep,
    db: DBSessionDep,
) -> JobResponse:
    """Safely revoke and mark an owned background job as cancelled."""
    job = job_service.cancel_user_job(
        db=db,
        user=current_user,
        job_id=job_id,
    )
    return JobResponse.model_validate(job)
