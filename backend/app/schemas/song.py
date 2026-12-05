"""Song metadata response schemas."""

from datetime import datetime
import uuid

from pydantic import BaseModel, ConfigDict


class SongResponse(BaseModel):
    """Public song metadata returned inside recognition matches."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    artist: str
    album: str | None = None
    release_date: str | None = None
    label: str | None = None
    isrc: str | None = None
    artwork_url: str | None = None
    spotify_url: str | None = None
    youtube_url: str | None = None
    apple_music_url: str | None = None
    song_link: str | None = None
    created_at: datetime
