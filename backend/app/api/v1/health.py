"""Health check endpoint for API v1."""

from datetime import datetime, timezone

from fastapi import APIRouter, status
from pydantic import BaseModel

from app.dependencies import SettingsDep

router = APIRouter(tags=["Health"])


class HealthResponse(BaseModel):
    """Health check response payload."""

    status: str
    app_name: str
    version: str
    environment: str
    timestamp: datetime


@router.get(
    "/health",
    response_model=HealthResponse,
    status_code=status.HTTP_200_OK,
    summary="Check service health",
    description="Verify that the backend service is running and responsive.",
)
async def health_check(settings: SettingsDep) -> HealthResponse:
    """Return current application health metadata."""
    return HealthResponse(
        status="healthy",
        app_name=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        timestamp=datetime.now(timezone.utc),
    )
