"""Media upload and audio processing request/response schemas."""

from datetime import datetime
from typing import Any, Literal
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
    upload_status: str = Field(description="Current upload/processing status.")
    duration_seconds: float | None = Field(default=None, description="Media duration in seconds.")
    sample_rate: int | None = Field(default=None, description="Normalized audio sample rate (Hz).")
    channels: int | None = Field(default=None, description="Normalized audio channel count.")
    audio_codec: str | None = Field(default=None, description="Normalized audio codec.")
    processed_file_size: int | None = Field(default=None, description="Normalized WAV size in bytes.")
    processing_error_code: str | None = Field(default=None, description="Last processing error code if failed.")
    processed_at: datetime | None = Field(default=None, description="UTC timestamp when processing finished.")
    preprocessed_file_size: int | None = Field(default=None, description="DSP-preprocessed WAV size in bytes.")
    trim_offset_seconds: float | None = Field(default=None, description="Leading silence trimmed in seconds for timeline alignment.")
    preprocessing_metadata: dict[str, Any] | None = Field(default=None, description="Audio preprocessing loudness and noise metrics.")
    created_at: datetime = Field(description="UTC timestamp when upload completed.")


class MediaProcessResponse(BaseModel):
    """Result metadata returned after extracting and normalizing media audio."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID = Field(description="Unique media record identifier.")
    original_filename: str = Field(description="Sanitized original filename.")
    media_type: Literal["audio", "video"] = Field(description="Source media category.")
    upload_status: str = Field(description="Updated processing status.")
    duration_seconds: float = Field(description="Verified audio duration in seconds.")
    sample_rate: int = Field(description="Output sample rate in Hz (default 16000).")
    channels: int = Field(description="Output channel count (default 1 = mono).")
    audio_codec: str = Field(description="Output audio codec (default pcm_s16le).")
    processed_file_size: int = Field(description="Output WAV file size in bytes.")
    processed_at: datetime = Field(description="UTC timestamp when processing finished.")
    reencoded: bool = Field(description="False when source already matched target WAV format.")


class MediaDeleteResponse(BaseModel):
    """Confirmation payload returned when a media file is deleted."""

    id: uuid.UUID
    message: str
