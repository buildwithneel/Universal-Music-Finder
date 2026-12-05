"""Authentication API routes for registration, login, refresh, logout, and profile."""

from fastapi import APIRouter, status

from app.core.rate_limit import rate_limit_dependency
from app.dependencies import CurrentUserDep, DBSessionDep, SettingsDep
from app.schemas.auth import (
    AuthResponse,
    LoginRequest,
    LogoutRequest,
    LogoutResponse,
    RefreshTokenRequest,
    RegisterRequest,
    TokenResponse,
)
from app.schemas.user import UserResponse
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[rate_limit_dependency("auth_register")],
    summary="Register a new user account",
)
def register(
    payload: RegisterRequest,
    db: DBSessionDep,
    settings: SettingsDep,
) -> AuthResponse:
    """Create a new user account and return access and refresh tokens."""
    user, tokens = auth_service.register_user(db, payload, settings)
    return AuthResponse(
        user=UserResponse.model_validate(user),
        tokens=tokens,
    )


@router.post(
    "/login",
    response_model=AuthResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[rate_limit_dependency("auth_login")],
    summary="Authenticate with email and password",
)
def login(
    payload: LoginRequest,
    db: DBSessionDep,
    settings: SettingsDep,
) -> AuthResponse:
    """Verify user credentials and issue access and refresh tokens."""
    user, tokens = auth_service.login_user(db, payload, settings)
    return AuthResponse(
        user=UserResponse.model_validate(user),
        tokens=tokens,
    )


@router.post(
    "/refresh",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[rate_limit_dependency("auth_refresh")],
    summary="Rotate refresh token and issue new access token",
)
def refresh(
    payload: RefreshTokenRequest,
    db: DBSessionDep,
    settings: SettingsDep,
) -> TokenResponse:
    """Exchange a valid refresh token for a rotated token pair."""
    return auth_service.refresh_access_token(db, payload.refresh_token, settings)


@router.post(
    "/logout",
    response_model=LogoutResponse,
    status_code=status.HTTP_200_OK,
    summary="Revoke refresh token session",
)
def logout(
    payload: LogoutRequest,
    db: DBSessionDep,
    settings: SettingsDep,
) -> LogoutResponse:
    """Revoke the provided refresh token session."""
    auth_service.logout_user(db, payload.refresh_token, settings)
    return LogoutResponse(message="Successfully logged out")


@router.get(
    "/me",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    summary="Get current authenticated user",
)
def read_current_user(current_user: CurrentUserDep) -> UserResponse:
    """Return the profile of the currently authenticated user."""
    return UserResponse.model_validate(current_user)
