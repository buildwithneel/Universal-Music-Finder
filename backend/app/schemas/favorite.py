"""Pydantic request and response schemas for user Favorites."""

from datetime import datetime
from typing import Any
import uuid

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.song import SongResponse


class FavoriteCreateRequest(BaseModel):
    """Payload for adding a song to the authenticated user's favorites."""

    song_id: uuid.UUID = Field(description="ID of the catalog Song to favorite.")
    recognition_id: uuid.UUID | None = Field(
        default=None,
        description="Optional owned Recognition run associated with this favorite.",
    )
    notes: str | None = Field(
        default=None,
        max_length=500,
        description="Optional user note stored with the favorite.",
    )


class FavoriteResponse(BaseModel):
    """Favorite item representation handling unavailable or deleted songs gracefully."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    song_id: uuid.UUID | None = None
    recognition_id: uuid.UUID | None = None
    notes: str | None = None
    song_available: bool
    song: SongResponse | None = None
    song_snapshot: dict[str, Any] | None = None
    created_at: datetime


class FavoriteListResponse(BaseModel):
    """Paginated favorites list with pagination metadata."""

    items: list[FavoriteResponse]
    total: int
    limit: int
    offset: int
    page: int
    total_pages: int
    has_more: bool


class FavoriteDeleteResponse(BaseModel):
    """Confirmation payload returned when a favorite is removed."""

    id: uuid.UUID
    message: str
