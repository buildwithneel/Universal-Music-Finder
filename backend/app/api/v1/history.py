"""Authenticated recognition history endpoints with filtering, search, sorting, and caching."""

from datetime import date
from typing import Annotated, Literal
import uuid

from fastapi import APIRouter, Query, status

from app.core.cache import AppCache, get_app_cache
from app.core.rate_limit import rate_limit_dependency
from app.dependencies import CurrentUserDep, DBSessionDep, SettingsDep
from app.schemas.recognition import (
    RecognitionDeleteResponse,
    RecognitionListResponse,
    RecognitionResponse,
)
from app.services import history_service, recognition_service

router = APIRouter(prefix="/history", tags=["Recognition History"])


@router.get(
    "",
    response_model=RecognitionListResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[rate_limit_dependency("default_api")],
    summary="List recognition history",
    description=(
        "Return paginated recognition history for the authenticated user with support "
        "for newest/oldest sorting, status filtering, song/artist search, and date range filters."
    ),
)
def get_history(
    current_user: CurrentUserDep,
    db: DBSessionDep,
    settings: SettingsDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    sort_order: Annotated[Literal["newest", "oldest"], Query()] = "newest",
    recognition_status: Annotated[
        Literal["pending", "processing", "matched", "no_match", "failed"] | None,
        Query(alias="status"),
    ] = None,
    search: Annotated[str | None, Query(max_length=200)] = None,
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
) -> RecognitionListResponse:
    """List paginated, filtered recognition history owned by the authenticated user."""
    return history_service.list_recognition_history(
        db=db,
        user=current_user,
        settings=settings,
        limit=limit,
        offset=offset,
        sort_order=sort_order,
        status_filter=recognition_status,
        search=search,
        date_from=date_from,
        date_to=date_to,
    )


@router.get(
    "/{recognition_id}",
    response_model=RecognitionResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[rate_limit_dependency("default_api")],
    summary="Get recognition history entry",
    description="Retrieve a single owned recognition result with matched songs and timestamps.",
)
def get_history_entry(
    recognition_id: uuid.UUID,
    current_user: CurrentUserDep,
    db: DBSessionDep,
    settings: SettingsDep,
) -> RecognitionResponse:
    """Return one owned recognition record using user-scoped Redis cache."""
    cache = get_app_cache(settings)
    key = AppCache.user_recognition_key(settings.cache_key_prefix, current_user.id, recognition_id)
    cached = cache.get_json(key)
    if cached is not None:
        return RecognitionResponse.model_validate(cached)

    rec = recognition_service.get_user_recognition(
        db=db,
        user=current_user,
        recognition_id=recognition_id,
    )
    payload = RecognitionResponse.model_validate(rec)
    cache.set_json(
        key,
        payload.model_dump(mode="json"),
        ttl_seconds=settings.cache_recognition_ttl_seconds,
    )
    return payload


@router.delete(
    "/{recognition_id}",
    response_model=RecognitionDeleteResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[rate_limit_dependency("default_api")],
    summary="Delete recognition history entry",
    description="Delete an owned recognition history record and invalidate cached history entries.",
)
def delete_history_entry(
    recognition_id: uuid.UUID,
    current_user: CurrentUserDep,
    db: DBSessionDep,
    settings: SettingsDep,
) -> RecognitionDeleteResponse:
    """Delete an owned recognition record."""
    deleted_id = history_service.delete_user_recognition(
        db=db,
        user=current_user,
        recognition_id=recognition_id,
        settings=settings,
    )
    return RecognitionDeleteResponse(
        id=deleted_id,
        message="Recognition history entry deleted successfully",
    )
