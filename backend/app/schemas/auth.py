"""Authentication request and response schemas."""

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.schemas.user import UserResponse


def _normalize_email(value: str) -> str:
    """Normalize email address case and whitespace."""
    return value.strip().lower()


class RegisterRequest(BaseModel):
    """Payload for registering a new user account."""

    full_name: str = Field(min_length=1, max_length=255)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, value: str) -> str:
        """Trim and ensure full_name is not blank."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Full name must not be blank")
        return cleaned

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        """Normalize email address to lowercase."""
        return _normalize_email(str(value))

    @field_validator("password")
    @classmethod
    def validate_password_strength(cls, value: str) -> str:
        """Enforce baseline password complexity without exposing the secret."""
        if not value or value.strip() != value:
            raise ValueError("Password must not start or end with whitespace")
        has_letter = any(ch.isalpha() for ch in value)
        has_digit = any(ch.isdigit() for ch in value)
        if not (has_letter and has_digit):
            raise ValueError("Password must contain at least one letter and one digit")
        return value


class LoginRequest(BaseModel):
    """Payload for authenticating an existing user."""

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        """Normalize email address to lowercase."""
        return _normalize_email(str(value))


class RefreshTokenRequest(BaseModel):
    """Payload for rotating a refresh token."""

    refresh_token: str = Field(min_length=1)

    @field_validator("refresh_token")
    @classmethod
    def strip_token(cls, value: str) -> str:
        """Ensure refresh token is not blank."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Refresh token must not be blank")
        return cleaned


class LogoutRequest(RefreshTokenRequest):
    """Payload for revoking an active refresh-token session."""


class TokenResponse(BaseModel):
    """JWT access and refresh token pair."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class AuthResponse(BaseModel):
    """Authenticated user profile paired with issued tokens."""

    user: UserResponse
    tokens: TokenResponse


class LogoutResponse(BaseModel):
    """Confirmation payload returned on logout."""

    message: str
