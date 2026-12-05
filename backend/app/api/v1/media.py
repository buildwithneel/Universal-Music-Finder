"""Authenticated media upload, metadata retrieval, and deletion routes."""

from typing import Annotated
import uuid

from fastapi import APIRouter, File, UploadFile, status

from app.core.rate_limit import rate_limit_dependency
from app.dependencies import CurrentUserDep, DBSessionDep, SettingsDep, StorageDep
from app.schemas.media import MediaDeleteResponse, MediaProcessResponse, MediaResponse
from app.services import audio_service, media_service

router = APIRouter(prefix="/media", tags=["Media"])

_UPLOAD_DESCRIPTION = (
    "Upload an audio or video file using `multipart/form-data` (`file` field) "
    "with a Bearer access token.\n\n"
    "**Supported Audio Formats:** `.mp3`, `.wav`, `.m4a`, `.aac`, `.flac`, `.ogg`\n\n"
    "**Supported Video Formats:** `.mp4`, `.mov`, `.mkv`, `.webm`\n\n"
    "**Maximum Upload Size:** Configurable via `MAX_UPLOAD_SIZE_MB` (default: 100 MB)."
)


@router.post(
    "/upload",
    response_model=MediaResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[rate_limit_dependency("media_upload")],
    summary="Upload an audio or video file",
    description=_UPLOAD_DESCRIPTION,
)
async def upload_media(
    file: Annotated[
        UploadFile,
        File(description="Audio or video file to validate and store."),
    ],
    current_user: CurrentUserDep,
    db: DBSessionDep,
    settings: SettingsDep,
    storage: StorageDep,
) -> MediaResponse:
    """Validate, store, and track an uploaded media file for the authenticated user."""
    media = await media_service.upload_media_file(
        db=db,
        user=current_user,
        upload_file=file,
        settings=settings,
        storage=storage,
    )
    return MediaResponse.model_validate(media)


@router.post(
    "/{media_id}/process",
    response_model=MediaProcessResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[rate_limit_dependency("expensive_analysis")],
    summary="Extract and normalize media audio",
    description=(
        "Inspect an owned uploaded audio or video file with FFprobe, extract its audio "
        "stream, and normalize it to 16,000 Hz mono signed 16-bit PCM WAV."
    ),
)
def process_media(
    media_id: uuid.UUID,
    current_user: CurrentUserDep,
    db: DBSessionDep,
    settings: SettingsDep,
    storage: StorageDep,
) -> MediaProcessResponse:
    """Run FFmpeg audio extraction/normalization on an owned uploaded media file."""
    media, reencoded = audio_service.process_user_media_file(
        db=db,
        user=current_user,
        media_id=media_id,
        settings=settings,
        storage=storage,
    )
    return MediaProcessResponse(
        id=media.id,
        original_filename=media.original_filename,
        media_type=media.media_type,
        upload_status=media.upload_status,
        duration_seconds=media.duration_seconds,
        sample_rate=media.sample_rate,
        channels=media.channels,
        audio_codec=media.audio_codec,
        processed_file_size=media.processed_file_size,
        processed_at=media.processed_at,
        reencoded=reencoded,
    )


@router.get(
    "/{media_id}",
    response_model=MediaResponse,
    status_code=status.HTTP_200_OK,
    summary="Get uploaded media metadata",
    description="Retrieve metadata for a media upload owned by the authenticated user.",
)
def get_media(
    media_id: uuid.UUID,
    current_user: CurrentUserDep,
    db: DBSessionDep,
) -> MediaResponse:
    """Return safe metadata for an owned uploaded media file."""
    media = media_service.get_user_media_file(
        db=db,
        user=current_user,
        media_id=media_id,
    )
    return MediaResponse.model_validate(media)


@router.delete(
    "/{media_id}",
    response_model=MediaDeleteResponse,
    status_code=status.HTTP_200_OK,
    summary="Delete an uploaded media file",
    description="Delete an owned media record and remove its stored file.",
)
def delete_media(
    media_id: uuid.UUID,
    current_user: CurrentUserDep,
    db: DBSessionDep,
    storage: StorageDep,
) -> MediaDeleteResponse:
    """Delete an owned media record and clean up its stored file."""
    deleted_id = media_service.delete_user_media_file(
        db=db,
        user=current_user,
        media_id=media_id,
        storage=storage,
    )
    return MediaDeleteResponse(
        id=deleted_id,
        message="Media file deleted successfully",
    )
