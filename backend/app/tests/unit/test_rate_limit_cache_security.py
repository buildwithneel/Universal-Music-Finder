"""Unit tests for rate limiting, trusted proxy resolution, Redis outages, caching, and security filters."""

import logging

from starlette.requests import Request
from starlette.responses import Response

from app.config import Settings
from app.core.cache import AppCache
from app.core.exceptions import RateLimitExceededException
from app.core.logging import SensitiveDataRedactionFilter
from app.core.rate_limit import (
    RateLimiter,
    clear_rate_limiter_state,
    enforce_rate_limit,
    resolve_client_ip,
)


def _make_request(*, client_ip: str = "203.0.113.10", headers: dict[str, str] | None = None) -> Request:
    raw_headers = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or {}).items()]
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/auth/login",
        "headers": raw_headers,
        "client": (client_ip, 12345),
    }
    return Request(scope)


def test_trusted_proxy_ip_resolution_blocks_spoofed_headers() -> None:
    """Spoofed X-Forwarded-For / X-Real-IP are ignored unless peer is explicitly trusted."""
    spoofed = _make_request(
        client_ip="198.51.100.25",
        headers={"X-Forwarded-For": "1.2.3.4", "X-Real-IP": "5.6.7.8"},
    )
    assert resolve_client_ip(spoofed, []) == "198.51.100.25"
    assert resolve_client_ip(spoofed, ["10.0.0.0/8"]) == "198.51.100.25"

    # Trusted proxy CIDR walks right-to-left skipping trusted hops
    via_trusted_proxy = _make_request(
        client_ip="10.0.0.5",
        headers={"X-Forwarded-For": "198.51.100.99, 10.0.1.2"},
    )
    assert resolve_client_ip(via_trusted_proxy, ["10.0.0.0/8"]) == "198.51.100.99"


def test_rate_limiter_enforces_429_during_redis_outage_via_memory_fallback(caplog, monkeypatch) -> None:
    """When Redis is unreachable, RateLimiter falls back to memory, logs warning, and still enforces 429."""
    clear_rate_limiter_state()
    monkeypatch.setattr("app.core.rate_limit.time.time", lambda: 1700000010.0)
    monkeypatch.setattr("app.core.rate_limit.time.monotonic", lambda: 5000.0)
    caplog.set_level(logging.WARNING)
    settings = Settings(
        redis_url="redis://127.0.0.1:65499/0",
        rate_limit_enabled=True,
        rate_limit_auth_login_limit=2,
        rate_limit_window_seconds=60,
        rate_limit_key_prefix="umf:rl:unit:outage",
    )
    limiter = RateLimiter(settings)

    req = _make_request(client_ip="198.51.100.55")
    resp1 = Response()
    resp2 = Response()

    d1 = limiter.check_and_consume(category="auth_login", subject="ip:198.51.100.55")
    d2 = limiter.check_and_consume(category="auth_login", subject="ip:198.51.100.55")
    d3 = limiter.check_and_consume(category="auth_login", subject="ip:198.51.100.55")

    assert d1.allowed is True and d1.remaining == 1 and d1.backend == "memory_fallback"
    assert d2.allowed is True and d2.remaining == 0
    assert d3.allowed is False and d3.retry_after_seconds >= 1
    assert any("memory fallback limiter" in rec.message.lower() for rec in caplog.records)

    # Verify HTTP 429 exception & Retry-After header from enforce_rate_limit
    for _ in range(2):
        enforce_rate_limit("auth_login", settings=settings, request=req, response=resp1)
    assert resp1.headers["X-RateLimit-Backend"] == "memory_fallback"
    try:
        enforce_rate_limit("auth_login", settings=settings, request=req, response=resp2)
        raise AssertionError("Expected RateLimitExceededException")
    except RateLimitExceededException as exc:
        assert exc.status_code == 429
        assert exc.error_code == "RATE_LIMIT_EXCEEDED"
        assert int(exc.headers["Retry-After"]) >= 1  # type: ignore[index]


def test_app_cache_versioned_invalidation_and_redis_outage_fallback() -> None:
    """AppCache isolates namespaces cleanly and invalidates versioned keys even without Redis."""
    settings = Settings(
        redis_url="redis://127.0.0.1:65499/0",
        cache_enabled=True,
        cache_key_prefix="umf:unit",
    )
    cache = AppCache(settings)

    ver1 = cache.get_version("umf:unit:user:1:history:ver")
    assert ver1 == 1
    cache.set_json("umf:unit:user:1:history:v1:abc", {"items": [1]}, ttl_seconds=60)
    assert cache.get_json("umf:unit:user:1:history:v1:abc") == {"items": [1]}

    ver2 = cache.bump_version("umf:unit:user:1:history:ver")
    assert ver2 == 2
    assert cache.get_json("umf:unit:user:1:history:v1:abc") is None


def test_sensitive_data_log_redaction_filter() -> None:
    """SensitiveLogFilter masks bearer tokens and plaintext password key-value pairs."""
    filt = SensitiveDataRedactionFilter()
    record = logging.LogRecord(
        name="app.security",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Auth header Bearer super.secret.jwt and password=MyPassword123",
        args=(),
        exc_info=None,
    )
    assert filt.filter(record) is True
    assert "super.secret.jwt" not in record.getMessage()
    assert "MyPassword123" not in record.getMessage()
    assert "[REDACTED]" in record.getMessage()
