"""Audio classification analysis, segment metadata, and embedding ORM models."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import (
    Boolean,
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
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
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
    from app.models.user import User


class AudioAnalysis(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Represents a segment-level ML classification and embedding extraction run for a MediaFile."""

    __tablename__ = "audio_analyses"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'processing', 'completed', 'failed')",
            name="valid_audio_analysis_status",
        ),
        CheckConstraint(
            "embedding_dimension IS NULL OR embedding_dimension > 0",
            name="positive_embedding_dimension",
        ),
        Index("ix_audio_analyses_user_created", "user_id", "created_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    media_file_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("media_files.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("jobs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(32),
        default="pending",
        server_default=text("'pending'"),
        nullable=False,
        index=True,
    )
    classifier_model_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    classifier_model_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embedding_model_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embedding_model_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embedding_dimension: Mapped[int | None] = mapped_column(Integer, nullable=True)
    device_used: Mapped[str | None] = mapped_column(String(32), nullable=True)
    confidence_supported: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_segments: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    music_segments: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    speech_segments: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    mixed_segments: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    silence_segments: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    recognition_recommended_segments: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    analyzed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    user: Mapped["User"] = relationship(back_populates="audio_analyses")
    media_file: Mapped["MediaFile"] = relationship(back_populates="audio_analyses")
    job: Mapped["Job | None"] = relationship()
    segments: Mapped[list["AudioSegmentAnalysis"]] = relationship(
        back_populates="analysis",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="AudioSegmentAnalysis.segment_index",
    )


class AudioSegmentAnalysis(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Segment-level classification prediction and acoustic summary for an AudioAnalysis."""

    __tablename__ = "audio_segments"
    __table_args__ = (
        CheckConstraint("segment_index >= 0", name="non_negative_segment_index"),
        CheckConstraint("start_time >= 0", name="non_negative_segment_start_time"),
        CheckConstraint("end_time >= start_time", name="valid_segment_time_range"),
        CheckConstraint(
            "label IN ('music', 'speech', 'mixed', 'silence')",
            name="valid_segment_label",
        ),
        Index("ix_audio_segments_analysis_index", "analysis_id", "segment_index"),
    )

    analysis_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("audio_analyses.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    segment_index: Mapped[int] = mapped_column(Integer, nullable=False)
    start_time: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float] = mapped_column(Float, nullable=False)
    duration_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    label: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    music_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    speech_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    rms_dbfs: Mapped[float | None] = mapped_column(Float, nullable=True)
    recognition_recommended: Mapped[bool] = mapped_column(Boolean, nullable=False)

    analysis: Mapped["AudioAnalysis"] = relationship(back_populates="segments")
    embedding: Mapped["AudioEmbedding | None"] = relationship(
        back_populates="segment",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class AudioEmbedding(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Normalized fixed-dimensional embedding vector stored per analyzed segment."""

    __tablename__ = "audio_embeddings"
    __table_args__ = (
        CheckConstraint("dimension > 0", name="positive_vector_dimension"),
        Index(
            "ix_audio_embeddings_user_model",
            "user_id",
            "model_name",
            "model_version",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    media_file_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("media_files.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    analysis_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("audio_analyses.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    segment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("audio_segments.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
        index=True,
    )
    segment_index: Mapped[int] = mapped_column(Integer, nullable=False)
    start_time: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float] = mapped_column(Float, nullable=False)
    model_name: Mapped[str] = mapped_column(String(64), nullable=False)
    model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    dimension: Mapped[int] = mapped_column(Integer, nullable=False)
    normalized: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )
    vector: Mapped[list[float]] = mapped_column(ARRAY(Float), nullable=False)

    segment: Mapped["AudioSegmentAnalysis"] = relationship(back_populates="embedding")
