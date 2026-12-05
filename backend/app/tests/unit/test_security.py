"""Unit tests for Argon2 password hashing and PyJWT token utilities."""

from datetime import timedelta
import uuid

import jwt
import pytest

from app.config import Settings
from app.core.exceptions import UnauthorizedException
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    hash_token,
    verify_password,
)


def test_argon2_password_hashing_and_verification() -> None:
    """Passwords should hash with Argon2id and verify only against matching plaintext."""
    raw_password = "TestPassword123"
    hashed = hash_password(raw_password)

    assert hashed != raw_password
    assert hashed.startswith("$argon2")
    assert verify_password(raw_password, hashed) is True
    assert verify_password("WrongPassword123", hashed) is False


def test_jwt_payload_omits_sensitive_data_and_validates_type(
    test_settings: Settings,
) -> None:
    """JWTs must carry minimal claims and reject mismatched token types or expired tokens."""
    user_id = uuid.uuid4()
    access_token, _ = create_access_token(user_id, test_settings)
    refresh_token, _ = create_refresh_token(user_id, test_settings)

    raw_payload = jwt.decode(
        access_token,
        test_settings.get_jwt_secret(),
        algorithms=[test_settings.jwt_algorithm],
    )
    assert set(raw_payload.keys()) == {"sub", "type", "jti", "iat", "exp"}
    assert raw_payload["sub"] == str(user_id)
    assert raw_payload["type"] == "access"

    decoded_access = decode_token(access_token, test_settings, expected_type="access")
    assert decoded_access["sub"] == str(user_id)

    with pytest.raises(UnauthorizedException) as exc_info:
        decode_token(refresh_token, test_settings, expected_type="access")
    assert exc_info.value.error_code == "INVALID_TOKEN_TYPE"

    expired_token, _ = create_refresh_token(
        user_id,
        test_settings,
        expires_delta=timedelta(seconds=-5),
    )
    with pytest.raises(UnauthorizedException) as expired_exc:
        decode_token(expired_token, test_settings, expected_type="refresh")
    assert expired_exc.value.error_code == "TOKEN_EXPIRED"


def test_hash_token_is_deterministic_sha256() -> None:
    """Token hashing should produce a 64-char SHA-256 hex digest without plaintext."""
    sample = "sample.jwt.token"
    digest = hash_token(sample)
    assert len(digest) == 64
    assert digest == hash_token(sample)
    assert sample not in digest
