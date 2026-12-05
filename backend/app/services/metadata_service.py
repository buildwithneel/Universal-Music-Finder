"""Metadata enrichment orchestration, Redis/memory caching, and conflict-safe merging."""

from datetime import datetime, timezone
import json
import threading
from typing import Any
import uuid

import redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.core.cache import AppCache, get_app_cache
from app.core.exceptions import NotFoundException
from app.core.logging import get_logger
from app.metadata.base import (
    MetadataLookupQuery,
    MetadataProvider,
    MetadataProviderError,
    NormalizedMetadataRecord,
    clean_str,
    is_more_specific_release_date,
    normalize_isrc,
    normalize_text_for_match,
)
from app.metadata.musicbrainz import MusicBrainzMetadataProvider
from app.metadata.search_links import AppleMusicMetadataProvider
from app.metadata.spotify import SpotifyMetadataProvider
from app.models.song import Song

logger = get_logger("services.metadata")


class MetadataCache:
    """Two-tier Redis + in-memory cache avoiding redundant external metadata lookups."""

    def __init__(self, settings: Settings, *, redis_client: redis.Redis | None = None) -> None:
        self._settings = settings
        self._redis = redis_client
        self._lock = threading.Lock()
        self._memory: dict[str, dict[str, Any]] = {}

    def _get_redis(self) -> redis.Redis | None:
        if self._redis is not None:
            return self._redis
        try:
            client = redis.Redis.from_url(
                self._settings.resolved_redis_url,
                socket_connect_timeout=1.5,
                socket_timeout=1.5,
                decode_responses=True,
            )
            client.ping()
            self._redis = client
            return client
        except (RedisError, OSError, ValueError):
            return None

    @staticmethod
    def build_key(query: MetadataLookupQuery) -> str:
        """Build deterministic lookup key preferring ISRC over normalized (title, artist)."""
        norm_isrc = normalize_isrc(query.isrc)
        if norm_isrc:
            return f"umf:meta:v1:isrc:{norm_isrc}"
        t_key = normalize_text_for_match(query.title)
        a_key = normalize_text_for_match(query.artist)
        return f"umf:meta:v1:track:{t_key}|{a_key}"

    def get(self, key: str) -> list[NormalizedMetadataRecord] | None:
        """Retrieve cached normalized provider records by key, returning None on miss."""
        client = self._get_redis()
        if client is not None:
            try:
                raw = client.get(key)
                if raw:
                    items = json.loads(raw)
                    if isinstance(items, list):
                        return [
                            NormalizedMetadataRecord.from_cache_dict(item)
                            for item in items
                            if isinstance(item, dict)
                        ]
            except (RedisError, ValueError, KeyError, TypeError):
                pass

        with self._lock:
            entry = self._memory.get(key)
            if not entry:
                return None
            if entry["expires_at"] < datetime.now(timezone.utc).timestamp():
                self._memory.pop(key, None)
                return None
            return [
                NormalizedMetadataRecord.from_cache_dict(item)
                for item in entry["records"]
            ]

    def set(self, key: str, records: list[NormalizedMetadataRecord]) -> None:
        """Store normalized provider records in Redis and local memory with configured TTL."""
        if not records:
            return
        serialized = [r.to_cache_dict() for r in records]
        ttl = int(self._settings.metadata_cache_ttl_seconds)

        client = self._get_redis()
        if client is not None:
            try:
                client.set(key, json.dumps(serialized), ex=ttl)
            except (RedisError, OSError, ValueError):
                pass

        with self._lock:
            if len(self._memory) > 1024:
                self._memory.clear()
            self._memory[key] = {
                "expires_at": datetime.now(timezone.utc).timestamp() + ttl,
                "records": serialized,
            }


def create_metadata_providers(settings: Settings) -> list[MetadataProvider]:
    """Instantiate configured metadata providers in configured priority order."""
    available_map: dict[str, MetadataProvider] = {
        "spotify": SpotifyMetadataProvider(settings),
        "musicbrainz": MusicBrainzMetadataProvider(settings),
        "apple_music": AppleMusicMetadataProvider(settings),
    }
    ordered: list[MetadataProvider] = []
    seen: set[str] = set()
    for name in settings.metadata_providers_order:
        key = name.strip().lower()
        provider = available_map.get(key)
        if provider is not None and provider.is_available() and key not in seen:
            ordered.append(provider)
            seen.add(key)
    for key, provider in available_map.items():
        if provider.is_available() and key not in seen:
            ordered.append(provider)
            seen.add(key)
    return ordered


def _record_reliability_rank(record: NormalizedMetadataRecord) -> float:
    """Rank record trustworthiness: ISRC match > exact title/artist > fuzzy match."""
    method_bonus = 1.0 if record.match_method == "isrc" else 0.0
    source_bonus = {"spotify": 0.03, "musicbrainz": 0.02, "apple_music": 0.01}.get(
        record.source, 0.0
    )
    return method_bonus + record.match_score + source_bonus


def _snapshot_original_song_metadata(song: Song, provider_name: str | None = None) -> dict[str, Any]:
    return {
        "provider": provider_name,
        "title": song.title,
        "artist": song.artist,
        "album": song.album,
        "release_date": song.release_date,
        "label": song.label,
        "isrc": song.isrc,
        "artwork_url": song.artwork_url,
        "spotify_url": song.spotify_url,
        "apple_music_url": song.apple_music_url,
        "youtube_url": song.youtube_url,
        "song_link": song.song_link,
    }


def apply_enrichment_records_to_song(
    song: Song,
    records: list[NormalizedMetadataRecord],
) -> tuple[Song, list[dict[str, Any]]]:
    """Merge normalized provider records onto a Song without overwriting verified data."""
    if song.original_provider_metadata is None:
        song.original_provider_metadata = _snapshot_original_song_metadata(song)

    existing_meta = dict(song.enrichment_metadata or {})
    field_sources: dict[str, Any] = dict(existing_meta.get("field_sources") or {})
    conflicts: list[dict[str, Any]] = list(existing_meta.get("conflicts") or [])
    provider_timestamps: dict[str, str] = dict(existing_meta.get("provider_retrieved_at") or {})

    ranked_records = sorted(records, key=_record_reliability_rank, reverse=True)
    sources_used: list[str] = []

    for rec in ranked_records:
        if rec.source not in sources_used:
            sources_used.append(rec.source)
        provider_timestamps[rec.source] = rec.retrieved_at.isoformat()

        def _record_source(field: str) -> None:
            field_sources[field] = {
                "source": rec.source,
                "retrieved_at": rec.retrieved_at.isoformat(),
                "match_method": rec.match_method,
                "match_score": rec.match_score,
            }

        # Preserve verified recognition title/artist; only detect/log non-trivial conflicts
        if rec.isrc:
            if not song.isrc:
                song.isrc = rec.isrc
                _record_source("isrc")
            elif song.isrc.strip().upper() != rec.isrc.strip().upper():
                conflicts.append(
                    {
                        "field": "isrc",
                        "kept_value": song.isrc,
                        "ignored_value": rec.isrc,
                        "source": rec.source,
                    }
                )

        if rec.artists and not song.artists:
            song.artists = rec.artists
            _record_source("artists")

        if rec.album:
            if not song.album:
                song.album = rec.album
                _record_source("album")
            elif normalize_text_for_match(song.album) != normalize_text_for_match(rec.album):
                conflicts.append(
                    {
                        "field": "album",
                        "kept_value": song.album,
                        "ignored_value": rec.album,
                        "source": rec.source,
                    }
                )

        if rec.release_date:
            if is_more_specific_release_date(rec.release_date, song.release_date):
                song.release_date = rec.release_date
                _record_source("release_date")

        if rec.duration_ms and rec.duration_ms > 0 and song.duration_ms is None:
            song.duration_ms = rec.duration_ms
            _record_source("duration_ms")

        if rec.label and not song.label:
            song.label = rec.label
            _record_source("label")

        if rec.artwork_url and not song.artwork_url:
            song.artwork_url = rec.artwork_url
            _record_source("artwork_url")

        if rec.spotify_url and not song.spotify_url:
            song.spotify_url = rec.spotify_url
            _record_source("spotify_url")

        if rec.apple_music_url and not song.apple_music_url:
            song.apple_music_url = rec.apple_music_url
            _record_source("apple_music_url")

        if rec.youtube_url and not song.youtube_url:
            song.youtube_url = rec.youtube_url
            _record_source("youtube_url")

    now = datetime.now(timezone.utc)
    if sources_used:
        song.metadata_source = ",".join(sources_used)[:64]
    song.metadata_enriched_at = now
    song.enrichment_metadata = {
        "field_sources": field_sources,
        "provider_retrieved_at": provider_timestamps,
        "conflicts": conflicts[:20],
        "records_considered": len(ranked_records),
    }
    return song, conflicts


class MetadataEnrichmentService:
    """Coordinates provider lookups, caching, error isolation, and Song merging."""

    def __init__(
        self,
        *,
        settings: Settings,
        providers: list[MetadataProvider] | None = None,
        cache: MetadataCache | None = None,
    ) -> None:
        self._settings = settings
        self._providers = providers if providers is not None else create_metadata_providers(settings)
        self._cache = cache or MetadataCache(settings)

    def lookup_records(
        self,
        query: MetadataLookupQuery,
        *,
        force_refresh: bool = False,
    ) -> tuple[list[NormalizedMetadataRecord], bool, list[dict[str, str]]]:
        """Lookup metadata from cache or external providers without failing on partial outages."""
        cache_key = self._cache.build_key(query)
        if not force_refresh:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached, True, []

        collected: list[NormalizedMetadataRecord] = []
        provider_errors: list[dict[str, str]] = []
        current_query = query

        for provider in self._providers:
            if not provider.is_available():
                continue
            try:
                rec = provider.lookup(current_query)
            except MetadataProviderError as exc:
                logger.warning(
                    "Metadata provider '%s' failed gracefully: %s",
                    provider.name,
                    exc.message,
                )
                provider_errors.append({"provider": provider.name, "error": exc.message})
                continue
            if rec is not None:
                collected.append(rec)
                # Once an ISRC is discovered, pass it to subsequent providers for higher precision
                if not current_query.isrc and rec.isrc:
                    current_query = MetadataLookupQuery(
                        title=current_query.title,
                        artist=current_query.artist,
                        album=current_query.album or rec.album,
                        isrc=rec.isrc,
                    )

        if collected:
            self._cache.set(cache_key, collected)

        return collected, False, provider_errors

    def enrich_song(
        self,
        *,
        db: Session,
        song_id: uuid.UUID,
        force_refresh: bool = False,
    ) -> tuple[Song, bool, list[dict[str, str]]]:
        """Fetch external metadata and safely merge onto the target Song record."""
        song = db.scalar(select(Song).where(Song.id == song_id))
        if song is None:
            raise NotFoundException(
                message="Song record not found",
                error_code="SONG_NOT_FOUND",
            )

        query = MetadataLookupQuery(
            title=song.title,
            artist=song.artist,
            album=song.album,
            isrc=song.isrc,
        )
        records, cache_hit, errors = self.lookup_records(query, force_refresh=force_refresh)
        apply_enrichment_records_to_song(song, records)
        if errors:
            meta = dict(song.enrichment_metadata or {})
            meta["provider_errors"] = errors
            song.enrichment_metadata = meta

        db.commit()
        db.refresh(song)
        get_app_cache(self._settings).delete(
            AppCache.song_key(self._settings.cache_key_prefix, song.id)
        )
        return song, cache_hit, errors


def get_song_by_id(*, db: Session, song_id: uuid.UUID) -> Song:
    """Retrieve a canonical Song record by ID."""
    song = db.scalar(select(Song).where(Song.id == song_id))
    if song is None:
        raise NotFoundException(
            message="Song record not found",
            error_code="SONG_NOT_FOUND",
        )
    return song
