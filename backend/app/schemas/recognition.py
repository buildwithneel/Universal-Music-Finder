"""Recognition request and response schemas."""

from datetime import datetime
from typing import Any
import uuid

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.song import SongResponse


class RecognitionMatchResponse(BaseModel):
    """Public representation of a matched song within a recognition request."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    start_time: float
    end_time: float | None = None
    segment_start_time: float | None = None
    segment_end_time: float | None = None
    provider: str
    provider_track_id: str | None = None
    timecode: str | None = None
    confidence: float | None = None
    external_metadata: dict[str, Any] | None = None
    song: SongResponse
    created_at: datetime


class RecognitionResponse(BaseModel):
    """Public representation of a music recognition run and its matches."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    media_file_id: uuid.UUID | None = None
    input_type: str
    original_filename: str | None = None
    status: str
    provider: str | None = None
    duration: float | None = None
    total_segments: int | None = None
    processed_segments: int | None = None
    failed_segments: int | None = None
    skipped_segments: int | None = None
    analysis_metadata: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    recognized_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    matches: list[RecognitionMatchResponse] = Field(default_factory=list)


class RecognitionListResponse(BaseModel):
    """Paginated list of recognition history entries for the authenticated user."""

    items: list[RecognitionResponse]
    total: int
    limit: int
    offset: int
    page: int = 1
    total_pages: int = 0
    has_more: bool = False


class RecognitionDeleteResponse(BaseModel):
    """Confirmation payload returned when deleting an owned recognition history entry."""

    id: uuid.UUID
    message: str
