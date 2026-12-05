"""Authenticated user Favorites CRUD endpoints."""

from typing import Annotated, Literal
import uuid

from fastapi import APIRouter, Query, status

from app.core.rate_limit import rate_limit_dependency
from app.dependencies import CurrentUserDep, DBSessionDep, SettingsDep
from app.schemas.favorite import (
    FavoriteCreateRequest,
    FavoriteDeleteResponse,
    FavoriteListResponse,
    FavoriteResponse,
)
from app.services import history_service

router = APIRouter(prefix="/favorites", tags=["Favorites"])


@router.post(
    "",
    response_model=FavoriteResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[rate_limit_dependency("default_api")],
    summary="Favorite a recognized or catalog song",
    description=(
        "Add a song to the authenticated user's favorites. Validates song and optional "
        "owned recognition references and prevents duplicate favorites per user."
    ),
)
def add_favorite(
    payload: FavoriteCreateRequest,
    current_user: CurrentUserDep,
    db: DBSessionDep,
    settings: SettingsDep,
) -> FavoriteResponse:
    """Create a user-owned Favorite entry."""
    fav = history_service.create_user_favorite(
        db=db,
        user=current_user,
        payload=payload,
        settings=settings,
    )
    return history_service.serialize_favorite(fav)


@router.get(
    "",
    response_model=FavoriteListResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[rate_limit_dependency("default_api")],
    summary="List favorite songs",
    description="List paginated favorited songs owned by the authenticated user.",
)
def list_favorites(
    current_user: CurrentUserDep,
    db: DBSessionDep,
    settings: SettingsDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    sort_order: Annotated[Literal["newest", "oldest"], Query()] = "newest",
) -> FavoriteListResponse:
    """Return paginated and sorted favorites for the authenticated user."""
    return history_service.list_user_favorites(
        db=db,
        user=current_user,
        settings=settings,
        limit=limit,
        offset=offset,
        sort_order=sort_order,
    )


@router.delete(
    "/{favorite_id}",
    response_model=FavoriteDeleteResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[rate_limit_dependency("default_api")],
    summary="Remove a favorite song",
    description="Remove an owned favorite record by ID.",
)
def delete_favorite(
    favorite_id: uuid.UUID,
    current_user: CurrentUserDep,
    db: DBSessionDep,
    settings: SettingsDep,
) -> FavoriteDeleteResponse:
    """Delete an owned favorite entry."""
    deleted_id = history_service.delete_user_favorite(
        db=db,
        user=current_user,
        favorite_id=favorite_id,
        settings=settings,
    )
    return FavoriteDeleteResponse(
        id=deleted_id,
        message="Favorite removed successfully",
    )
