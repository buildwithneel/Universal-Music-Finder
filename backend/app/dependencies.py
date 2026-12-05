"""Shared FastAPI dependencies."""

from typing import Annotated

from fastapi import Depends

from app.config import Settings, get_settings


def get_app_settings() -> Settings:
    """Provide application settings as a FastAPI dependency."""
    return get_settings()


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
