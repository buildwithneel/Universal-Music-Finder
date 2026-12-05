"""Authenticated music recognition endpoints."""

from typing import Annotated
import uuid

from fastapi import APIRouter, Query, status

from app.dependencies import (
    CurrentUserDep,
    DBSessionDep,
    RecognitionEngineDep,
    SettingsDep,
    StorageDep,
)
from app.schemas.recognition import RecognitionListResponse, RecognitionResponse
from app.services import recognition_service

router = APIRouter(prefix="/recognitions", tags=["Recognition"])


@router.post(
    "/{media_id}",
    response_model=RecognitionResponse,
    status_code=status.HTTP_201_CREATED,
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
    summary="Get recognition result",
    description="Retrieve a recognition result and matched songs owned by the current user.",
)
def get_recognition(
    recognition_id: uuid.UUID,
    current_user: CurrentUserDep,
    db: DBSessionDep,
) -> RecognitionResponse:
    """Return a single recognition record owned by the authenticated user."""
    recognition = recognition_service.get_user_recognition(
        db=db,
        user=current_user,
        recognition_id=recognition_id,
    )
    return RecognitionResponse.model_validate(recognition)


@router.get(
    "",
    response_model=RecognitionListResponse,
    status_code=status.HTTP_200_OK,
    summary="List recognition history",
    description="List paginated music recognition history for the authenticated user.",
)
def list_recognitions(
    current_user: CurrentUserDep,
    db: DBSessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RecognitionListResponse:
    """Return paginated recognition history for the current user."""
    items, total = recognition_service.list_user_recognitions(
        db=db,
        user=current_user,
        limit=limit,
        offset=offset,
    )
    return RecognitionListResponse(
        items=[RecognitionResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )
