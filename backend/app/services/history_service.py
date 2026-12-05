"""Database-backed recognition history, favorites CRUD, and user-scoped Redis caching."""

from datetime import date, datetime, time, timedelta, timezone
import math
from typing import Any, Literal
import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.config import Settings
from app.core.cache import AppCache, get_app_cache
from app.core.exceptions import (
    ConflictException,
    ForbiddenException,
    NotFoundException,
)
from app.core.logging import get_logger
from app.models.favorite import Favorite
from app.models.recognition import Recognition, RecognitionMatch
from app.models.song import Song
from app.models.user import User
from app.schemas.favorite import (
    FavoriteCreateRequest,
    FavoriteListResponse,
    FavoriteResponse,
)
from app.schemas.recognition import RecognitionListResponse, RecognitionResponse

logger = get_logger("services.history")


def compute_pagination_meta(*, total: int, limit: int, offset: int) -> tuple[int, int, bool]:
    """Compute 1-indexed page, total_pages, and has_more flags."""
    if limit <= 0:
        return 1, 0, False
    total_pages = int(math.ceil(total / float(limit))) if total > 0 else 0
    page = (offset // limit) + 1
    has_more = (offset + limit) < total
    return page, total_pages, has_more


def _escape_like_pattern(raw: str) -> str:
    return raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _normalize_date_bound(value: date | datetime, *, end_of_day: bool) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    boundary_time = time(23, 59, 59, 999999) if end_of_day else time(0, 0, 0, 0)
    return datetime.combine(value, boundary_time, tzinfo=timezone.utc)


def list_recognition_history(
    *,
    db: Session,
    user: User,
    settings: Settings,
    limit: int = 20,
    offset: int = 0,
    sort_order: Literal["newest", "oldest"] = "newest",
    status_filter: str | None = None,
    search: str | None = None,
    date_from: date | datetime | None = None,
    date_to: date | datetime | None = None,
) -> RecognitionListResponse:
    """List paginated, filtered, and sorted recognition history strictly for `user`."""
    cache = get_app_cache(settings)
    ver_key = AppCache.user_history_version_key(settings.cache_key_prefix, user.id)
    ver = cache.get_version(ver_key)
    query_sig = AppCache.hash_params(
        {
            "limit": limit,
            "offset": offset,
            "sort_order": sort_order,
            "status": status_filter,
            "search": search.strip().lower() if search else None,
            "date_from": date_from,
            "date_to": date_to,
        }
    )
    cache_key = f"{settings.cache_key_prefix}:user:{user.id}:history:v{ver}:{query_sig}"
    cached = cache.get_json(cache_key)
    if cached is not None:
        return RecognitionListResponse.model_validate(cached)

    filters: list[Any] = [Recognition.user_id == user.id]
    if status_filter:
        filters.append(Recognition.status == status_filter.strip().lower())

    timestamp_expr = func.coalesce(Recognition.recognized_at, Recognition.created_at)
    if date_from is not None:
        filters.append(timestamp_expr >= _normalize_date_bound(date_from, end_of_day=False))
    if date_to is not None:
        filters.append(timestamp_expr <= _normalize_date_bound(date_to, end_of_day=True))

    if search and search.strip():
        escaped = f"%{_escape_like_pattern(search.strip())}%"
        song_match_filter = Recognition.matches.any(
            RecognitionMatch.song.has(
                or_(
                    Song.title.ilike(escaped, escape="\\"),
                    Song.artist.ilike(escaped, escape="\\"),
                )
            )
        )
        filters.append(song_match_filter)

    total = int(db.scalar(select(func.count(Recognition.id)).where(*filters)) or 0)
    order_clause = (
        Recognition.created_at.asc() if sort_order == "oldest" else Recognition.created_at.desc()
    )

    stmt = (
        select(Recognition)
        .options(selectinload(Recognition.matches).selectinload(RecognitionMatch.song))
        .where(*filters)
        .order_by(order_clause)
        .offset(offset)
        .limit(limit)
    )
    rows = list(db.scalars(stmt).all())
    page, total_pages, has_more = compute_pagination_meta(total=total, limit=limit, offset=offset)
    response = RecognitionListResponse(
        items=[RecognitionResponse.model_validate(item) for item in rows],
        total=total,
        limit=limit,
        offset=offset,
        page=page,
        total_pages=total_pages,
        has_more=has_more,
    )
    cache.set_json(
        cache_key,
        response.model_dump(mode="json"),
        ttl_seconds=settings.cache_history_ttl_seconds,
    )
    return response


def invalidate_user_history_cache(*, user_id: uuid.UUID, settings: Settings, recognition_id: uuid.UUID | None = None) -> None:
    """Invalidate user-scoped recognition detail and paginated history caches."""
    cache = get_app_cache(settings)
    if recognition_id is not None:
        cache.delete(AppCache.user_recognition_key(settings.cache_key_prefix, user_id, recognition_id))
    cache.bump_version(AppCache.user_history_version_key(settings.cache_key_prefix, user_id))


def delete_user_recognition(
    *,
    db: Session,
    user: User,
    recognition_id: uuid.UUID,
    settings: Settings,
) -> uuid.UUID:
    """Delete an owned Recognition entry and invalidate user history caches."""
    rec = db.scalar(select(Recognition).where(Recognition.id == recognition_id))
    if rec is None:
        raise NotFoundException(
            message="Recognition record not found",
            error_code="RECOGNITION_NOT_FOUND",
        )
    if rec.user_id != user.id:
        raise ForbiddenException(
            message="You do not have permission to delete this recognition result",
            error_code="RECOGNITION_ACCESS_DENIED",
        )
    db.delete(rec)
    db.commit()
    invalidate_user_history_cache(
        user_id=user.id,
        settings=settings,
        recognition_id=recognition_id,
    )
    logger.info("Deleted recognition id=%s user_id=%s", recognition_id, user.id)
    return recognition_id


def _build_song_snapshot(song: Song) -> dict[str, Any]:
    return {
        "title": song.title,
        "artist": song.artist,
        "album": song.album,
        "release_date": song.release_date,
        "isrc": song.isrc,
    }


def serialize_favorite(fav: Favorite) -> FavoriteResponse:
    """Serialize Favorite handling deleted/unavailable songs gracefully."""
    return FavoriteResponse(
        id=fav.id,
        song_id=fav.song_id,
        recognition_id=fav.recognition_id,
        notes=fav.notes,
        song_available=fav.song is not None,
        song=fav.song,  # validated by Pydantic SongResponse when present
        song_snapshot=fav.song_snapshot,
        created_at=fav.created_at,
    )


def create_user_favorite(
    *,
    db: Session,
    user: User,
    payload: FavoriteCreateRequest,
    settings: Settings,
) -> Favorite:
    """Validate song/recognition references, enforce uniqueness, and store Favorite."""
    song = db.scalar(select(Song).where(Song.id == payload.song_id))
    if song is None:
        raise NotFoundException(
            message="Referenced song not found",
            error_code="SONG_NOT_FOUND",
        )

    if payload.recognition_id is not None:
        rec = db.scalar(select(Recognition).where(Recognition.id == payload.recognition_id))
        if rec is None:
            raise NotFoundException(
                message="Referenced recognition record not found",
                error_code="RECOGNITION_NOT_FOUND",
            )
        if rec.user_id != user.id:
            raise ForbiddenException(
                message="You do not have permission to reference this recognition record",
                error_code="RECOGNITION_ACCESS_DENIED",
            )

    existing = db.scalar(
        select(Favorite).where(
            Favorite.user_id == user.id,
            Favorite.song_id == song.id,
        )
    )
    if existing is not None:
        raise ConflictException(
            message="Song is already in favorites",
            error_code="FAVORITE_ALREADY_EXISTS",
        )

    fav = Favorite(
        user_id=user.id,
        song_id=song.id,
        recognition_id=payload.recognition_id,
        notes=payload.notes.strip() if payload.notes and payload.notes.strip() else None,
        song_snapshot=_build_song_snapshot(song),
    )
    db.add(fav)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictException(
            message="Song is already in favorites",
            error_code="FAVORITE_ALREADY_EXISTS",
        ) from exc

    db.refresh(fav)
    # Hydrate song relationship eagerly for response serialization
    hydrated = db.scalar(
        select(Favorite).options(selectinload(Favorite.song)).where(Favorite.id == fav.id)
    )
    cache = get_app_cache(settings)
    cache.bump_version(AppCache.user_favorites_version_key(settings.cache_key_prefix, user.id))
    return hydrated or fav


def list_user_favorites(
    *,
    db: Session,
    user: User,
    settings: Settings,
    limit: int = 20,
    offset: int = 0,
    sort_order: Literal["newest", "oldest"] = "newest",
) -> FavoriteListResponse:
    """List paginated favorites owned by the authenticated user without N+1 queries."""
    cache = get_app_cache(settings)
    ver_key = AppCache.user_favorites_version_key(settings.cache_key_prefix, user.id)
    ver = cache.get_version(ver_key)
    query_sig = AppCache.hash_params(
        {"limit": limit, "offset": offset, "sort_order": sort_order}
    )
    cache_key = f"{settings.cache_key_prefix}:user:{user.id}:favorites:v{ver}:{query_sig}"
    cached = cache.get_json(cache_key)
    if cached is not None:
        return FavoriteListResponse.model_validate(cached)

    total = int(
        db.scalar(select(func.count(Favorite.id)).where(Favorite.user_id == user.id)) or 0
    )
    order_clause = (
        Favorite.created_at.asc() if sort_order == "oldest" else Favorite.created_at.desc()
    )
    stmt = (
        select(Favorite)
        .options(selectinload(Favorite.song))
        .where(Favorite.user_id == user.id)
        .order_by(order_clause)
        .offset(offset)
        .limit(limit)
    )
    rows = list(db.scalars(stmt).all())
    page, total_pages, has_more = compute_pagination_meta(total=total, limit=limit, offset=offset)
    response = FavoriteListResponse(
        items=[serialize_favorite(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
        page=page,
        total_pages=total_pages,
        has_more=has_more,
    )
    cache.set_json(
        cache_key,
        response.model_dump(mode="json"),
        ttl_seconds=settings.cache_favorites_ttl_seconds,
    )
    return response


def delete_user_favorite(
    *,
    db: Session,
    user: User,
    favorite_id: uuid.UUID,
    settings: Settings,
) -> uuid.UUID:
    """Remove an owned favorite record and invalidate user favorites cache."""
    fav = db.scalar(select(Favorite).where(Favorite.id == favorite_id))
    if fav is None:
        raise NotFoundException(
            message="Favorite record not found",
            error_code="FAVORITE_NOT_FOUND",
        )
    if fav.user_id != user.id:
        raise ForbiddenException(
            message="You do not have permission to delete this favorite",
            error_code="FAVORITE_ACCESS_DENIED",
        )
    db.delete(fav)
    db.commit()
    cache = get_app_cache(settings)
    cache.bump_version(AppCache.user_favorites_version_key(settings.cache_key_prefix, user.id))
    return favorite_id
