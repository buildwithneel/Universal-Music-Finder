"""Redis-backed application cache with deterministic user/resource key namespacing and fallback.

Cache key conventions:
- Song catalog read cache (non-user-specific): `<prefix>:song:v1:<song_id>`
- User recognition detail cache (strictly user-scoped): `<prefix>:user:<user_id>:recognition:v1:<rec_id>`
- User versioned history list cache: `<prefix>:user:<user_id>:history:v<ver>:<query_hash>`
- User versioned favorites list cache: `<prefix>:user:<user_id>:favorites:v<ver>:<query_hash>`
- Metadata lookup cache: `<prefix>:meta:v1:isrc:<isrc>` or `<prefix>:meta:v1:track:<title>|<artist>`

Never stores authentication tokens, passwords, or cross-user shared records.
"""

from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import json
import threading
import time
from typing import Any
import uuid

import redis
from redis.exceptions import RedisError

from app.config import Settings
from app.core.logging import get_logger

logger = get_logger("core.cache")


@dataclass(frozen=True)
class CacheLookupResult:
    """Wrapper indicating cache hit/miss state and resolved payload."""

    hit: bool
    value: Any | None = None
    backend: str = "none"


class AppCache:
    """Thread-safe Redis + local in-memory TTL cache supporting O(1) namespace invalidation."""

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
        self._memory: dict[str, tuple[float, str]] = {}
        self._versions: dict[str, int] = {}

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

    @staticmethod
    def hash_params(params: dict[str, Any]) -> str:
        """Create stable deterministic short digest for paginated/filtered query params."""
        canonical = json.dumps(params, sort_keys=True, default=str)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]

    @staticmethod
    def song_key(prefix: str, song_id: uuid.UUID) -> str:
        return f"{prefix}:song:v1:{song_id}"

    @staticmethod
    def user_recognition_key(prefix: str, user_id: uuid.UUID, recognition_id: uuid.UUID) -> str:
        return f"{prefix}:user:{user_id}:recognition:v1:{recognition_id}"

    @staticmethod
    def user_history_version_key(prefix: str, user_id: uuid.UUID) -> str:
        return f"{prefix}:user:{user_id}:history:ver"

    @staticmethod
    def user_favorites_version_key(prefix: str, user_id: uuid.UUID) -> str:
        return f"{prefix}:user:{user_id}:favorites:ver"

    def get_json(self, key: str) -> Any | None:
        """Retrieve a JSON-decoded payload from cache if present and unexpired."""
        if not self._settings.cache_enabled:
            return None

        client = self._get_redis()
        if client is not None:
            try:
                raw = client.get(key)
                if raw is not None:
                    return json.loads(raw)
            except (RedisError, OSError, ValueError):
                logger.warning("Redis cache read failed for key=%s; checking local cache", key)

        with self._lock:
            entry = self._memory.get(key)
            if entry is None:
                return None
            exp, payload = entry
            if time.monotonic() > exp:
                self._memory.pop(key, None)
                return None
            return json.loads(payload)

    def set_json(self, key: str, value: Any, *, ttl_seconds: int) -> None:
        """Store JSON-serializable payload with explicit TTL."""
        if not self._settings.cache_enabled or ttl_seconds <= 0:
            return
        serialized = json.dumps(value, default=str)

        client = self._get_redis()
        if client is not None:
            try:
                client.set(key, serialized, ex=ttl_seconds)
            except (RedisError, OSError):
                logger.warning("Redis cache write failed for key=%s; using local fallback", key)

        with self._lock:
            if len(self._memory) > 2048:
                self._memory.clear()
            self._memory[key] = (time.monotonic() + ttl_seconds, serialized)

    def delete(self, key: str) -> None:
        """Invalidate a single cache key from both Redis and local fallback."""
        client = self._get_redis()
        if client is not None:
            try:
                client.delete(key)
            except (RedisError, OSError):
                pass
        with self._lock:
            self._memory.pop(key, None)

    def get_version(self, version_key: str) -> int:
        """Return monotonically increasing namespace version integer (defaults to 1)."""
        client = self._get_redis()
        if client is not None:
            try:
                raw = client.get(version_key)
                if raw is not None:
                    return int(raw)
            except (RedisError, OSError, ValueError):
                pass
        with self._lock:
            return self._versions.get(version_key, 1)

    def bump_version(self, version_key: str) -> int:
        """Atomically increment namespace version to invalidate all derived query cache keys."""
        new_ver: int | None = None
        client = self._get_redis()
        if client is not None:
            try:
                new_ver = int(client.incr(version_key))
            except (RedisError, OSError, ValueError):
                new_ver = None
        with self._lock:
            if new_ver is None:
                new_ver = self._versions.get(version_key, 1) + 1
            self._versions[version_key] = new_ver
            # Clear local cached entries under this user/prefix so fallback stays fresh too
            self._memory.clear()
            return new_ver

    def clear_local(self) -> None:
        """Clear in-memory fallback cache (intended for isolated test runs)."""
        with self._lock:
            self._memory.clear()
            self._versions.clear()


_CACHE_LOCK = threading.Lock()
_SHARED_CACHE: dict[tuple[str, str], AppCache] = {}


def get_app_cache(settings: Settings) -> AppCache:
    """Return shared AppCache keyed by resolved Redis URL and prefix."""
    key = (settings.resolved_redis_url, settings.cache_key_prefix)
    with _CACHE_LOCK:
        instance = _SHARED_CACHE.get(key)
        if instance is None:
            instance = AppCache(settings)
            _SHARED_CACHE[key] = instance
        return instance


def clear_shared_caches() -> None:
    """Reset shared AppCache singletons (primarily for isolated tests)."""
    with _CACHE_LOCK:
        for cache in _SHARED_CACHE.values():
            cache.clear_local()
        _SHARED_CACHE.clear()
