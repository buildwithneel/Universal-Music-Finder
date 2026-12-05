"""Pydantic request and response schemas for background jobs."""

from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field


class JobCreateRequest(BaseModel):
    """Payload for scheduling a background media processing or recognition job."""

    media_id: uuid.UUID = Field(description="ID of an uploaded MediaFile owned by the user.")
    job_type: Literal["media_processing", "recognition", "full_pipeline", "audio_analysis"] = Field(
        description=(
            "Job workflow type: 'media_processing' (FFmpeg + DSP preprocessing), "
            "'recognition' (multi-segment recognition on processed media), "
            "'audio_analysis' (ML music/speech classification and segment embeddings), or "
            "'full_pipeline' (extract, preprocess, and recognize end-to-end)."
        )
    )


class JobResponse(BaseModel):
    """Public representation of a background job without internal paths or Redis details."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    media_file_id: uuid.UUID | None = None
    recognition_id: uuid.UUID | None = None
    job_type: str
    task_id: str | None = None
    status: str
    progress: int
    attempts: int
    current_step: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    result_summary: dict[str, Any] | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class JobListResponse(BaseModel):
    """Paginated list of background jobs for the authenticated user."""

    items: list[JobResponse]
    total: int
    limit: int
    offset: int
