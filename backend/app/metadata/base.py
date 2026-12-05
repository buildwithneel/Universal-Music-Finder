"""Provider-independent metadata interfaces, normalization utilities, and rate limiter."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from difflib import SequenceMatcher
import re
import threading
import time
from typing import Any, Literal
import unicodedata


def clean_str(value: Any) -> str | None:
    """Trim empty or whitespace-only metadata values to None."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def normalize_isrc(value: str | None) -> str | None:
    """Normalize ISRC values by removing hyphens/spaces and uppercasing."""
    cleaned = clean_str(value)
    if not cleaned:
        return None
    compact = re.sub(r"[\s\-]+", "", cleaned).upper()
    if re.fullmatch(r"[A-Z]{2}[A-Z0-9]{3}\d{7}", compact):
        return compact
    return None


_PAREN_FEAT_RE = re.compile(r"\s*[\(\[](?:feat\.|ft\.|featuring)[^\)\]]*[\)\]]", re.IGNORECASE)
_FEAT_SUFFIX_RE = re.compile(r"\s+(?:feat\.|ft\.|featuring)\s+.*$", re.IGNORECASE)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9\s]+")


def normalize_text_for_match(value: str | None) -> str:
    """Fold Unicode accents, lowercase, remove featuring clauses and punctuation."""
    if not value:
        return ""
    decomposed = unicodedata.normalize("NFKD", value)
    ascii_text = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    stripped = _PAREN_FEAT_RE.sub("", ascii_text)
    stripped = _FEAT_SUFFIX_RE.sub("", stripped)
    cleaned = _NON_ALNUM_RE.sub(" ", stripped.lower())
    return " ".join(cleaned.split())


def compute_track_match_score(
    *,
    query_title: str,
    query_artist: str,
    candidate_title: str | None,
    candidate_artist: str | None,
    matched_by_isrc: bool = False,
) -> float:
    """Score similarity [0.0, 1.0] between a queried song and a provider candidate."""
    if matched_by_isrc:
        return 1.0

    qt = normalize_text_for_match(query_title)
    qa = normalize_text_for_match(query_artist)
    ct = normalize_text_for_match(candidate_title)
    ca = normalize_text_for_match(candidate_artist)

    if not qt or not ct:
        return 0.0

    title_sim = 1.0 if qt == ct else SequenceMatcher(None, qt, ct).ratio()
    if not qa or not ca:
        return round(0.65 * title_sim, 4)

    # Support multi-artist containment ("Daft Punk, Pharrell Williams" vs "Daft Punk")
    if qa == ca or qa in ca or ca in qa:
        artist_sim = 1.0
    else:
        artist_sim = SequenceMatcher(None, qa, ca).ratio()

    return round((0.6 * title_sim) + (0.4 * artist_sim), 4)


def is_more_specific_release_date(candidate: str | None, existing: str | None) -> bool:
    """Return True when candidate date provides finer granularity (e.g. YYYY-MM-DD > YYYY)."""
    cand = clean_str(candidate)
    if not cand:
        return False
    ext = clean_str(existing)
    if not ext:
        return True
    return len(cand) > len(ext)


class TokenIntervalLimiter:
    """Thread-safe minimum-interval rate limiter respecting provider request limits."""

    def __init__(self, min_interval_seconds: float) -> None:
        self._min_interval = max(0.0, float(min_interval_seconds))
        self._lock = threading.Lock()
        self._last_request_monotonic: float = 0.0

    def acquire(self) -> None:
        """Sleep briefly if needed so consecutive calls obey min_interval_seconds."""
        if self._min_interval <= 0:
            return
        with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_request_monotonic
            wait_for = self._min_interval - elapsed
            if wait_for > 0:
                time.sleep(wait_for)
            self._last_request_monotonic = time.monotonic()


class MetadataProviderError(Exception):
    """Structured base error raised by metadata enrichment providers."""

    def __init__(self, provider: str, message: str, *, recoverable: bool = True) -> None:
        super().__init__(message)
        self.provider = provider
        self.message = message
        self.recoverable = recoverable


class MetadataRateLimitError(MetadataProviderError):
    """Raised when an external metadata API returns HTTP 429 or throttles requests."""


class MetadataTimeoutError(MetadataProviderError):
    """Raised when an external metadata API call exceeds timeout bounds."""


class MetadataAuthError(MetadataProviderError):
    """Raised when metadata provider credentials are rejected."""

    def __init__(self, provider: str, message: str) -> None:
        super().__init__(provider, message, recoverable=False)


class MetadataUnavailableError(MetadataProviderError):
    """Raised on network or upstream 5xx errors from a metadata provider."""


@dataclass(frozen=True)
class MetadataLookupQuery:
    """Canonical query inputs derived from recognition matches or stored Song records."""

    title: str
    artist: str
    album: str | None = None
    isrc: str | None = None


@dataclass(frozen=True)
class NormalizedMetadataRecord:
    """Provider-independent enriched track metadata with source & match provenance."""

    source: str
    retrieved_at: datetime
    match_method: Literal["isrc", "title_artist"]
    match_score: float
    title: str | None = None
    artist: str | None = None
    artists: list[str] = field(default_factory=list)
    album: str | None = None
    release_date: str | None = None
    duration_ms: int | None = None
    label: str | None = None
    isrc: str | None = None
    artwork_url: str | None = None
    spotify_url: str | None = None
    apple_music_url: str | None = None
    youtube_url: str | None = None
    musicbrainz_id: str | None = None
    provider_payload: dict[str, Any] = field(default_factory=dict)

    def to_cache_dict(self) -> dict[str, Any]:
        """Serialize normalized metadata to JSON-safe dictionary for Redis caching."""
        return {
            "source": self.source,
            "retrieved_at": self.retrieved_at.isoformat(),
            "match_method": self.match_method,
            "match_score": self.match_score,
            "title": self.title,
            "artist": self.artist,
            "artists": list(self.artists),
            "album": self.album,
            "release_date": self.release_date,
            "duration_ms": self.duration_ms,
            "label": self.label,
            "isrc": self.isrc,
            "artwork_url": self.artwork_url,
            "spotify_url": self.spotify_url,
            "apple_music_url": self.apple_music_url,
            "youtube_url": self.youtube_url,
            "musicbrainz_id": self.musicbrainz_id,
            "provider_payload": dict(self.provider_payload),
        }

    @classmethod
    def from_cache_dict(cls, data: dict[str, Any]) -> "NormalizedMetadataRecord":
        """Reconstruct NormalizedMetadataRecord from cached JSON dictionary."""
        raw_dt = data.get("retrieved_at")
        parsed_dt = (
            datetime.fromisoformat(raw_dt)
            if isinstance(raw_dt, str)
            else datetime.now(timezone.utc)
        )
        return cls(
            source=str(data["source"]),
            retrieved_at=parsed_dt,
            match_method=data["match_method"],
            match_score=float(data.get("match_score", 0.0)),
            title=clean_str(data.get("title")),
            artist=clean_str(data.get("artist")),
            artists=[str(a) for a in data.get("artists", []) if str(a).strip()],
            album=clean_str(data.get("album")),
            release_date=clean_str(data.get("release_date")),
            duration_ms=data.get("duration_ms"),
            label=clean_str(data.get("label")),
            isrc=normalize_isrc(data.get("isrc")),
            artwork_url=clean_str(data.get("artwork_url")),
            spotify_url=clean_str(data.get("spotify_url")),
            apple_music_url=clean_str(data.get("apple_music_url")),
            youtube_url=clean_str(data.get("youtube_url")),
            musicbrainz_id=clean_str(data.get("musicbrainz_id")),
            provider_payload=dict(data.get("provider_payload") or {}),
        )


class MetadataProvider(ABC):
    """Provider-independent interface for enriching canonical Song metadata."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Canonical provider identifier (e.g., 'musicbrainz', 'spotify', 'apple_music')."""

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if this provider is enabled and has required credentials."""

    @abstractmethod
    def lookup(self, query: MetadataLookupQuery) -> NormalizedMetadataRecord | None:
        """Look up metadata preferring ISRC when present and title/artist otherwise."""
