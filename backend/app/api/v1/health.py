"""Health and deployment readiness endpoints for API v1."""

from datetime import datetime, timezone
import shutil
from typing import Any

from fastapi import APIRouter, status
from pydantic import BaseModel, Field
import redis
from redis.exceptions import RedisError
from sqlalchemy import text

from app.dependencies import DBSessionDep, SettingsDep

router = APIRouter(tags=["Health"])


class HealthResponse(BaseModel):
    """Liveness health check response payload."""

    status: str
    app_name: str
    version: str
    environment: str
    timestamp: datetime


class ReadinessResponse(BaseModel):
    """Deployment readiness check showing core dependencies and optional feature availability."""

    status: str
    app_name: str
    version: str
    environment: str
    timestamp: datetime
    dependencies: dict[str, Any] = Field(default_factory=dict)
    capabilities: dict[str, Any] = Field(default_factory=dict)
    disabled_notes: list[str] = Field(default_factory=list)


@router.get(
    "/health",
    response_model=HealthResponse,
    status_code=status.HTTP_200_OK,
    summary="Check service health",
    description="Verify that the backend service is running and responsive.",
)
async def health_check(settings: SettingsDep) -> HealthResponse:
    """Return current application liveness metadata."""
    return HealthResponse(
        status="healthy",
        app_name=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        timestamp=datetime.now(timezone.utc),
    )


@router.get(
    "/health/ready",
    response_model=ReadinessResponse,
    status_code=status.HTTP_200_OK,
    summary="Check database, Redis, FFmpeg, and optional provider readiness",
    description=(
        "Verify core runtime dependencies without exposing secrets or internal paths, "
        "and clearly explain any optional AI/recognition capabilities disabled by config."
    ),
)
def readiness_check(db: DBSessionDep, settings: SettingsDep) -> ReadinessResponse:
    """Inspect database, Redis, FFmpeg, and optional ML/recognition configuration status."""
    db_ok = False
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    redis_ok = False
    try:
        rclient = redis.Redis.from_url(
            settings.resolved_redis_url,
            socket_connect_timeout=1.0,
            socket_timeout=1.0,
        )
        redis_ok = bool(rclient.ping())
    except (RedisError, OSError, ValueError):
        redis_ok = False

    ffmpeg_ok = bool(shutil.which(settings.ffmpeg_path))
    ffprobe_ok = bool(shutil.which(settings.ffprobe_path))
    audd_ok = bool(settings.audd_api_token and settings.audd_api_token.get_secret_value().strip())
    acr_ok = bool(
        settings.acrcloud_host
        and settings.acrcloud_access_key
        and settings.acrcloud_access_key.get_secret_value().strip()
        and settings.acrcloud_access_secret
        and settings.acrcloud_access_secret.get_secret_value().strip()
    )
    spotify_ok = bool(
        settings.spotify_client_id
        and settings.spotify_client_secret
        and settings.spotify_client_secret.get_secret_value().strip()
    )

    from pathlib import Path

    panns_weights_ok = bool(
        settings.ml_classifier_weights_path
        and Path(settings.ml_classifier_weights_path).expanduser().is_file()
    )
    sklearn_weights_ok = bool(
        settings.ml_sklearn_model_path
        and Path(settings.ml_sklearn_model_path).expanduser().is_file()
    )

    disabled_notes: list[str] = []
    if not audd_ok and not acr_ok:
        disabled_notes.append(
            "Live music recognition providers (AudD / ACRCloud) are unconfigured; "
            "recognition endpoints require credentials unless mocked in tests."
        )
    if not ffmpeg_ok or not ffprobe_ok:
        disabled_notes.append(
            "FFmpeg/FFprobe executables were not found on configured path; media extraction "
            "requires installing FFmpeg or setting FFMPEG_PATH / FFPROBE_PATH."
        )
    if not panns_weights_ok and not sklearn_weights_ok:
        disabled_notes.append(
            "Optional pretrained ML weights (PANNs Cnn14 / sklearn) are not present; "
            "audio analysis uses CPU/CUDA torchaudio embeddings + uncalibrated acoustic baseline, "
            "and recognition falls back safely to unfiltered segments."
        )
    if not spotify_ok:
        disabled_notes.append(
            "Spotify Web API credentials are unset; metadata enrichment uses MusicBrainz and Apple Music/iTunes."
        )
    if not redis_ok:
        disabled_notes.append(
            "Redis is unreachable; rate limiting uses local memory fallback and Celery queueing is unavailable."
        )

    overall = "ready" if (db_ok and redis_ok) else "degraded"
    return ReadinessResponse(
        status=overall,
        app_name=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        timestamp=datetime.now(timezone.utc),
        dependencies={
            "database": "up" if db_ok else "down",
            "redis": "up" if redis_ok else "down",
            "ffmpeg": "available" if (ffmpeg_ok and ffprobe_ok) else "missing",
            "storage": settings.storage_backend,
        },
        capabilities={
            "recognition_providers": {
                "audd_configured": audd_ok,
                "acrcloud_configured": acr_ok,
            },
            "metadata_providers": {
                "spotify_configured": spotify_ok,
                "musicbrainz_enabled": settings.musicbrainz_enabled,
                "apple_music_enabled": settings.apple_music_enabled,
            },
            "ml_models": {
                "panns_weights_available": panns_weights_ok,
                "sklearn_weights_available": sklearn_weights_ok,
                "torchaudio_embeddings_available": True,
                "requested_device": settings.ml_device,
            },
        },
        disabled_notes=disabled_notes,
    )
