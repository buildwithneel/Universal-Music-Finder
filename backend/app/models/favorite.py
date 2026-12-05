"""User favorite songs ORM model."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, CreatedAtMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.recognition import Recognition
    from app.models.song import Song
    from app.models.user import User


class Favorite(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Join model storing songs favorited by a user with optional recognition provenance."""

    __tablename__ = "favorites"
    __table_args__ = (
        UniqueConstraint("user_id", "song_id", name="uq_favorites_user_id_song_id"),
        Index("ix_favorites_user_created", "user_id", "created_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    song_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("songs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    recognition_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("recognitions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    song_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    user: Mapped["User"] = relationship(back_populates="favorites")
    song: Mapped["Song | None"] = relationship(back_populates="favorites")
    recognition: Mapped["Recognition | None"] = relationship()
