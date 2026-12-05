"""Authenticated endpoints for AI/ML audio classification, embeddings, and similarity search."""

from typing import Annotated
import uuid

from fastapi import APIRouter, Body, status

from app.core.rate_limit import rate_limit_dependency
from app.dependencies import CurrentUserDep, DBSessionDep, SettingsDep, StorageDep
from app.schemas.audio_analysis import (
    AudioAnalysisRequest,
    AudioAnalysisResponse,
    AudioSimilaritySearchRequest,
    AudioSimilaritySearchResponse,
)
from app.services import audio_analysis_service

router = APIRouter(prefix="/audio-analysis", tags=["Audio Analysis & Embeddings"])


@router.post(
    "/search",
    response_model=AudioSimilaritySearchResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[rate_limit_dependency("expensive_analysis")],
    summary="Search similar audio segments",
    description=(
        "Search owned stored audio segment embeddings using cosine similarity. "
        "Similarity scores measure acoustic resemblance and do not establish song identity."
    ),
)
def search_audio_embeddings(
    payload: AudioSimilaritySearchRequest,
    current_user: CurrentUserDep,
    db: DBSessionDep,
    settings: SettingsDep,
) -> AudioSimilaritySearchResponse:
    """Rank owned stored audio segments by cosine similarity against a query vector or source."""
    return audio_analysis_service.search_similar_audio_segments(
        db=db,
        user=current_user,
        payload=payload,
        settings=settings,
    )


@router.post(
    "/{media_id}",
    response_model=AudioAnalysisResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[rate_limit_dependency("expensive_analysis")],
    summary="Classify music/speech segments and extract audio embeddings",
    description=(
        "Analyze an owned processed media file into timestamped segments labeled as "
        "`music`, `speech`, `mixed`, or `silence`, optionally storing L2-normalized audio embeddings."
    ),
)
def analyze_media_audio(
    media_id: uuid.UUID,
    current_user: CurrentUserDep,
    db: DBSessionDep,
    settings: SettingsDep,
    storage: StorageDep,
    payload: Annotated[AudioAnalysisRequest | None, Body()] = None,
) -> AudioAnalysisResponse:
    """Run ML music/speech classification and embedding extraction for an owned MediaFile."""
    analysis = audio_analysis_service.analyze_media_file(
        db=db,
        user=current_user,
        media_id=media_id,
        settings=settings,
        storage=storage,
        request=payload,
    )
    return AudioAnalysisResponse.model_validate(analysis)


@router.get(
    "/{analysis_id}",
    response_model=AudioAnalysisResponse,
    status_code=status.HTTP_200_OK,
    summary="Get audio analysis result",
    description="Retrieve segment-level classifications and embedding metadata for an owned analysis.",
)
def get_audio_analysis(
    analysis_id: uuid.UUID,
    current_user: CurrentUserDep,
    db: DBSessionDep,
) -> AudioAnalysisResponse:
    """Return segment classification and embedding metadata for an owned AudioAnalysis."""
    analysis = audio_analysis_service.get_user_audio_analysis(
        db=db,
        user=current_user,
        analysis_id=analysis_id,
    )
    return AudioAnalysisResponse.model_validate(analysis)
