"""Configurable Redis-backed API rate limiting with trusted-proxy IP resolution and memory fallback."""

from dataclasses import dataclass
import ipaddress
import math
import threading
import time
from typing import Literal

from fastapi import Depends, Request, Response
import redis
from redis.exceptions import RedisError

from app.config import Settings, get_settings
from app.core.exceptions import RateLimitExceededException
from app.core.logging import get_logger
from app.core.security import decode_token

logger = get_logger("core.rate_limit")

RateLimitCategory = Literal[
    "auth_login",
    "auth_register",
    "auth_refresh",
    "media_upload",
    "recognition",
    "expensive_analysis",
    "default_api",
]


@dataclass(frozen=True)
class RateLimitDecision:
    """Outcome of one rate-limit check including remaining quota and backend used."""

    allowed: bool
    limit: int
    remaining: int
    reset_seconds: int
    retry_after_seconds: int
    backend: str


def _ip_in_trusted_proxies(ip_str: str, trusted_entries: list[str]) -> bool:
    """Return True only if ip_str matches an explicitly configured trusted proxy IP/CIDR."""
    if not trusted_entries:
        return False
    if "*" in trusted_entries:
        return True
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return ip_str in trusted_entries

    for raw_entry in trusted_entries:
        entry = raw_entry.strip()
        if not entry:
            continue
        try:
            if "/" in entry:
                if addr in ipaddress.ip_network(entry, strict=False):
                    return True
            elif addr == ipaddress.ip_address(entry):
                return True
        except ValueError:
            if ip_str == entry:
                return True
    return False


def resolve_client_ip(request: Request, trusted_proxy_ips: list[str]) -> str:
    """Resolve client IP without trusting spoofable forwarding headers from untrusted peers."""
    socket_ip = request.client.host if request.client and request.client.host else "unknown"
    if not _ip_in_trusted_proxies(socket_ip, trusted_proxy_ips):
        # Ignore X-Forwarded-For / X-Real-IP completely when peer is not a trusted proxy
        return socket_ip

    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        parts = [p.strip() for p in forwarded_for.split(",") if p.strip()]
        # Walk right-to-left skipping configured trusted proxies to identify first untrusted hop
        for candidate in reversed(parts):
            if not _ip_in_trusted_proxies(candidate, trusted_proxy_ips):
                return candidate
        if parts:
            return parts[0]

    real_ip = request.headers.get("x-real-ip")
    if real_ip and real_ip.strip():
        return real_ip.strip()

    return socket_ip


def resolve_rate_limit_subject(request: Request, settings: Settings) -> str:
    """Identify caller via validated user ID when Bearer token is valid, else trusted client IP."""
    auth_header = request.headers.get("authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        raw_token = auth_header.split(" ", 1)[1].strip()
        if raw_token:
            try:
                payload = decode_token(raw_token, settings, expected_type="access")
                return f"user:{payload['sub']}"
            except Exception:
                # Fall back cleanly to resolved client IP if token is invalid/expired
                pass
    return f"ip:{resolve_client_ip(request, settings.trusted_proxy_ips)}"


def get_category_limit(category: RateLimitCategory, settings: Settings) -> tuple[int, int]:
    """Return `(max_requests, window_seconds)` for the given endpoint category."""
    mapping: dict[RateLimitCategory, int] = {
        "auth_login": settings.rate_limit_auth_login_limit,
        "auth_register": settings.rate_limit_auth_register_limit,
        "auth_refresh": settings.rate_limit_auth_refresh_limit,
        "media_upload": settings.rate_limit_upload_limit,
        "recognition": settings.rate_limit_recognition_limit,
        "expensive_analysis": settings.rate_limit_analysis_limit,
        "default_api": settings.rate_limit_default_limit,
    }
    return mapping[category], settings.rate_limit_window_seconds


class RateLimiter:
    """Redis-backed fixed-window counter with automatic documented local fallback on Redis outage."""

    def __init__(
        self,
        settings: Settings,
        *,
        redis_client: redis.Redis | None = None,
    ) -> None:
        self._settings = settings
        self._redis = redis_client
        self._redis_retry_after = 0.0
        self._lock = threading.Lock()
        self._memory_windows: dict[str, tuple[int, float]] = {}

    def _get_redis(self) -> redis.Redis | None:
        if self._redis is not None:
            return self._redis
        now = time.monotonic()
        if now < self._redis_retry_after:
            return None
        try:
            client = redis.Redis.from_url(
                self._settings.resolved_redis_url,
                socket_connect_timeout=1.0,
                socket_timeout=1.0,
                decode_responses=True,
            )
            client.ping()
            self._redis = client
            return client
        except (RedisError, OSError, ValueError):
            self._redis_retry_after = now + 5.0
            return None

    def _consume_memory(self, key: str, *, limit: int, window_seconds: int) -> RateLimitDecision:
        now = time.monotonic()
        with self._lock:
            if len(self._memory_windows) > 8192:
                self._memory_windows.clear()
            existing = self._memory_windows.get(key)
            if existing is None or now >= existing[1]:
                expires_at = now + window_seconds
                count = 1
            else:
                count = existing[0] + 1
                expires_at = existing[1]
            self._memory_windows[key] = (count, expires_at)
            reset_sec = max(1, int(math.ceil(expires_at - now)))
            remaining = max(0, limit - count)
            return RateLimitDecision(
                allowed=count <= limit,
                limit=limit,
                remaining=remaining,
                reset_seconds=reset_sec,
                retry_after_seconds=reset_sec,
                backend="memory_fallback",
            )

    def check_and_consume(
        self,
        *,
        category: RateLimitCategory,
        subject: str,
    ) -> RateLimitDecision:
        """Increment request counter for `(category, subject)` and return quota decision."""
        limit, window_seconds = get_category_limit(category, self._settings)
        bucket = int(time.time() // window_seconds)
        redis_key = f"{self._settings.rate_limit_key_prefix}:{category}:{subject}:{bucket}"

        client = self._get_redis()
        if client is not None:
            try:
                pipe = client.pipeline()
                pipe.incr(redis_key)
                pipe.expire(redis_key, window_seconds, nx=True)
                pipe.ttl(redis_key)
                count_raw, _, ttl_raw = pipe.execute()
                count = int(count_raw)
                reset_sec = int(ttl_raw) if isinstance(ttl_raw, int) and ttl_raw > 0 else window_seconds
                remaining = max(0, limit - count)
                return RateLimitDecision(
                    allowed=count <= limit,
                    limit=limit,
                    remaining=remaining,
                    reset_seconds=reset_sec,
                    retry_after_seconds=reset_sec,
                    backend="redis",
                )
            except (RedisError, OSError, ValueError) as exc:
                self._redis_retry_after = time.monotonic() + 5.0
                logger.warning(
                    "Redis rate-limit error (%s); falling back to process-local memory rate limiter",
                    type(exc).__name__,
                )
        else:
            logger.warning(
                "Redis unavailable for rate limiting category=%s; enforcing local memory fallback limiter",
                category,
            )

        return self._consume_memory(redis_key, limit=limit, window_seconds=window_seconds)

    def clear_memory(self) -> None:
        """Clear local fallback windows (primarily for isolated test runs)."""
        with self._lock:
            self._memory_windows.clear()


_LIMITER_LOCK = threading.Lock()
_LIMITER_INSTANCES: dict[tuple[str, str, int, int], RateLimiter] = {}


def get_rate_limiter(settings: Settings) -> RateLimiter:
    """Return shared RateLimiter matching current configuration."""
    key = (
        settings.resolved_redis_url,
        settings.rate_limit_key_prefix,
        settings.rate_limit_window_seconds,
        settings.rate_limit_auth_login_limit,
    )
    with _LIMITER_LOCK:
        inst = _LIMITER_INSTANCES.get(key)
        if inst is None:
            inst = RateLimiter(settings)
            _LIMITER_INSTANCES[key] = inst
        return inst


def clear_rate_limiter_state() -> None:
    """Clear shared rate-limiter instances (intended for test isolation)."""
    with _LIMITER_LOCK:
        for limiter in _LIMITER_INSTANCES.values():
            limiter.clear_memory()
        _LIMITER_INSTANCES.clear()


def enforce_rate_limit(
    category: RateLimitCategory,
    *,
    settings: Settings,
    request: Request,
    response: Response,
) -> None:
    """Evaluate request against configured category rate limits and populate headers."""
    if not settings.rate_limit_enabled:
        return

    subject = resolve_rate_limit_subject(request, settings)
    limiter = get_rate_limiter(settings)
    decision = limiter.check_and_consume(category=category, subject=subject)

    headers = {
        "X-RateLimit-Limit": str(decision.limit),
        "X-RateLimit-Remaining": str(decision.remaining),
        "X-RateLimit-Reset": str(decision.reset_seconds),
        "X-RateLimit-Backend": decision.backend,
    }
    for k, v in headers.items():
        response.headers[k] = v

    if not decision.allowed:
        logger.warning(
            "Rate limit exceeded category=%s subject=%s path=%s backend=%s",
            category,
            subject,
            request.url.path,
            decision.backend,
        )
        raise RateLimitExceededException(
            message=f"Rate limit exceeded for {category}; retry after {decision.retry_after_seconds}s",
            retry_after_seconds=decision.retry_after_seconds,
            headers={**headers, "Retry-After": str(decision.retry_after_seconds)},
        )


def rate_limit_dependency(category: RateLimitCategory):
    """Create a FastAPI dependency enforcing configured rate limit for an endpoint category."""
    from app.dependencies import get_app_settings

    def _dependency(
        request: Request,
        response: Response,
        settings: Settings = Depends(get_app_settings),
    ) -> None:
        enforce_rate_limit(
            category,
            settings=settings,
            request=request,
            response=response,
        )

    return Depends(_dependency)
