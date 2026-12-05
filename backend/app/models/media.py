"""Uploaded media file ORM model."""

from __future__ import annotations

from typing import TYPE_CHECKING
import uuid

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, CreatedAtMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.user import User


class MediaFile(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Tracks validated audio and video files uploaded by authenticated users."""

    __tablename__ = "media_files"
    __table_args__ = (
        CheckConstraint("media_type IN ('audio', 'video')", name="valid_media_type"),
        CheckConstraint("file_size > 0", name="positive_file_size"),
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

    user: Mapped["User"] = relationship(back_populates="media_files")
