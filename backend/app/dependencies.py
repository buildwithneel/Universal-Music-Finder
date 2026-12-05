"""Shared FastAPI dependencies."""

from typing import Annotated
import uuid

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.core.exceptions import ForbiddenException, UnauthorizedException
from app.core.security import decode_token
from app.database.session import get_db
from app.models.user import User
from app.recognition.registry import create_provider_registry
from app.recognition.service import RecognitionEngine
from app.services.storage_service import StorageBackend, get_storage_backend

_bearer_scheme = HTTPBearer(auto_error=False)


def get_app_settings() -> Settings:
    """Provide application settings as a FastAPI dependency."""
    return get_settings()


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
DBSessionDep = Annotated[Session, Depends(get_db)]


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    db: DBSessionDep,
    settings: SettingsDep,
) -> User:
    """Validate Bearer access token and load the authenticated active user."""
    if (
        credentials is None
        or credentials.scheme.lower() != "bearer"
        or not credentials.credentials
    ):
        raise UnauthorizedException(
            message="Authentication credentials were not provided",
            error_code="AUTHENTICATION_REQUIRED",
        )

    payload = decode_token(credentials.credentials, settings, expected_type="access")
    user_id = uuid.UUID(str(payload["sub"]))

    user = db.scalar(select(User).where(User.id == user_id))
    if user is None:
        raise UnauthorizedException(
            message="Authenticated user not found",
            error_code="USER_NOT_FOUND",
        )

    if not user.is_active:
        raise ForbiddenException(
            message="User account is inactive",
            error_code="USER_INACTIVE",
        )

    return user


CurrentUserDep = Annotated[User, Depends(get_current_user)]


def get_storage(settings: SettingsDep) -> StorageBackend:
    """Provide the configured media storage backend dependency."""
    return get_storage_backend(settings)


StorageDep = Annotated[StorageBackend, Depends(get_storage)]


def get_recognition_engine(settings: SettingsDep) -> RecognitionEngine:
    """Provide the configured provider-independent recognition engine."""
    registry = create_provider_registry(settings)
    return RecognitionEngine(registry=registry, settings=settings)


RecognitionEngineDep = Annotated[RecognitionEngine, Depends(get_recognition_engine)]
