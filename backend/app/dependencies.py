"""Shared FastAPI dependencies."""

from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database.session import get_db


def get_app_settings() -> Settings:
    """Provide application settings as a FastAPI dependency."""
    return get_settings()


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
DBSessionDep = Annotated[Session, Depends(get_db)]
