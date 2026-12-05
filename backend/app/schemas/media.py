"""Media upload request and response schemas."""

from datetime import datetime
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field


class MediaResponse(BaseModel):
    """Public metadata for an uploaded audio or video file (excludes internal paths)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID = Field(description="Unique media record identifier.")
    original_filename: str = Field(description="Sanitized original filename.")
    media_type: Literal["audio", "video"] = Field(description="Detected media category.")
    mime_type: str = Field(description="Validated MIME type.")
    file_size: int = Field(description="Uploaded file size in bytes.")
    file_extension: str = Field(description="Normalized lowercase file extension.")
    sha256_checksum: str | None = Field(description="SHA-256 hex checksum of stored file.")
    upload_status: str = Field(description="Current upload lifecycle status.")
    created_at: datetime = Field(description="UTC timestamp when upload completed.")


class MediaDeleteResponse(BaseModel):
    """Confirmation payload returned when a media file is deleted."""

    id: uuid.UUID
    message: str
