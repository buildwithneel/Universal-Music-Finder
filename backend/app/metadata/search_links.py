"""Official iTunes Search JSON API provider for Apple Music links and catalog metadata."""

from datetime import datetime, timezone
from typing import Any

import httpx

from app.config import Settings
from app.core.logging import get_logger
from app.metadata.base import (
    MetadataLookupQuery,
    MetadataProvider,
    MetadataProviderError,
    MetadataRateLimitError,
    MetadataTimeoutError,
    MetadataUnavailableError,
    NormalizedMetadataRecord,
    clean_str,
    compute_track_match_score,
)

logger = get_logger("metadata.apple_music")


class AppleMusicMetadataProvider(MetadataProvider):
    """Enriches Apple Music links and track metadata via the public iTunes Search JSON API."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._settings = settings
        self._http_client = http_client

    @property
    def name(self) -> str:
        return "apple_music"

    def is_available(self) -> bool:
        return bool(self._settings.apple_music_enabled)

    def _normalize_item(
        self,
        item: dict[str, Any],
        *,
        query: MetadataLookupQuery,
    ) -> NormalizedMetadataRecord | None:
        if item.get("wrapperType") not in (None, "track"):
            return None
        title = clean_str(item.get("trackName"))
        artist = clean_str(item.get("artistName"))
        score = compute_track_match_score(
            query_title=query.title,
            query_artist=query.artist,
            candidate_title=title,
            candidate_artist=artist,
            matched_by_isrc=False,
        )
        if score < 0.72:
            return None

        raw_art = clean_str(item.get("artworkUrl100"))
        artwork_url = raw_art.replace("100x100bb", "600x600bb") if raw_art else None

        raw_rel = clean_str(item.get("releaseDate"))
        release_date = raw_rel[:10] if raw_rel and len(raw_rel) >= 10 else raw_rel

        raw_dur = item.get("trackTimeMillis")
        duration_ms = int(raw_dur) if isinstance(raw_dur, (int, float)) and raw_dur > 0 else None

        return NormalizedMetadataRecord(
            source=self.name,
            retrieved_at=datetime.now(timezone.utc),
            match_method="title_artist",
            match_score=score,
            title=title,
            artist=artist,
            artists=[artist] if artist else [],
            album=clean_str(item.get("collectionName")),
            release_date=release_date,
            duration_ms=duration_ms,
            artwork_url=artwork_url,
            apple_music_url=clean_str(item.get("trackViewUrl")),
            provider_payload={
                "itunes_track_id": item.get("trackId"),
                "collection_id": item.get("collectionId"),
                "country": item.get("country"),
            },
        )

    def lookup(self, query: MetadataLookupQuery) -> NormalizedMetadataRecord | None:
        if not self.is_available():
            return None

        url = f"{self._settings.apple_music_search_url.rstrip('/')}/search"
        params = {
            "term": f"{query.title} {query.artist}",
            "media": "music",
            "entity": "song",
            "country": self._settings.apple_music_storefront,
            "limit": 5,
        }
        try:
            if self._http_client is not None:
                resp = self._http_client.get(
                    url,
                    params=params,
                    timeout=self._settings.metadata_request_timeout_seconds,
                )
            else:
                with httpx.Client(timeout=self._settings.metadata_request_timeout_seconds) as client:
                    resp = client.get(url, params=params)
        except httpx.TimeoutException as exc:
            raise MetadataTimeoutError(self.name, "Apple Music lookup timed out") from exc
        except httpx.RequestError as exc:
            raise MetadataUnavailableError(self.name, "Unable to reach iTunes Search API") from exc

        if resp.status_code == 429:
            raise MetadataRateLimitError(self.name, "Apple Music lookup rate limit exceeded")
        if resp.status_code >= 500:
            raise MetadataUnavailableError(
                self.name,
                f"Apple Music lookup unavailable (HTTP {resp.status_code})",
            )
        if resp.status_code >= 400:
            raise MetadataProviderError(
                self.name,
                f"Apple Music lookup rejected (HTTP {resp.status_code})",
                recoverable=False,
            )

        payload = resp.json()
        results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(results, list):
            return None

        best: NormalizedMetadataRecord | None = None
        for item in results:
            if not isinstance(item, dict):
                continue
            candidate = self._normalize_item(item, query=query)
            if candidate is not None and (best is None or candidate.match_score > best.match_score):
                best = candidate
        return best
