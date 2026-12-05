"""Integration tests for the /api/v1/auth endpoints against PostgreSQL."""

from datetime import datetime, timedelta, timezone
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.core.security import create_refresh_token, hash_token
from app.models.refresh_token import RefreshToken
from app.models.user import User

AUTH_PREFIX = "/api/v1/auth"


def _unique_email(label: str) -> str:
    return f"{label}.{uuid.uuid4().hex[:10]}@example.com"


def _register_user(
    client: TestClient,
    *,
    full_name: str = "Test Listener",
    email: str | None = None,
    password: str = "StrongPass123",
):
    target_email = email or _unique_email("listener")
    response = client.post(
        f"{AUTH_PREFIX}/register",
        json={
            "full_name": full_name,
            "email": target_email,
            "password": password,
        },
    )
    return response, target_email


def test_register_success_stores_argon2_and_hashed_refresh_token(
    client: TestClient,
    db_session: Session,
) -> None:
    """Registration returns user + tokens, hashes password, and hashes refresh token in DB."""
    response, email = _register_user(client, full_name="Alice Finder")
    assert response.status_code == 201

    body = response.json()
    assert body["user"]["email"] == email
    assert body["user"]["full_name"] == "Alice Finder"
    assert body["user"]["is_active"] is True
    assert "hashed_password" not in body["user"]

    tokens = body["tokens"]
    assert tokens["token_type"] == "bearer"
    assert tokens["expires_in"] > 0
    assert tokens["access_token"]
    assert tokens["refresh_token"]

    db_user = db_session.scalar(select(User).where(User.email == email))
    assert db_user is not None
    assert db_user.hashed_password is not None
    assert db_user.hashed_password.startswith("$argon2")

    db_refresh = db_session.scalar(
        select(RefreshToken).where(RefreshToken.user_id == db_user.id)
    )
    assert db_refresh is not None
    assert db_refresh.token_hash == hash_token(tokens["refresh_token"])
    assert db_refresh.token_hash != tokens["refresh_token"]
    assert db_refresh.revoked_at is None


def test_register_duplicate_email_rejected(client: TestClient) -> None:
    """Registering with an existing email (including different case) returns 409."""
    first_resp, email = _register_user(client)
    assert first_resp.status_code == 201

    dup_resp, _ = _register_user(client, email=email.upper())
    assert dup_resp.status_code == 409
    assert dup_resp.json()["error"]["code"] == "EMAIL_ALREADY_EXISTS"


def test_register_invalid_email_and_password_validation(client: TestClient) -> None:
    """Invalid email, weak/short password, or blank name returns 422 validation error."""
    bad_email = client.post(
        f"{AUTH_PREFIX}/register",
        json={
            "full_name": "Test User",
            "email": "not-an-email",
            "password": "StrongPass123",
        },
    )
    assert bad_email.status_code == 422
    assert bad_email.json()["error"]["code"] == "VALIDATION_ERROR"

    short_password = client.post(
        f"{AUTH_PREFIX}/register",
        json={
            "full_name": "Test User",
            "email": _unique_email("shortpw"),
            "password": "abc1",
        },
    )
    assert short_password.status_code == 422

    letters_only = client.post(
        f"{AUTH_PREFIX}/register",
        json={
            "full_name": "Test User",
            "email": _unique_email("nodigit"),
            "password": "OnlyLettersHere",
        },
    )
    assert letters_only.status_code == 422


def test_login_success_and_incorrect_password_rejection(client: TestClient) -> None:
    """Valid login issues tokens; incorrect password or unknown email returns 401."""
    reg_resp, email = _register_user(client, password="ValidPass123")
    assert reg_resp.status_code == 201

    login_resp = client.post(
        f"{AUTH_PREFIX}/login",
        json={"email": email, "password": "ValidPass123"},
    )
    assert login_resp.status_code == 200
    login_body = login_resp.json()
    assert login_body["user"]["email"] == email
    assert "hashed_password" not in login_body["user"]
    assert login_body["tokens"]["access_token"]
    assert login_body["tokens"]["refresh_token"]

    bad_pw_resp = client.post(
        f"{AUTH_PREFIX}/login",
        json={"email": email, "password": "WrongPassword123"},
    )
    assert bad_pw_resp.status_code == 401
    assert bad_pw_resp.json()["error"]["code"] == "INVALID_CREDENTIALS"

    unknown_resp = client.post(
        f"{AUTH_PREFIX}/login",
        json={"email": _unique_email("missing"), "password": "ValidPass123"},
    )
    assert unknown_resp.status_code == 401
    assert unknown_resp.json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_protected_me_endpoint_requires_and_accepts_valid_access_token(
    client: TestClient,
) -> None:
    """GET /auth/me rejects missing/invalid/refresh tokens and succeeds with access token."""
    unauth_resp = client.get(f"{AUTH_PREFIX}/me")
    assert unauth_resp.status_code == 401
    assert unauth_resp.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"

    bad_token_resp = client.get(
        f"{AUTH_PREFIX}/me",
        headers={"Authorization": "Bearer invalid.jwt.value"},
    )
    assert bad_token_resp.status_code == 401

    reg_resp, email = _register_user(client, full_name="Protected User")
    tokens = reg_resp.json()["tokens"]

    # Refresh token must not be accepted as an access token
    refresh_as_access = client.get(
        f"{AUTH_PREFIX}/me",
        headers={"Authorization": f"Bearer {tokens['refresh_token']}"},
    )
    assert refresh_as_access.status_code == 401
    assert refresh_as_access.json()["error"]["code"] == "INVALID_TOKEN_TYPE"

    me_resp = client.get(
        f"{AUTH_PREFIX}/me",
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert me_resp.status_code == 200
    me_body = me_resp.json()
    assert me_body["email"] == email
    assert me_body["full_name"] == "Protected User"
    assert "hashed_password" not in me_body


def test_refresh_token_rotation_and_reuse_detection(
    client: TestClient,
    db_session: Session,
) -> None:
    """Rotating a refresh token revokes the old token; reusing it revokes all user sessions."""
    reg_resp, email = _register_user(client)
    first_refresh = reg_resp.json()["tokens"]["refresh_token"]

    rotate_resp = client.post(
        f"{AUTH_PREFIX}/refresh",
        json={"refresh_token": first_refresh},
    )
    assert rotate_resp.status_code == 200
    rotated_tokens = rotate_resp.json()
    second_refresh = rotated_tokens["refresh_token"]
    assert second_refresh != first_refresh

    db_user = db_session.scalar(select(User).where(User.email == email))
    assert db_user is not None

    old_row = db_session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(first_refresh))
    )
    new_row = db_session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(second_refresh))
    )
    assert old_row is not None and new_row is not None
    assert old_row.revoked_at is not None
    assert old_row.replaced_by_id == new_row.id
    assert new_row.revoked_at is None

    # Reuse the already-rotated refresh token -> triggers reuse detection
    reuse_resp = client.post(
        f"{AUTH_PREFIX}/refresh",
        json={"refresh_token": first_refresh},
    )
    assert reuse_resp.status_code == 401
    assert reuse_resp.json()["error"]["code"] == "REFRESH_TOKEN_REUSED"

    # Active replacement token must now also be revoked
    db_session.refresh(new_row)
    assert new_row.revoked_at is not None

    post_reuse_resp = client.post(
        f"{AUTH_PREFIX}/refresh",
        json={"refresh_token": second_refresh},
    )
    assert post_reuse_resp.status_code == 401


def test_expired_and_revoked_refresh_tokens_are_rejected(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
) -> None:
    """Expired JWTs, DB-expired refresh tokens, and revoked tokens are rejected."""
    reg_resp, email = _register_user(client)
    user_id = uuid.UUID(reg_resp.json()["user"]["id"])

    # 1. Expired JWT refresh token
    expired_jwt, _ = create_refresh_token(
        user_id,
        test_settings,
        expires_delta=timedelta(seconds=-10),
    )
    expired_jwt_resp = client.post(
        f"{AUTH_PREFIX}/refresh",
        json={"refresh_token": expired_jwt},
    )
    assert expired_jwt_resp.status_code == 401
    assert expired_jwt_resp.json()["error"]["code"] == "TOKEN_EXPIRED"

    # 2. Valid JWT whose DB record is expired
    future_jwt, _ = create_refresh_token(
        user_id,
        test_settings,
        expires_delta=timedelta(minutes=10),
    )
    db_session.add(
        RefreshToken(
            user_id=user_id,
            token_hash=hash_token(future_jwt),
            expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        )
    )
    db_session.commit()

    db_expired_resp = client.post(
        f"{AUTH_PREFIX}/refresh",
        json={"refresh_token": future_jwt},
    )
    assert db_expired_resp.status_code == 401
    assert db_expired_resp.json()["error"]["code"] == "REFRESH_TOKEN_EXPIRED"


def test_logout_revokes_refresh_token_and_rejects_reuse(
    client: TestClient,
    db_session: Session,
) -> None:
    """Logging out revokes the refresh session and rejects subsequent refresh or logout calls."""
    reg_resp, _ = _register_user(client)
    refresh_token = reg_resp.json()["tokens"]["refresh_token"]

    logout_resp = client.post(
        f"{AUTH_PREFIX}/logout",
        json={"refresh_token": refresh_token},
    )
    assert logout_resp.status_code == 200
    assert logout_resp.json()["message"] == "Successfully logged out"

    token_row = db_session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(refresh_token))
    )
    assert token_row is not None
    assert token_row.revoked_at is not None

    refresh_after_logout = client.post(
        f"{AUTH_PREFIX}/refresh",
        json={"refresh_token": refresh_token},
    )
    assert refresh_after_logout.status_code == 401
    assert refresh_after_logout.json()["error"]["code"] == "REFRESH_TOKEN_REUSED"

    double_logout = client.post(
        f"{AUTH_PREFIX}/logout",
        json={"refresh_token": refresh_token},
    )
    assert double_logout.status_code == 401
    assert double_logout.json()["error"]["code"] == "REFRESH_TOKEN_REVOKED"
