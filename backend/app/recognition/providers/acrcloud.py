"""ACRCloud music recognition provider integration."""

import base64
import hashlib
import hmac
import time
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

logger = get_logger("recognition.acrcloud")

_ACR_NO_MATCH_CODE = 1001
_ACR_AUTH_CODES = {3001, 3002, 3014}
_ACR_RATE_LIMIT_CODES = {2005, 3003, 3015}


def _clean_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


class ACRCloudProvider(MusicRecognitionProvider):
    """Secondary recognition provider using the official ACRCloud v1 Identify API."""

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
        return "acrcloud"

    @property
    def max_clip_duration_seconds(self) -> float | None:
        return self._settings.acrcloud_max_clip_seconds

    def is_available(self) -> bool:
        host = _clean_str(self._settings.acrcloud_host)
        key = self._settings.acrcloud_access_key
        secret = self._settings.acrcloud_access_secret
        return bool(
            host
            and key is not None
            and key.get_secret_value().strip()
            and secret is not None
            and secret.get_secret_value().strip()
        )

    def _build_url(self) -> str:
        host = str(self._settings.acrcloud_host).strip().rstrip("/")
        endpoint = self._settings.acrcloud_endpoint.strip()
        if not endpoint.startswith("/"):
            endpoint = f"/{endpoint}"
        if host.startswith(("http://", "https://")):
            return f"{host}{endpoint}"
        return f"https://{host}{endpoint}"

    def _sign_request(self, *, access_key: str, access_secret: str, timestamp: str) -> str:
        endpoint = self._settings.acrcloud_endpoint.strip()
        if not endpoint.startswith("/"):
            endpoint = f"/{endpoint}"
        string_to_sign = "\n".join(
            ["POST", endpoint, access_key, "audio", "1", timestamp]
        )
        digest = hmac.new(
            access_secret.encode("utf-8"),
            string_to_sign.encode("utf-8"),
            hashlib.sha1,
        ).digest()
        return base64.b64encode(digest).decode("utf-8")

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
                "ACRCloud host or credentials are not configured",
            )

        access_key = self._settings.acrcloud_access_key.get_secret_value().strip()  # type: ignore[union-attr]
        access_secret = self._settings.acrcloud_access_secret.get_secret_value().strip()  # type: ignore[union-attr]
        timestamp = str(int(time.time()))
        signature = self._sign_request(
            access_key=access_key,
            access_secret=access_secret,
            timestamp=timestamp,
        )

        form_data = {
            "access_key": access_key,
            "sample_bytes": str(len(audio_bytes)),
            "timestamp": timestamp,
            "signature": signature,
            "data_type": "audio",
            "signature_version": "1",
        }
        files = {"sample": (filename, audio_bytes, mime_type)}
        url = self._build_url()

        try:
            if self._http_client is not None:
                response = self._http_client.post(
                    url,
                    data=form_data,
                    files=files,
                    timeout=self._settings.recognition_timeout_seconds,
                )
            else:
                with httpx.Client(timeout=self._settings.recognition_timeout_seconds) as client:
                    response = client.post(url, data=form_data, files=files)
        except httpx.TimeoutException as exc:
            logger.warning("ACRCloud request timed out")
            raise ProviderTimeoutError(
                self.name,
                "ACRCloud recognition request timed out",
            ) from exc
        except httpx.RequestError as exc:
            logger.warning("ACRCloud network error: %s", type(exc).__name__)
            raise ProviderOutageError(
                self.name,
                "Unable to reach ACRCloud recognition service",
            ) from exc

        return self._parse_response(response)

    def _parse_response(self, response: httpx.Response) -> ProviderRecognitionResult:
        if response.status_code in (401, 403):
            raise ProviderAuthError(self.name, "ACRCloud rejected API credentials")
        if response.status_code == 429:
            raise ProviderRateLimitError(self.name, "ACRCloud rate limit exceeded")
        if response.status_code >= 500:
            raise ProviderOutageError(
                self.name,
                f"ACRCloud service error (HTTP {response.status_code})",
            )
        if response.status_code >= 400:
            raise ProviderResponseError(
                self.name,
                f"ACRCloud rejected request (HTTP {response.status_code})",
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderResponseError(self.name, "ACRCloud returned invalid JSON") from exc

        if not isinstance(payload, dict) or not isinstance(payload.get("status"), dict):
            raise ProviderResponseError(
                self.name,
                "ACRCloud response missing required 'status' object",
            )

        status_obj = payload["status"]
        code = status_obj.get("code")
        if not isinstance(code, int):
            raise ProviderResponseError(
                self.name,
                "ACRCloud response status code must be an integer",
            )

        if code == _ACR_NO_MATCH_CODE:
            return ProviderRecognitionResult(provider=self.name, matched=False, matches=[])
        if code in _ACR_AUTH_CODES:
            raise ProviderAuthError(self.name, "ACRCloud authentication failed")
        if code in _ACR_RATE_LIMIT_CODES:
            raise ProviderRateLimitError(self.name, "ACRCloud rate or quota limit exceeded")
        if code != 0:
            msg = _clean_str(status_obj.get("msg")) or f"ACRCloud error code {code}"
            raise ProviderOutageError(self.name, msg)

        metadata = payload.get("metadata")
        music_items = metadata.get("music") if isinstance(metadata, dict) else None
        if not isinstance(music_items, list) or not music_items:
            raise ProviderResponseError(
                self.name,
                "ACRCloud reported success without music match entries",
            )

        matches: list[NormalizedTrackMatch] = []
        for item in music_items:
            if not isinstance(item, dict):
                continue
            title = _clean_str(item.get("title"))
            artists = item.get("artists")
            artist_names = [
                _clean_str(a.get("name"))
                for a in (artists if isinstance(artists, list) else [])
                if isinstance(a, dict) and _clean_str(a.get("name"))
            ]
            artist = ", ".join(name for name in artist_names if name) if artist_names else None
            if not title or not artist:
                continue

            album_obj = item.get("album") if isinstance(item.get("album"), dict) else {}
            ext_ids = (
                item.get("external_ids")
                if isinstance(item.get("external_ids"), dict)
                else {}
            )
            ext_meta = (
                item.get("external_metadata")
                if isinstance(item.get("external_metadata"), dict)
                else {}
            )

            spotify_track_id = None
            spotify_meta = ext_meta.get("spotify")
            if isinstance(spotify_meta, dict) and isinstance(spotify_meta.get("track"), dict):
                spotify_track_id = _clean_str(spotify_meta["track"].get("id"))

            youtube_vid = None
            yt_meta = ext_meta.get("youtube")
            if isinstance(yt_meta, dict):
                youtube_vid = _clean_str(yt_meta.get("vid"))

            raw_score = item.get("score")
            confidence = (
                float(raw_score)
                if isinstance(raw_score, (int, float)) and 0 <= float(raw_score) <= 100
                else None
            )

            play_offset_ms = item.get("play_offset_ms")
            start_time = (
                max(0.0, float(play_offset_ms) / 1000.0)
                if isinstance(play_offset_ms, (int, float))
                else 0.0
            )

            acrid = _clean_str(item.get("acrid"))
            provider_metadata: dict[str, Any] = {}
            if acrid:
                provider_metadata["acrid"] = acrid
            if spotify_track_id:
                provider_metadata["spotify_id"] = spotify_track_id
            if youtube_vid:
                provider_metadata["youtube_vid"] = youtube_vid

            matches.append(
                NormalizedTrackMatch(
                    title=title,
                    artist=artist,
                    provider=self.name,
                    album=_clean_str(album_obj.get("name")),
                    release_date=_clean_str(item.get("release_date")),
                    label=_clean_str(item.get("label")),
                    isrc=_clean_str(ext_ids.get("isrc")),
                    start_time=start_time,
                    end_time=None,
                    confidence=confidence,
                    provider_track_id=acrid,
                    spotify_url=(
                        f"https://open.spotify.com/track/{spotify_track_id}"
                        if spotify_track_id
                        else None
                    ),
                    youtube_url=(
                        f"https://www.youtube.com/watch?v={youtube_vid}"
                        if youtube_vid
                        else None
                    ),
                    provider_metadata=provider_metadata,
                )
            )

        if not matches:
            raise ProviderResponseError(
                self.name,
                "ACRCloud match entries lacked valid title and artist metadata",
            )

        return ProviderRecognitionResult(provider=self.name, matched=True, matches=matches)
