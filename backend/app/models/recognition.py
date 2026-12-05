"""Recognition request and matched song segment ORM models."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import (
    Base,
    CreatedAtMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)

if TYPE_CHECKING:
    from app.models.job import Job
    from app.models.media import MediaFile
    from app.models.song import Song
    from app.models.user import User


class Recognition(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Represents a media recognition request from an upload or URL."""

    __tablename__ = "recognitions"
    __table_args__ = (
        CheckConstraint("input_type IN ('upload', 'url')", name="valid_input_type"),
        CheckConstraint(
            "status IN ('pending', 'processing', 'matched', 'no_match', 'failed')",
            name="valid_recognition_status",
        ),
        CheckConstraint(
            "duration IS NULL OR duration >= 0",
            name="non_negative_duration",
        ),
        Index("ix_recognitions_user_created", "user_id", "created_at"),
    )

    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    media_file_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("media_files.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    input_type: Mapped[str] = mapped_column(String(32), nullable=False)
    platform: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    original_filename: Mapped[str | None] = mapped_column(String(512), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32),
        default="pending",
        server_default=text("'pending'"),
        nullable=False,
        index=True,
    )
    provider: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    duration: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_segments: Mapped[int | None] = mapped_column(Integer, nullable=True)
    processed_segments: Mapped[int | None] = mapped_column(Integer, nullable=True)
    failed_segments: Mapped[int | None] = mapped_column(Integer, nullable=True)
    skipped_segments: Mapped[int | None] = mapped_column(Integer, nullable=True)
    analysis_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    recognized_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    user: Mapped["User | None"] = relationship(back_populates="recognitions")
    media_file: Mapped["MediaFile | None"] = relationship(back_populates="recognitions")
    matches: Mapped[list["RecognitionMatch"]] = relationship(
        back_populates="recognition",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="RecognitionMatch.start_time",
    )
    jobs: Mapped[list["Job"]] = relationship(
        back_populates="recognition",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class RecognitionMatch(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Represents a song matched within a specific timestamp range of a recognition."""

    __tablename__ = "recognition_matches"
    __table_args__ = (
        CheckConstraint("start_time >= 0", name="non_negative_start_time"),
        CheckConstraint(
            "end_time IS NULL OR end_time >= start_time",
            name="valid_time_range",
        ),
        CheckConstraint(
            "confidence IS NULL OR confidence >= 0",
            name="non_negative_confidence",
        ),
        Index(
            "ix_recognition_matches_recognition_start",
            "recognition_id",
            "start_time",
        ),
    )

    recognition_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("recognitions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    song_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("songs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    start_time: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float | None] = mapped_column(Float, nullable=True)
    segment_start_time: Mapped[float | None] = mapped_column(Float, nullable=True)
    segment_end_time: Mapped[float | None] = mapped_column(Float, nullable=True)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_track_id: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        index=True,
    )
    timecode: Mapped[str | None] = mapped_column(String(32), nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    external_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    recognition: Mapped["Recognition"] = relationship(back_populates="matches")
    song: Mapped["Song"] = relationship(back_populates="recognition_matches")
