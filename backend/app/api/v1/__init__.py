"""Version 1 API routes."""

from fastapi import APIRouter

from app.api.v1 import auth, health, media

v1_router = APIRouter()
v1_router.include_router(health.router)
v1_router.include_router(auth.router)
v1_router.include_router(media.router)
