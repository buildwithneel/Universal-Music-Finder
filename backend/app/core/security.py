"""Password hashing (Argon2) and JWT token creation/validation utilities."""

from datetime import datetime, timedelta, timezone
import hashlib
from typing import Any, Literal
import uuid

import jwt
from pwdlib import PasswordHash

from app.config import Settings
from app.core.exceptions import UnauthorizedException

_password_hasher = PasswordHash.recommended()


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2."""
    return _password_hasher.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against a stored Argon2 hash."""
    return _password_hasher.verify(plain_password, hashed_password)


def hash_token(token: str) -> str:
    """Return a SHA-256 hex digest of a raw token for safe database storage."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _create_token(
    *,
    subject: uuid.UUID,
    token_type: Literal["access", "refresh"],
    expires_delta: timedelta,
    settings: Settings,
) -> tuple[str, datetime]:
    """Build and sign a JWT with minimal identity claims."""
    now = datetime.now(timezone.utc)
    expires_at = now + expires_delta
    payload: dict[str, Any] = {
        "sub": str(subject),
        "type": token_type,
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": expires_at,
    }
    encoded = jwt.encode(
        payload,
        settings.get_jwt_secret(),
        algorithm=settings.jwt_algorithm,
    )
    return encoded, expires_at


def create_access_token(
    subject: uuid.UUID,
    settings: Settings,
    expires_delta: timedelta | None = None,
) -> tuple[str, datetime]:
    """Generate a short-lived signed JWT access token."""
    delta = expires_delta or timedelta(minutes=settings.access_token_expire_minutes)
    return _create_token(
        subject=subject,
        token_type="access",
        expires_delta=delta,
        settings=settings,
    )


def create_refresh_token(
    subject: uuid.UUID,
    settings: Settings,
    expires_delta: timedelta | None = None,
) -> tuple[str, datetime]:
    """Generate a longer-lived signed JWT refresh token."""
    delta = expires_delta or timedelta(days=settings.refresh_token_expire_days)
    return _create_token(
        subject=subject,
        token_type="refresh",
        expires_delta=delta,
        settings=settings,
    )


def decode_token(
    token: str,
    settings: Settings,
    expected_type: Literal["access", "refresh"],
) -> dict[str, Any]:
    """Decode and validate a JWT token, enforcing signature, expiry, claims, and type."""
    try:
        payload = jwt.decode(
            token,
            settings.get_jwt_secret(),
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "exp", "iat", "jti", "type"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedException(
            message="Token has expired",
            error_code="TOKEN_EXPIRED",
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise UnauthorizedException(
            message="Invalid authentication token",
            error_code="INVALID_TOKEN",
        ) from exc

    if payload.get("type") != expected_type:
        raise UnauthorizedException(
            message=f"Invalid token type; expected {expected_type}",
            error_code="INVALID_TOKEN_TYPE",
        )

    try:
        uuid.UUID(str(payload["sub"]))
        uuid.UUID(str(payload["jti"]))
    except (ValueError, TypeError) as exc:
        raise UnauthorizedException(
            message="Invalid token subject claims",
            error_code="INVALID_TOKEN",
        ) from exc

    return payload
