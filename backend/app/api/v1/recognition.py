"""Authenticated music recognition endpoints."""

from datetime import date
from typing import Annotated, Literal
import uuid

from fastapi import APIRouter, Query, status

from app.core.cache import AppCache, get_app_cache
from app.core.rate_limit import rate_limit_dependency
from app.dependencies import (
    CurrentUserDep,
    DBSessionDep,
    RecognitionEngineDep,
    SettingsDep,
    StorageDep,
)
from app.schemas.recognition import RecognitionListResponse, RecognitionResponse
from app.services import history_service, recognition_service

router = APIRouter(prefix="/recognitions", tags=["Recognition"])


@router.post(
    "/{media_id}",
    response_model=RecognitionResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[rate_limit_dependency("recognition")],
    summary="Recognize music in processed media",
    description=(
        "Identify music from an owned, processed audio/video upload using the configured "
        "primary recognition provider (with optional fallback) and store the result."
    ),
)
def recognize_media(
    media_id: uuid.UUID,
    current_user: CurrentUserDep,
    db: DBSessionDep,
    settings: SettingsDep,
    storage: StorageDep,
    engine: RecognitionEngineDep,
) -> RecognitionResponse:
    """Run music recognition on an owned processed media file."""
    recognition = recognition_service.recognize_media_file(
        db=db,
        user=current_user,
        media_id=media_id,
        settings=settings,
        storage=storage,
        engine=engine,
    )
    return RecognitionResponse.model_validate(recognition)


@router.get(
    "/{recognition_id}",
    response_model=RecognitionResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[rate_limit_dependency("default_api")],
    summary="Get recognition result",
    description="Retrieve a recognition result and matched songs owned by the current user.",
)
def get_recognition(
    recognition_id: uuid.UUID,
    current_user: CurrentUserDep,
    db: DBSessionDep,
    settings: SettingsDep,
) -> RecognitionResponse:
    """Return a single recognition record owned by the authenticated user."""
    cache = get_app_cache(settings)
    key = AppCache.user_recognition_key(settings.cache_key_prefix, current_user.id, recognition_id)
    cached = cache.get_json(key)
    if cached is not None:
        return RecognitionResponse.model_validate(cached)

    recognition = recognition_service.get_user_recognition(
        db=db,
        user=current_user,
        recognition_id=recognition_id,
    )
    payload = RecognitionResponse.model_validate(recognition)
    cache.set_json(
        key,
        payload.model_dump(mode="json"),
        ttl_seconds=settings.cache_recognition_ttl_seconds,
    )
    return payload


@router.get(
    "",
    response_model=RecognitionListResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[rate_limit_dependency("default_api")],
    summary="List recognition history",
    description="List paginated music recognition history for the authenticated user.",
)
def list_recognitions(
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
    """Return paginated and filtered recognition history for the current user."""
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
