"""Authentication business logic for registration, login, token rotation, and logout."""

from datetime import datetime, timezone
import uuid

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.core.exceptions import (
    ConflictException,
    ForbiddenException,
    UnauthorizedException,
)
from app.core.logging import get_logger
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    hash_token,
    verify_password,
)
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse

logger = get_logger("auth")


def _issue_token_pair(
    *,
    db: Session,
    user: User,
    settings: Settings,
) -> tuple[TokenResponse, RefreshToken]:
    """Create access and refresh tokens and persist the hashed refresh token."""
    access_token, _ = create_access_token(user.id, settings)
    refresh_token, refresh_expires_at = create_refresh_token(user.id, settings)

    refresh_record = RefreshToken(
        user_id=user.id,
        token_hash=hash_token(refresh_token),
        expires_at=refresh_expires_at,
    )
    db.add(refresh_record)

    token_response = TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=settings.access_token_expire_minutes * 60,
    )
    return token_response, refresh_record


def register_user(
    db: Session,
    payload: RegisterRequest,
    settings: Settings,
) -> tuple[User, TokenResponse]:
    """Register a new user account and issue initial authentication tokens."""
    existing_user = db.scalar(select(User).where(User.email == payload.email))
    if existing_user is not None:
        raise ConflictException(
            message="An account with this email already exists",
            error_code="EMAIL_ALREADY_EXISTS",
        )

    user = User(
        email=payload.email,
        hashed_password=hash_password(payload.password),
        full_name=payload.full_name,
        is_active=True,
    )
    db.add(user)

    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictException(
            message="An account with this email already exists",
            error_code="EMAIL_ALREADY_EXISTS",
        ) from exc

    tokens, _ = _issue_token_pair(db=db, user=user, settings=settings)
    db.commit()
    db.refresh(user)

    logger.info("Registered new user account id=%s", user.id)
    return user, tokens


def login_user(
    db: Session,
    payload: LoginRequest,
    settings: Settings,
) -> tuple[User, TokenResponse]:
    """Authenticate a user by email and password and issue a fresh token pair."""
    user = db.scalar(select(User).where(User.email == payload.email))
    if (
        user is None
        or user.hashed_password is None
        or not verify_password(payload.password, user.hashed_password)
    ):
        raise UnauthorizedException(
            message="Invalid email or password",
            error_code="INVALID_CREDENTIALS",
        )

    if not user.is_active:
        raise ForbiddenException(
            message="User account is inactive",
            error_code="USER_INACTIVE",
        )

    tokens, _ = _issue_token_pair(db=db, user=user, settings=settings)
    db.commit()

    logger.info("Authenticated user session id=%s", user.id)
    return user, tokens


def refresh_access_token(
    db: Session,
    refresh_token_raw: str,
    settings: Settings,
) -> TokenResponse:
    """Rotate a valid refresh token and revoke all sessions if reuse is detected."""
    payload = decode_token(refresh_token_raw, settings, expected_type="refresh")
    subject_id = uuid.UUID(str(payload["sub"]))
    token_digest = hash_token(refresh_token_raw)

    stored_token = db.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == token_digest)
    )
    if stored_token is None or stored_token.user_id != subject_id:
        raise UnauthorizedException(
            message="Invalid refresh token",
            error_code="INVALID_REFRESH_TOKEN",
        )

    now = datetime.now(timezone.utc)

    if stored_token.revoked_at is not None:
        # Revoke all active refresh tokens for this user upon token reuse detection
        db.execute(
            update(RefreshToken)
            .where(
                RefreshToken.user_id == stored_token.user_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        db.commit()
        logger.warning(
            "Refresh token reuse detected for user_id=%s; active sessions revoked",
            stored_token.user_id,
        )
        raise UnauthorizedException(
            message="Refresh token reuse detected; active sessions revoked",
            error_code="REFRESH_TOKEN_REUSED",
        )

    if stored_token.expires_at <= now:
        stored_token.revoked_at = now
        db.commit()
        raise UnauthorizedException(
            message="Refresh token has expired",
            error_code="REFRESH_TOKEN_EXPIRED",
        )

    user = db.scalar(select(User).where(User.id == stored_token.user_id))
    if user is None:
        raise UnauthorizedException(
            message="User account not found",
            error_code="USER_NOT_FOUND",
        )
    if not user.is_active:
        raise ForbiddenException(
            message="User account is inactive",
            error_code="USER_INACTIVE",
        )

    new_tokens, new_refresh_record = _issue_token_pair(
        db=db,
        user=user,
        settings=settings,
    )
    db.flush()

    stored_token.revoked_at = now
    stored_token.replaced_by_id = new_refresh_record.id
    db.commit()

    return new_tokens


def logout_user(
    db: Session,
    refresh_token_raw: str,
    settings: Settings,
) -> None:
    """Revoke the provided refresh token session on logout."""
    payload = decode_token(refresh_token_raw, settings, expected_type="refresh")
    subject_id = uuid.UUID(str(payload["sub"]))
    token_digest = hash_token(refresh_token_raw)

    stored_token = db.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == token_digest)
    )
    if stored_token is None or stored_token.user_id != subject_id:
        raise UnauthorizedException(
            message="Invalid refresh token",
            error_code="INVALID_REFRESH_TOKEN",
        )

    if stored_token.revoked_at is not None:
        raise UnauthorizedException(
            message="Refresh token has already been revoked",
            error_code="REFRESH_TOKEN_REVOKED",
        )

    stored_token.revoked_at = datetime.now(timezone.utc)
    db.commit()
    logger.info("Revoked refresh session for user_id=%s", stored_token.user_id)
