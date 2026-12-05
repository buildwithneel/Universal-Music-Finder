"""Unit tests for metadata providers, matching rules, caching, and conflict resolution."""

from datetime import datetime, timezone
import json

import httpx
import pytest

from app.config import Settings
from app.metadata.base import (
    MetadataLookupQuery,
    MetadataRateLimitError,
    MetadataTimeoutError,
    NormalizedMetadataRecord,
    TokenIntervalLimiter,
    compute_track_match_score,
    normalize_isrc,
    normalize_text_for_match,
)
from app.metadata.musicbrainz import MusicBrainzMetadataProvider
from app.metadata.search_links import AppleMusicMetadataProvider
from app.metadata.spotify import SpotifyMetadataProvider
from app.models.song import Song
from app.services.metadata_service import (
    MetadataCache,
    MetadataEnrichmentService,
    apply_enrichment_records_to_song,
)


def test_isrc_and_text_normalization_and_matching_scores() -> None:
    """ISRC and Unicode/featuring normalization work cleanly and rank exact matches highest."""
    assert normalize_isrc(" us-rc1-23-45678 ") == "USRC12345678"
    assert normalize_isrc("invalid") is None
    assert normalize_text_for_match("Café Del Mar (feat. DJ Sun)") == "cafe del mar"

    assert compute_track_match_score(
        query_title="Get Lucky",
        query_artist="Daft Punk",
        candidate_title="Get Lucky (feat. Pharrell Williams)",
        candidate_artist="Daft Punk, Pharrell Williams",
        matched_by_isrc=False,
    ) >= 0.9

    assert compute_track_match_score(
        query_title="Wrong Song",
        query_artist="Someone Else",
        candidate_title="Totally Unrelated",
        candidate_artist="Unknown",
        matched_by_isrc=False,
    ) < 0.5


def test_spotify_provider_prefers_isrc_and_handles_rate_limit_and_timeout() -> None:
    """Spotify queries ISRC first when provided, normalizes fields, and maps 429/timeouts."""
    seen_queries: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "token" in str(request.url):
            return httpx.Response(200, json={"access_token": "tok_123", "expires_in": 3600})
        seen_queries.append(request.url.params.get("q", ""))
        return httpx.Response(
            200,
            json={
                "tracks": {
                    "items": [
                        {
                            "id": "sp1",
                            "name": "Midnight City",
                            "duration_ms": 243900,
                            "artists": [{"name": "M83"}],
                            "album": {
                                "name": "Hurry Up, We're Dreaming",
                                "release_date": "2011-10-18",
                                "images": [{"url": "https://img.example/640.jpg"}],
                            },
                            "external_ids": {"isrc": "FR22F1100250"},
                            "external_urls": {"spotify": "https://open.spotify.com/track/sp1"},
                        }
                    ]
                }
            },
        )

    settings = Settings(spotify_client_id="cid", spotify_client_secret="csecret")
    provider = SpotifyMetadataProvider(
        settings,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    assert provider.is_available() is True

    rec = provider.lookup(
        MetadataLookupQuery(title="Midnight City", artist="M83", isrc="FR-22F-11-00250")
    )
    assert rec is not None
    assert rec.match_method == "isrc"
    assert rec.isrc == "FR22F1100250"
    assert rec.duration_ms == 243900
    assert rec.artwork_url == "https://img.example/640.jpg"
    assert seen_queries == ["isrc:FR22F1100250"]

    # Rate limit mapping
    rl_provider = SpotifyMetadataProvider(
        settings,
        http_client=httpx.Client(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
                if "token" in str(r.url)
                else httpx.Response(429, json={})
            )
        ),
    )
    with pytest.raises(MetadataRateLimitError):
        rl_provider.lookup(MetadataLookupQuery(title="Song", artist="Artist"))

    # Timeout mapping
    def timeout_handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=req)

    to_provider = SpotifyMetadataProvider(
        settings,
        http_client=httpx.Client(transport=httpx.MockTransport(timeout_handler)),
    )
    with pytest.raises(MetadataTimeoutError):
        to_provider.lookup(MetadataLookupQuery(title="Song", artist="Artist"))


def test_musicbrainz_and_apple_music_providers_and_fallback_matching() -> None:
    """MusicBrainz ISRC+title fallback and Apple Music title/artist matching normalize cleanly."""
    mb_calls: list[str] = []

    def mb_handler(request: httpx.Request) -> httpx.Response:
        q = request.url.params.get("query", "")
        mb_calls.append(q)
        if q.startswith("isrc:"):
            return httpx.Response(200, json={"recordings": []})
        return httpx.Response(
            200,
            json={
                "recordings": [
                    {
                        "id": "mbid-1",
                        "title": "Blue Horizon",
                        "length": 198000,
                        "artist-credit": [{"name": "Synth Wave"}],
                        "releases": [
                            {
                                "id": "rel-1",
                                "title": "Night Drive",
                                "date": "2022-05-01",
                                "label-info": [{"label": {"name": "Retro Records"}}],
                                "cover-art-archive": {"front": True},
                            }
                        ],
                    }
                ]
            },
        )

    settings = Settings(musicbrainz_min_interval_seconds=0.0)
    mb = MusicBrainzMetadataProvider(
        settings,
        http_client=httpx.Client(transport=httpx.MockTransport(mb_handler)),
        rate_limiter=TokenIntervalLimiter(0.0),
    )
    mb_rec = mb.lookup(
        MetadataLookupQuery(title="Blue Horizon", artist="Synth Wave", isrc="USABC2200001")
    )
    assert mb_rec is not None
    assert mb_calls[0] == "isrc:USABC2200001"
    assert mb_rec.match_method == "title_artist"
    assert mb_rec.label == "Retro Records"
    assert mb_rec.artwork_url == "https://coverartarchive.org/release/rel-1/front-500"

    # Apple Music iTunes API skips mismatched hits and normalizes exact matches
    def itunes_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "wrapperType": "track",
                        "trackId": 999,
                        "trackName": "Completely Different Track",
                        "artistName": "Other Artist",
                    },
                    {
                        "wrapperType": "track",
                        "trackId": 1001,
                        "trackName": "Blue Horizon",
                        "artistName": "Synth Wave",
                        "collectionName": "Night Drive Deluxe",
                        "releaseDate": "2022-05-01T07:00:00Z",
                        "trackTimeMillis": 198500,
                        "artworkUrl100": "https://is1-ssl.mzstatic.com/100x100bb.jpg",
                        "trackViewUrl": "https://music.apple.com/us/album/blue-horizon/1001",
                    },
                ]
            },
        )

    apple = AppleMusicMetadataProvider(
        settings,
        http_client=httpx.Client(transport=httpx.MockTransport(itunes_handler)),
    )
    am_rec = apple.lookup(MetadataLookupQuery(title="Blue Horizon", artist="Synth Wave"))
    assert am_rec is not None
    assert am_rec.apple_music_url == "https://music.apple.com/us/album/blue-horizon/1001"
    assert am_rec.artwork_url == "https://is1-ssl.mzstatic.com/600x600bb.jpg"
    assert am_rec.release_date == "2022-05-01"


def test_conflict_safe_merge_and_provider_cache_isolation() -> None:
    """Original verified data is preserved, conflicts logged, partial fields enriched, and cache hit avoids API calls."""
    song = Song(
        title="Original Title",
        artist="Original Artist",
        album="Verified Album",
        release_date="2020",
        isrc="USORIG200001",
        original_provider_metadata={"provider": "audd", "album": "Verified Album", "isrc": "USORIG200001"},
    )
    now = datetime.now(timezone.utc)
    rec1 = NormalizedMetadataRecord(
        source="spotify",
        retrieved_at=now,
        match_method="isrc",
        match_score=1.0,
        title="Original Title",
        artist="Original Artist",
        artists=["Original Artist", "Featured Guest"],
        album="Conflicting Reissue Album",
        release_date="2020-04-12",  # more specific than "2020" -> upgrades cleanly
        duration_ms=215000,
        label=None,
        isrc="USCONF999999",  # conflicting ISRC -> ignored, logged
        artwork_url="https://img.example/cover.jpg",
        spotify_url="https://open.spotify.com/track/xyz",
    )
    rec2 = NormalizedMetadataRecord(
        source="musicbrainz",
        retrieved_at=now,
        match_method="title_artist",
        match_score=0.92,
        label="Verified Label",
    )

    updated, conflicts = apply_enrichment_records_to_song(song, [rec2, rec1])
    assert updated.album == "Verified Album"
    assert updated.isrc == "USORIG200001"
    assert updated.release_date == "2020-04-12"
    assert updated.duration_ms == 215000
    assert updated.label == "Verified Label"
    assert updated.artists == ["Original Artist", "Featured Guest"]
    assert updated.metadata_source == "spotify,musicbrainz"
    assert updated.original_provider_metadata["album"] == "Verified Album"
    assert {c["field"] for c in conflicts} == {"isrc", "album"}

    # Cache hit avoids repeated provider network calls & tolerates failing first provider
    class _FailingProvider:
        name = "spotify"
        calls = 0

        def is_available(self) -> bool:
            return True

        def lookup(self, query):
            self.calls += 1
            raise MetadataRateLimitError("spotify", "rate limited")

    class _WorkingProvider:
        name = "musicbrainz"
        calls = 0

        def is_available(self) -> bool:
            return True

        def lookup(self, query):
            self.calls += 1
            return rec2

    settings = Settings(redis_url="redis://127.0.0.1:65499/0")  # force in-memory cache fallback
    cache = MetadataCache(settings)
    failing = _FailingProvider()
    working = _WorkingProvider()
    svc = MetadataEnrichmentService(settings=settings, providers=[failing, working], cache=cache)  # type: ignore[list-item]

    recs1, hit1, errs1 = svc.lookup_records(MetadataLookupQuery(title="Original Title", artist="Original Artist"))
    assert hit1 is False
    assert len(recs1) == 1
    assert len(errs1) == 1
    assert working.calls == 1

    recs2, hit2, _ = svc.lookup_records(MetadataLookupQuery(title="Original Title", artist="Original Artist"))
    assert hit2 is True
    assert len(recs2) == 1
    assert working.calls == 1  # cached!
