"""Song metadata response schemas."""

from datetime import datetime
from typing import Any
import uuid

from pydantic import BaseModel, ConfigDict


class SongResponse(BaseModel):
    """Public song metadata returned inside recognition matches."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    artist: str
    artists: list[str] | None = None
    album: str | None = None
    release_date: str | None = None
    duration_ms: int | None = None
    label: str | None = None
    isrc: str | None = None
    artwork_url: str | None = None
    spotify_url: str | None = None
    youtube_url: str | None = None
    apple_music_url: str | None = None
    song_link: str | None = None
    metadata_source: str | None = None
    metadata_enriched_at: datetime | None = None
    original_provider_metadata: dict[str, Any] | None = None
    enrichment_metadata: dict[str, Any] | None = None
    created_at: datetime
