"""Song metadata ORM model."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import DateTime, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, CreatedAtMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.favorite import Favorite
    from app.models.recognition import RecognitionMatch


class Song(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Canonical track metadata returned by music recognition providers."""

    __tablename__ = "songs"
    __table_args__ = (Index("ix_songs_title_artist", "title", "artist"),)

    title: Mapped[str] = mapped_column(String(500), nullable=False, index=True)
    artist: Mapped[str] = mapped_column(String(500), nullable=False, index=True)
    album: Mapped[str | None] = mapped_column(String(500), nullable=True)
    release_date: Mapped[str | None] = mapped_column(String(32), nullable=True)
    label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    isrc: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    artwork_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    spotify_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    youtube_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    apple_music_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    song_link: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    artists: Mapped[list[str] | None] = mapped_column(ARRAY(String(255)), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    metadata_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metadata_enriched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    original_provider_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    enrichment_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    recognition_matches: Mapped[list["RecognitionMatch"]] = relationship(
        back_populates="song",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    favorites: Mapped[list["Favorite"]] = relationship(
        back_populates="song",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
