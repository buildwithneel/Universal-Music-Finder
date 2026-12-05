"""Normalized internal schemas shared across music recognition providers."""

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class NormalizedTrackMatch:
    """Provider-independent representation of a recognized track."""

    title: str
    artist: str
    provider: str
    album: str | None = None
    release_date: str | None = None
    label: str | None = None
    isrc: str | None = None
    timecode: str | None = None
    start_time: float = 0.0
    end_time: float | None = None
    segment_start_time: float | None = None
    segment_end_time: float | None = None
    confidence: float | None = None
    provider_track_id: str | None = None
    artwork_url: str | None = None
    spotify_url: str | None = None
    apple_music_url: str | None = None
    youtube_url: str | None = None
    song_link: str | None = None
    provider_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProviderRecognitionResult:
    """Result returned by a single recognition provider call."""

    provider: str
    matched: bool
    matches: list[NormalizedTrackMatch] = field(default_factory=list)


@dataclass(frozen=True)
class RecognitionEngineOutcome:
    """Final outcome produced by a single-sample recognition engine call."""

    status: str  # "matched" or "no_match"
    provider: str
    matches: list[NormalizedTrackMatch] = field(default_factory=list)
    fallback_used: bool = False


@dataclass(frozen=True)
class MultiSegmentRecognitionOutcome:
    """Aggregated outcome across all processed audio segments."""

    status: str  # "matched" or "no_match"
    provider: str | None
    matches: list[NormalizedTrackMatch] = field(default_factory=list)
    total_segments: int = 0
    processed_segments: int = 0
    failed_segments: int = 0
    skipped_segments: int = 0
    fallback_used: bool = False
    classification_summary: dict[str, Any] | None = None
