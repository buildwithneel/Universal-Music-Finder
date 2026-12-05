"""Uploaded and processed media file ORM model."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
import uuid

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.audio_analysis import AudioAnalysis
    from app.models.job import Job
    from app.models.recognition import Recognition
    from app.models.user import User


class MediaFile(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Tracks uploaded media files and their normalized audio processing metadata."""

    __tablename__ = "media_files"
    __table_args__ = (
        CheckConstraint("media_type IN ('audio', 'video')", name="valid_media_type"),
        CheckConstraint("file_size > 0", name="positive_file_size"),
        CheckConstraint(
            "upload_status IN ('uploaded', 'processing', 'processed', 'failed')",
            name="valid_upload_status",
        ),
        CheckConstraint(
            "processed_file_size IS NULL OR processed_file_size > 0",
            name="positive_processed_file_size",
        ),
        CheckConstraint(
            "duration_seconds IS NULL OR duration_seconds >= 0",
            name="non_negative_duration_seconds",
        ),
        CheckConstraint(
            "sample_rate IS NULL OR sample_rate > 0",
            name="positive_sample_rate",
        ),
        CheckConstraint(
            "channels IS NULL OR channels > 0",
            name="positive_channels",
        ),
        Index("ix_media_files_user_created", "user_id", "created_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), unique=True, nullable=False)
    media_type: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    file_extension: Mapped[str] = mapped_column(String(16), nullable=False)
    sha256_checksum: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        index=True,
    )
    upload_status: Mapped[str] = mapped_column(
        String(32),
        default="uploaded",
        server_default=text("'uploaded'"),
        nullable=False,
        index=True,
    )

    # Audio extraction / normalization output metadata
    processed_storage_key: Mapped[str | None] = mapped_column(
        String(512),
        unique=True,
        nullable=True,
    )
    processed_file_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    sample_rate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    channels: Mapped[int | None] = mapped_column(Integer, nullable=True)
    audio_codec: Mapped[str | None] = mapped_column(String(64), nullable=True)
    processing_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Advanced DSP audio preprocessing metadata (Step 9)
    preprocessed_storage_key: Mapped[str | None] = mapped_column(
        String(512),
        unique=True,
        nullable=True,
    )
    preprocessed_file_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    trim_offset_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    preprocessing_metadata: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    user: Mapped["User"] = relationship(back_populates="media_files")
    recognitions: Mapped[list["Recognition"]] = relationship(
        back_populates="media_file",
        passive_deletes=True,
    )
    jobs: Mapped[list["Job"]] = relationship(
        back_populates="media_file",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    audio_analyses: Mapped[list["AudioAnalysis"]] = relationship(
        back_populates="media_file",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
