"""MusicBrainz WS/2 JSON metadata provider obeying public rate limits and User-Agent rules."""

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
    TokenIntervalLimiter,
    clean_str,
    compute_track_match_score,
    normalize_isrc,
)

logger = get_logger("metadata.musicbrainz")


class MusicBrainzMetadataProvider(MetadataProvider):
    """Enriches track metadata via the official MusicBrainz JSON web service."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.Client | None = None,
        rate_limiter: TokenIntervalLimiter | None = None,
    ) -> None:
        self._settings = settings
        self._http_client = http_client
        self._limiter = rate_limiter or TokenIntervalLimiter(settings.musicbrainz_min_interval_seconds)

    @property
    def name(self) -> str:
        return "musicbrainz"

    def is_available(self) -> bool:
        return bool(self._settings.musicbrainz_enabled and self._settings.musicbrainz_user_agent.strip())

    def _get_json(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        self._limiter.acquire()
        base_url = self._settings.musicbrainz_api_url.rstrip("/")
        url = f"{base_url}/{path.lstrip('/')}"
        headers = {
            "User-Agent": self._settings.musicbrainz_user_agent.strip(),
            "Accept": "application/json",
        }
        try:
            if self._http_client is not None:
                response = self._http_client.get(
                    url,
                    params=params,
                    headers=headers,
                    timeout=self._settings.metadata_request_timeout_seconds,
                )
            else:
                with httpx.Client(timeout=self._settings.metadata_request_timeout_seconds) as client:
                    response = client.get(url, params=params, headers=headers)
        except httpx.TimeoutException as exc:
            raise MetadataTimeoutError(self.name, "MusicBrainz lookup timed out") from exc
        except httpx.RequestError as exc:
            raise MetadataUnavailableError(
                self.name,
                f"MusicBrainz network error: {type(exc).__name__}",
            ) from exc

        if response.status_code in (429, 503):
            raise MetadataRateLimitError(self.name, "MusicBrainz rate limit exceeded")
        if response.status_code >= 500:
            raise MetadataUnavailableError(
                self.name,
                f"MusicBrainz service unavailable (HTTP {response.status_code})",
            )
        if response.status_code >= 400:
            raise MetadataProviderError(
                self.name,
                f"MusicBrainz rejected query (HTTP {response.status_code})",
                recoverable=False,
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise MetadataUnavailableError(self.name, "Invalid JSON from MusicBrainz") from exc
        if not isinstance(payload, dict):
            raise MetadataUnavailableError(self.name, "Unexpected payload format from MusicBrainz")
        return payload

    def _normalize_recording(
        self,
        rec: dict[str, Any],
        *,
        query: MetadataLookupQuery,
        matched_by_isrc: bool,
        resolved_isrc: str | None,
    ) -> NormalizedMetadataRecord | None:
        title = clean_str(rec.get("title"))
        credits = rec.get("artist-credit")
        artists: list[str] = []
        if isinstance(credits, list):
            for entry in credits:
                if not isinstance(entry, dict):
                    continue
                artist_obj = entry.get("artist") if isinstance(entry.get("artist"), dict) else {}
                name = clean_str(entry.get("name")) or clean_str(artist_obj.get("name"))
                if name and name not in artists:
                    artists.append(name)

        artist_str = ", ".join(artists) if artists else None
        score = compute_track_match_score(
            query_title=query.title,
            query_artist=query.artist,
            candidate_title=title,
            candidate_artist=artist_str,
            matched_by_isrc=matched_by_isrc,
        )
        if not matched_by_isrc and score < 0.72:
            return None

        releases = rec.get("releases") if isinstance(rec.get("releases"), list) else []
        album: str | None = None
        release_date: str | None = None
        label_name: str | None = None
        artwork_url: str | None = None

        for rel in releases:
            if not isinstance(rel, dict):
                continue
            rel_title = clean_str(rel.get("title"))
            if rel_title and not album:
                album = rel_title
            rel_date = clean_str(rel.get("date"))
            if rel_date and (release_date is None or len(rel_date) > len(release_date)):
                release_date = rel_date

            label_infos = rel.get("label-info") if isinstance(rel.get("label-info"), list) else []
            if not label_name:
                for info in label_infos:
                    if isinstance(info, dict) and isinstance(info.get("label"), dict):
                        lbl = clean_str(info["label"].get("name"))
                        if lbl:
                            label_name = lbl
                            break

            rel_id = clean_str(rel.get("id"))
            caa = rel.get("cover-art-archive") if isinstance(rel.get("cover-art-archive"), dict) else {}
            if not artwork_url and rel_id and caa.get("front") is True:
                base_caa = self._settings.musicbrainz_cover_art_url.rstrip("/")
                artwork_url = f"{base_caa}/release/{rel_id}/front-500"

        raw_len = rec.get("length")
        duration_ms = int(raw_len) if isinstance(raw_len, (int, float)) and raw_len > 0 else None

        isrcs = rec.get("isrcs") if isinstance(rec.get("isrcs"), list) else []
        first_isrc = resolved_isrc or (normalize_isrc(isrcs[0]) if isrcs else None)
        mbid = clean_str(rec.get("id"))

        return NormalizedMetadataRecord(
            source=self.name,
            retrieved_at=datetime.now(timezone.utc),
            match_method="isrc" if matched_by_isrc else "title_artist",
            match_score=score,
            title=title,
            artist=artist_str,
            artists=artists,
            album=album,
            release_date=release_date,
            duration_ms=duration_ms,
            label=label_name,
            isrc=first_isrc,
            artwork_url=artwork_url,
            musicbrainz_id=mbid,
            provider_payload={
                "recording_mbid": mbid,
                "release_count": len(releases),
            },
        )

    def lookup(self, query: MetadataLookupQuery) -> NormalizedMetadataRecord | None:
        if not self.is_available():
            return None

        normalized_isrc = normalize_isrc(query.isrc)
        if normalized_isrc:
            payload = self._get_json(
                "/recording",
                params={"query": f"isrc:{normalized_isrc}", "fmt": "json", "limit": 5},
            )
            recordings = payload.get("recordings") if isinstance(payload.get("recordings"), list) else []
            for rec in recordings:
                if not isinstance(rec, dict):
                    continue
                record = self._normalize_recording(
                    rec,
                    query=query,
                    matched_by_isrc=True,
                    resolved_isrc=normalized_isrc,
                )
                if record is not None:
                    return record

        escaped_title = query.title.replace('"', "").strip()
        escaped_artist = query.artist.replace('"', "").strip()
        lucene_query = f'recording:"{escaped_title}" AND artist:"{escaped_artist}"'
        payload = self._get_json(
            "/recording",
            params={"query": lucene_query, "fmt": "json", "limit": 5},
        )
        recordings = payload.get("recordings") if isinstance(payload.get("recordings"), list) else []
        best: NormalizedMetadataRecord | None = None
        for rec in recordings:
            if not isinstance(rec, dict):
                continue
            candidate = self._normalize_recording(
                rec,
                query=query,
                matched_by_isrc=False,
                resolved_isrc=normalized_isrc,
            )
            if candidate is not None and (best is None or candidate.match_score > best.match_score):
                best = candidate
        return best
