"""AudD music recognition provider integration."""

from typing import Any

import httpx

from app.config import Settings
from app.core.logging import get_logger
from app.recognition.base import (
    MusicRecognitionProvider,
    ProviderAuthError,
    ProviderOutageError,
    ProviderRateLimitError,
    ProviderResponseError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.recognition.schemas import NormalizedTrackMatch, ProviderRecognitionResult

logger = get_logger("recognition.audd")

_AUDD_AUTH_ERROR_CODES = {900, 901}
_AUDD_RATE_LIMIT_CODES = {902, 903}


def _parse_timecode_seconds(timecode: str | None) -> float:
    """Convert MM:SS or HH:MM:SS timecode strings to seconds when valid."""
    if not timecode:
        return 0.0
    parts = timecode.strip().split(":")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        return 0.0
    if len(nums) == 2 and all(n >= 0 for n in nums):
        return nums[0] * 60.0 + nums[1]
    if len(nums) == 3 and all(n >= 0 for n in nums):
        return nums[0] * 3600.0 + nums[1] * 60.0 + nums[2]
    return 0.0


def _clean_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _extract_artwork_url(result: dict[str, Any]) -> str | None:
    spotify = result.get("spotify")
    if isinstance(spotify, dict):
        album = spotify.get("album")
        if isinstance(album, dict):
            images = album.get("images")
            if isinstance(images, list) and images and isinstance(images[0], dict):
                url = _clean_str(images[0].get("url"))
                if url:
                    return url

    apple = result.get("apple_music")
    if isinstance(apple, dict):
        artwork = apple.get("artwork")
        if isinstance(artwork, dict):
            url = _clean_str(artwork.get("url"))
            if url:
                return url.replace("{w}", "600").replace("{h}", "600")
    return None


class AudDProvider(MusicRecognitionProvider):
    """Primary recognition provider backed by the official AudD API."""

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
        return "audd"

    @property
    def max_clip_duration_seconds(self) -> float | None:
        return self._settings.audd_max_clip_seconds

    def is_available(self) -> bool:
        token = self._settings.audd_api_token
        return token is not None and bool(token.get_secret_value().strip())

    def recognize(
        self,
        audio_bytes: bytes,
        *,
        filename: str = "sample.wav",
        mime_type: str = "audio/wav",
    ) -> ProviderRecognitionResult:
        if not self.is_available():
            raise ProviderUnavailableError(
                self.name,
                "AudD API token is not configured",
            )

        token = self._settings.audd_api_token.get_secret_value().strip()  # type: ignore[union-attr]

        try:
            response = self._post_sample(
                token=token,
                audio_bytes=audio_bytes,
                filename=filename,
                mime_type=mime_type,
            )
        except httpx.TimeoutException as exc:
            logger.warning("AudD request timed out")
            raise ProviderTimeoutError(self.name, "AudD recognition request timed out") from exc
        except httpx.RequestError as exc:
            logger.warning("AudD network error: %s", type(exc).__name__)
            raise ProviderOutageError(
                self.name,
                "Unable to reach AudD recognition service",
            ) from exc

        return self._parse_response(response)

    def _post_sample(
        self,
        *,
        token: str,
        audio_bytes: bytes,
        filename: str,
        mime_type: str,
    ) -> httpx.Response:
        form_data = {
            "api_token": token,
            "return": "apple_music,spotify",
        }
        files = {"file": (filename, audio_bytes, mime_type)}

        if self._http_client is not None:
            return self._http_client.post(
                self._settings.audd_api_url,
                data=form_data,
                files=files,
                timeout=self._settings.recognition_timeout_seconds,
            )

        with httpx.Client(timeout=self._settings.recognition_timeout_seconds) as client:
            return client.post(
                self._settings.audd_api_url,
                data=form_data,
                files=files,
            )

    def _parse_response(self, response: httpx.Response) -> ProviderRecognitionResult:
        if response.status_code in (401, 403):
            raise ProviderAuthError(self.name, "AudD rejected API credentials")
        if response.status_code == 429:
            raise ProviderRateLimitError(self.name, "AudD API rate limit exceeded")
        if response.status_code >= 500:
            raise ProviderOutageError(
                self.name,
                f"AudD service error (HTTP {response.status_code})",
            )
        if response.status_code >= 400:
            raise ProviderResponseError(
                self.name,
                f"AudD rejected request (HTTP {response.status_code})",
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderResponseError(self.name, "AudD returned invalid JSON") from exc

        if not isinstance(payload, dict) or "status" not in payload:
            raise ProviderResponseError(
                self.name,
                "AudD response missing required 'status' field",
            )

        status_value = payload.get("status")
        if status_value == "error":
            err = payload.get("error")
            err_code = err.get("error_code") if isinstance(err, dict) else None
            err_msg = _clean_str(err.get("error_message")) if isinstance(err, dict) else None
            if isinstance(err_code, int) and err_code in _AUDD_AUTH_ERROR_CODES:
                raise ProviderAuthError(self.name, "AudD API authentication failed")
            if isinstance(err_code, int) and err_code in _AUDD_RATE_LIMIT_CODES:
                raise ProviderRateLimitError(self.name, "AudD API rate limit exceeded")
            if err_msg and "authorization" in err_msg.lower():
                raise ProviderAuthError(self.name, "AudD API authentication failed")
            raise ProviderOutageError(
                self.name,
                err_msg or "AudD returned a provider error",
            )

        if status_value != "success":
            raise ProviderResponseError(
                self.name,
                f"Unexpected AudD response status: {status_value}",
            )

        result = payload.get("result")
        if result is None:
            return ProviderRecognitionResult(provider=self.name, matched=False, matches=[])

        if not isinstance(result, dict):
            raise ProviderResponseError(
                self.name,
                "AudD response 'result' must be an object or null",
            )

        title = _clean_str(result.get("title"))
        artist = _clean_str(result.get("artist"))
        if not title or not artist:
            raise ProviderResponseError(
                self.name,
                "AudD match payload missing required title or artist",
            )

        spotify_data = result.get("spotify") if isinstance(result.get("spotify"), dict) else {}
        apple_data = result.get("apple_music") if isinstance(result.get("apple_music"), dict) else {}

        spotify_urls = (
            spotify_data.get("external_urls")
            if isinstance(spotify_data.get("external_urls"), dict)
            else {}
        )
        spotify_ext_ids = (
            spotify_data.get("external_ids")
            if isinstance(spotify_data.get("external_ids"), dict)
            else {}
        )

        isrc = _clean_str(spotify_ext_ids.get("isrc")) or _clean_str(apple_data.get("isrc"))
        spotify_url = _clean_str(spotify_urls.get("spotify"))
        apple_music_url = _clean_str(apple_data.get("url"))
        song_link = _clean_str(result.get("song_link"))
        timecode = _clean_str(result.get("timecode"))

        spotify_id = _clean_str(spotify_data.get("id"))
        apple_id = _clean_str(apple_data.get("id"))
        provider_track_id = spotify_id or apple_id or song_link

        provider_metadata: dict[str, Any] = {}
        if spotify_id:
            provider_metadata["spotify_id"] = spotify_id
        if apple_id:
            provider_metadata["apple_music_id"] = apple_id
        if timecode:
            provider_metadata["timecode"] = timecode

        match = NormalizedTrackMatch(
            title=title,
            artist=artist,
            provider=self.name,
            album=_clean_str(result.get("album")),
            release_date=_clean_str(result.get("release_date")),
            label=_clean_str(result.get("label")),
            isrc=isrc,
            timecode=timecode,
            start_time=_parse_timecode_seconds(timecode),
            end_time=None,
            confidence=None,  # AudD does not provide a numeric confidence score
            provider_track_id=provider_track_id,
            artwork_url=_extract_artwork_url(result),
            spotify_url=spotify_url,
            apple_music_url=apple_music_url,
            youtube_url=None,
            song_link=song_link,
            provider_metadata=provider_metadata,
        )
        return ProviderRecognitionResult(provider=self.name, matched=True, matches=[match])
