"""Song metadata ORM model."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import Index, String, Text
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
