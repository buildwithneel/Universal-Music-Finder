"""Authenticated song metadata retrieval, caching, and enrichment endpoints."""

import uuid

from fastapi import APIRouter, Query, status

from app.core.cache import AppCache, get_app_cache
from app.core.rate_limit import rate_limit_dependency
from app.dependencies import CurrentUserDep, DBSessionDep, SettingsDep
from app.schemas.song import SongResponse
from app.services import metadata_service

router = APIRouter(prefix="/songs", tags=["Songs & Metadata"])


@router.get(
    "/{song_id}",
    response_model=SongResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[rate_limit_dependency("default_api")],
    summary="Get canonical song metadata",
    description="Retrieve canonical and enriched track metadata for a stored song (cached).",
)
def get_song(
    song_id: uuid.UUID,
    current_user: CurrentUserDep,
    db: DBSessionDep,
    settings: SettingsDep,
) -> SongResponse:
    """Return canonical Song metadata using Redis/memory cache."""
    _ = current_user
    cache = get_app_cache(settings)
    key = AppCache.song_key(settings.cache_key_prefix, song_id)
    cached = cache.get_json(key)
    if cached is not None:
        return SongResponse.model_validate(cached)

    song = metadata_service.get_song_by_id(db=db, song_id=song_id)
    payload = SongResponse.model_validate(song)
    cache.set_json(
        key,
        payload.model_dump(mode="json"),
        ttl_seconds=settings.cache_song_ttl_seconds,
    )
    return payload


@router.post(
    "/{song_id}/enrich",
    response_model=SongResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[rate_limit_dependency("expensive_analysis")],
    summary="Enrich song metadata from configured catalog providers",
    description=(
        "Query MusicBrainz, Spotify Web API, and Apple Music/iTunes metadata providers "
        "(preferring ISRC when available and normalized title/artist otherwise) and safely "
        "merge reliable missing metadata without overwriting verified recognition fields."
    ),
)
def enrich_song_metadata(
    song_id: uuid.UUID,
    current_user: CurrentUserDep,
    db: DBSessionDep,
    settings: SettingsDep,
    force_refresh: bool = Query(
        default=False,
        description="Bypass metadata cache and query configured providers directly.",
    ),
) -> SongResponse:
    """Synchronously enrich or refresh canonical metadata for an existing Song and invalidate cache."""
    _ = current_user
    service = metadata_service.MetadataEnrichmentService(settings=settings)
    song, _, _ = service.enrich_song(db=db, song_id=song_id, force_refresh=force_refresh)
    return SongResponse.model_validate(song)
