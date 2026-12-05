"""Version 1 API routes."""

from fastapi import APIRouter

from app.api.v1 import (
    audio_analysis,
    auth,
    favorites,
    health,
    history,
    jobs,
    media,
    recognition,
    songs,
)

v1_router = APIRouter()
v1_router.include_router(health.router)
v1_router.include_router(auth.router)
v1_router.include_router(media.router)
v1_router.include_router(recognition.router)
v1_router.include_router(history.router)
v1_router.include_router(favorites.router)
v1_router.include_router(audio_analysis.router)
v1_router.include_router(songs.router)
v1_router.include_router(jobs.router)
