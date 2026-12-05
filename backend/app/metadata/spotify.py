"""Spotify Web API Client Credentials metadata enrichment provider."""

from datetime import datetime, timezone
import threading
import time
from typing import Any

import httpx

from app.config import Settings
from app.core.logging import get_logger
from app.metadata.base import (
    MetadataAuthError,
    MetadataLookupQuery,
    MetadataProvider,
    MetadataProviderError,
    MetadataRateLimitError,
    MetadataTimeoutError,
    MetadataUnavailableError,
    NormalizedMetadataRecord,
    clean_str,
    compute_track_match_score,
    normalize_isrc,
)

logger = get_logger("metadata.spotify")


class SpotifyMetadataProvider(MetadataProvider):
    """Enriches track metadata via the official Spotify Web API."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._settings = settings
        self._http_client = http_client
        self._token_lock = threading.Lock()
        self._access_token: str | None = None
        self._token_expires_monotonic: float = 0.0

    @property
    def name(self) -> str:
        return "spotify"

    def is_available(self) -> bool:
        client_id = clean_str(self._settings.spotify_client_id)
        secret = self._settings.spotify_client_secret
        return bool(client_id and secret is not None and secret.get_secret_value().strip())

    def _get_access_token(self) -> str:
        with self._token_lock:
            now = time.monotonic()
            if self._access_token and now < self._token_expires_monotonic - 30.0:
                return self._access_token

            client_id = clean_str(self._settings.spotify_client_id) or ""
            secret = (
                self._settings.spotify_client_secret.get_secret_value().strip()
                if self._settings.spotify_client_secret is not None
                else ""
            )
            data = {"grant_type": "client_credentials"}
            try:
                if self._http_client is not None:
                    resp = self._http_client.post(
                        self._settings.spotify_accounts_url,
                        data=data,
                        auth=(client_id, secret),
                        timeout=self._settings.metadata_request_timeout_seconds,
                    )
                else:
                    with httpx.Client(timeout=self._settings.metadata_request_timeout_seconds) as client:
                        resp = client.post(
                            self._settings.spotify_accounts_url,
                            data=data,
                            auth=(client_id, secret),
                        )
            except httpx.TimeoutException as exc:
                raise MetadataTimeoutError(self.name, "Spotify token request timed out") from exc
            except httpx.RequestError as exc:
                raise MetadataUnavailableError(self.name, "Unable to reach Spotify auth service") from exc

            if resp.status_code in (400, 401, 403):
                raise MetadataAuthError(self.name, "Spotify rejected client credentials")
            if resp.status_code == 429:
                raise MetadataRateLimitError(self.name, "Spotify auth rate limit exceeded")
            if resp.status_code >= 500:
                raise MetadataUnavailableError(self.name, "Spotify auth service error")

            payload = resp.json()
            token = clean_str(payload.get("access_token"))
            if not token:
                raise MetadataUnavailableError(self.name, "Spotify token response missing access_token")
            expires_in = float(payload.get("expires_in", 3600))
            self._access_token = token
            self._token_expires_monotonic = now + max(60.0, expires_in)
            return token

    def _search_tracks(self, q: str, *, limit: int = 5) -> list[dict[str, Any]]:
        token = self._get_access_token()
        url = f"{self._settings.spotify_api_url.rstrip('/')}/search"
        headers = {"Authorization": f"Bearer {token}"}
        params = {"q": q, "type": "track", "limit": limit}
        try:
            if self._http_client is not None:
                resp = self._http_client.get(
                    url,
                    params=params,
                    headers=headers,
                    timeout=self._settings.metadata_request_timeout_seconds,
                )
            else:
                with httpx.Client(timeout=self._settings.metadata_request_timeout_seconds) as client:
                    resp = client.get(url, params=params, headers=headers)
        except httpx.TimeoutException as exc:
            raise MetadataTimeoutError(self.name, "Spotify search timed out") from exc
        except httpx.RequestError as exc:
            raise MetadataUnavailableError(self.name, "Unable to reach Spotify Web API") from exc

        if resp.status_code == 401:
            with self._token_lock:
                self._access_token = None
            raise MetadataAuthError(self.name, "Spotify API token rejected")
        if resp.status_code == 429:
            raise MetadataRateLimitError(self.name, "Spotify Web API rate limit exceeded")
        if resp.status_code >= 500:
            raise MetadataUnavailableError(
                self.name,
                f"Spotify Web API unavailable (HTTP {resp.status_code})",
            )
        if resp.status_code >= 400:
            raise MetadataProviderError(
                self.name,
                f"Spotify rejected search request (HTTP {resp.status_code})",
                recoverable=False,
            )

        payload = resp.json()
        tracks_obj = payload.get("tracks") if isinstance(payload, dict) else None
        items = tracks_obj.get("items") if isinstance(tracks_obj, dict) else None
        return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []

    def _normalize_track(
        self,
        item: dict[str, Any],
        *,
        query: MetadataLookupQuery,
        matched_by_isrc: bool,
    ) -> NormalizedMetadataRecord | None:
        title = clean_str(item.get("name"))
        raw_artists = item.get("artists") if isinstance(item.get("artists"), list) else []
        artists = [clean_str(a.get("name")) for a in raw_artists if isinstance(a, dict)]
        artists_clean = [a for a in artists if a]
        artist_str = ", ".join(artists_clean) if artists_clean else None

        score = compute_track_match_score(
            query_title=query.title,
            query_artist=query.artist,
            candidate_title=title,
            candidate_artist=artist_str,
            matched_by_isrc=matched_by_isrc,
        )
        if not matched_by_isrc and score < 0.72:
            return None

        album_obj = item.get("album") if isinstance(item.get("album"), dict) else {}
        images = album_obj.get("images") if isinstance(album_obj.get("images"), list) else []
        artwork_url: str | None = None
        if images and isinstance(images[0], dict):
            artwork_url = clean_str(images[0].get("url"))

        ext_ids = item.get("external_ids") if isinstance(item.get("external_ids"), dict) else {}
        ext_urls = item.get("external_urls") if isinstance(item.get("external_urls"), dict) else {}
        raw_dur = item.get("duration_ms")
        duration_ms = int(raw_dur) if isinstance(raw_dur, (int, float)) and raw_dur > 0 else None

        return NormalizedMetadataRecord(
            source=self.name,
            retrieved_at=datetime.now(timezone.utc),
            match_method="isrc" if matched_by_isrc else "title_artist",
            match_score=score,
            title=title,
            artist=artist_str,
            artists=artists_clean,
            album=clean_str(album_obj.get("name")),
            release_date=clean_str(album_obj.get("release_date")),
            duration_ms=duration_ms,
            label=clean_str(album_obj.get("label")),
            isrc=normalize_isrc(ext_ids.get("isrc")),
            artwork_url=artwork_url,
            spotify_url=clean_str(ext_urls.get("spotify")),
            provider_payload={
                "spotify_id": clean_str(item.get("id")),
                "popularity": item.get("popularity"),
            },
        )

    def lookup(self, query: MetadataLookupQuery) -> NormalizedMetadataRecord | None:
        if not self.is_available():
            return None

        normalized_isrc = normalize_isrc(query.isrc)
        if normalized_isrc:
            items = self._search_tracks(f"isrc:{normalized_isrc}", limit=5)
            for item in items:
                record = self._normalize_track(item, query=query, matched_by_isrc=True)
                if record is not None:
                    return record

        items = self._search_tracks(f"track:{query.title} artist:{query.artist}", limit=5)
        best: NormalizedMetadataRecord | None = None
        for item in items:
            candidate = self._normalize_track(item, query=query, matched_by_isrc=False)
            if candidate is not None and (best is None or candidate.match_score > best.match_score):
                best = candidate
        return best
