"""Unit tests for provider interface, AudD/ACRCloud normalization, and fallback engine."""

import json

import httpx
from pydantic import SecretStr
import pytest

from app.config import Settings
from app.core.exceptions import (
    BadGatewayException,
    GatewayTimeoutException,
    ServiceUnavailableException,
)
from app.recognition.base import (
    MusicRecognitionProvider,
    ProviderAuthError,
    ProviderOutageError,
    ProviderRateLimitError,
    ProviderResponseError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.recognition.providers.acrcloud import ACRCloudProvider
from app.recognition.providers.audd import AudDProvider
from app.recognition.registry import ProviderRegistry
from app.recognition.schemas import NormalizedTrackMatch, ProviderRecognitionResult
from app.recognition.service import RecognitionEngine


class StubProvider(MusicRecognitionProvider):
    """Test double implementing MusicRecognitionProvider."""

    def __init__(
        self,
        name: str,
        *,
        available: bool = True,
        result: ProviderRecognitionResult | None = None,
        error: Exception | None = None,
    ) -> None:
        self._name = name
        self._available = available
        self._result = result
        self._error = error
        self.call_count = 0

    @property
    def name(self) -> str:
        return self._name

    def is_available(self) -> bool:
        return self._available

    def recognize(
        self,
        audio_bytes: bytes,
        *,
        filename: str = "sample.wav",
        mime_type: str = "audio/wav",
    ) -> ProviderRecognitionResult:
        self.call_count += 1
        if self._error is not None:
            raise self._error
        assert self._result is not None
        return self._result


def _audd_settings(test_settings: Settings, token: str | None = "test-audd-token") -> Settings:
    return test_settings.model_copy(
        update={"audd_api_token": SecretStr(token) if token is not None else None}
    )


def _acr_settings(
    test_settings: Settings,
    *,
    host: str | None = "identify-us-west-2.acrcloud.com",
    key: str | None = "test-acr-key",
    secret: str | None = "test-acr-secret",
) -> Settings:
    return test_settings.model_copy(
        update={
            "acrcloud_host": host,
            "acrcloud_access_key": SecretStr(key) if key is not None else None,
            "acrcloud_access_secret": SecretStr(secret) if secret is not None else None,
        }
    )


def test_audd_match_normalization_and_no_match(test_settings: Settings) -> None:
    """AudD provider normalizes full match metadata and handles no-match responses."""
    audd_match_payload = {
        "status": "success",
        "result": {
            "artist": "Daft Punk",
            "title": "Get Lucky",
            "album": "Random Access Memories",
            "release_date": "2013-04-19",
            "label": "Columbia",
            "timecode": "01:15",
            "song_link": "https://lis.tn/GetLucky",
            "apple_music": {
                "id": "617154366",
                "url": "https://music.apple.com/album/get-lucky/617154241?i=617154366",
                "isrc": "USQX91300108",
                "artwork": {"url": "https://example.com/{w}x{h}bb.jpg"},
            },
            "spotify": {
                "id": "69kOkLUCkxIZYexIgSG8rq",
                "external_urls": {"spotify": "https://open.spotify.com/track/69kOkLUCkxIZYexIgSG8rq"},
                "external_ids": {"isrc": "USQX91300108"},
                "album": {"images": [{"url": "https://i.scdn.co/image/cover.jpg"}]},
            },
        },
    }

    def match_handler(request: httpx.Request) -> httpx.Response:
        assert request.url == httpx.URL("https://api.audd.io/")
        return httpx.Response(200, json=audd_match_payload)

    client = httpx.Client(transport=httpx.MockTransport(match_handler))
    provider = AudDProvider(_audd_settings(test_settings), http_client=client)
    assert provider.is_available() is True

    res = provider.recognize(b"RIFFdemo")
    assert res.matched is True
    assert res.provider == "audd"
    assert len(res.matches) == 1
    m = res.matches[0]
    assert m.title == "Get Lucky"
    assert m.artist == "Daft Punk"
    assert m.album == "Random Access Memories"
    assert m.release_date == "2013-04-19"
    assert m.label == "Columbia"
    assert m.isrc == "USQX91300108"
    assert m.timecode == "01:15"
    assert m.start_time == 75.0
    assert m.confidence is None
    assert m.spotify_url == "https://open.spotify.com/track/69kOkLUCkxIZYexIgSG8rq"
    assert m.apple_music_url == "https://music.apple.com/album/get-lucky/617154241?i=617154366"
    assert m.song_link == "https://lis.tn/GetLucky"
    assert m.artwork_url == "https://i.scdn.co/image/cover.jpg"

    no_match_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json={"status": "success", "result": None})
        )
    )
    no_match_res = AudDProvider(
        _audd_settings(test_settings), http_client=no_match_client
    ).recognize(b"RIFFdemo")
    assert no_match_res.matched is False
    assert no_match_res.matches == []


def test_audd_error_mappings(test_settings: Settings) -> None:
    """AudD maps auth errors, rate limits, timeouts, outages, and malformed payloads."""
    unconfigured = AudDProvider(_audd_settings(test_settings, token=None))
    assert unconfigured.is_available() is False
    with pytest.raises(ProviderUnavailableError):
        unconfigured.recognize(b"RIFF")

    auth_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                json={
                    "status": "error",
                    "error": {"error_code": 901, "error_message": "Invalid api_token"},
                },
            )
        )
    )
    with pytest.raises(ProviderAuthError):
        AudDProvider(_audd_settings(test_settings), http_client=auth_client).recognize(b"RIFF")

    rate_client = httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(429, json={"status": "error"}))
    )
    with pytest.raises(ProviderRateLimitError):
        AudDProvider(_audd_settings(test_settings), http_client=rate_client).recognize(b"RIFF")

    outage_client = httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(503, text="unavailable"))
    )
    with pytest.raises(ProviderOutageError):
        AudDProvider(_audd_settings(test_settings), http_client=outage_client).recognize(b"RIFF")

    malformed_client = httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, text="not-json"))
    )
    with pytest.raises(ProviderResponseError):
        AudDProvider(_audd_settings(test_settings), http_client=malformed_client).recognize(b"RIFF")

    def timeout_handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    timeout_client = httpx.Client(transport=httpx.MockTransport(timeout_handler))
    with pytest.raises(ProviderTimeoutError):
        AudDProvider(_audd_settings(test_settings), http_client=timeout_client).recognize(b"RIFF")


def test_acrcloud_match_normalization_and_error_mappings(test_settings: Settings) -> None:
    """ACRCloud signs requests, normalizes music metadata, and maps errors."""
    acr_payload = {
        "status": {"msg": "Success", "code": 0, "version": "1.0"},
        "metadata": {
            "music": [
                {
                    "acrid": "acr-12345",
                    "title": "Blinding Lights",
                    "artists": [{"name": "The Weeknd"}],
                    "album": {"name": "After Hours"},
                    "release_date": "2019-11-29",
                    "label": "Republic Records",
                    "score": 96,
                    "play_offset_ms": 12500,
                    "external_ids": {"isrc": "USUG11904206"},
                    "external_metadata": {
                        "spotify": {"track": {"id": "0VjIjW4GlUZAMYd2vXMi3b"}},
                        "youtube": {"vid": "4NRXx6U8ABQ"},
                    },
                }
            ]
        },
    }

    def acr_handler(request: httpx.Request) -> httpx.Response:
        assert request.url == httpx.URL("https://identify-us-west-2.acrcloud.com/v1/identify")
        body_text = request.content.decode("latin1")
        assert "test-acr-key" in body_text
        assert "signature" in body_text
        return httpx.Response(200, json=acr_payload)

    client = httpx.Client(transport=httpx.MockTransport(acr_handler))
    provider = ACRCloudProvider(_acr_settings(test_settings), http_client=client)
    assert provider.is_available() is True

    res = provider.recognize(b"RIFFdemo")
    assert res.matched is True
    assert res.provider == "acrcloud"
    m = res.matches[0]
    assert m.title == "Blinding Lights"
    assert m.artist == "The Weeknd"
    assert m.album == "After Hours"
    assert m.confidence == 96.0
    assert m.start_time == 12.5
    assert m.isrc == "USUG11904206"
    assert m.provider_track_id == "acr-12345"
    assert m.spotify_url == "https://open.spotify.com/track/0VjIjW4GlUZAMYd2vXMi3b"
    assert m.youtube_url == "https://www.youtube.com/watch?v=4NRXx6U8ABQ"

    # 1001 -> no match
    no_match_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json={"status": {"code": 1001, "msg": "No result"}})
        )
    )
    assert (
        ACRCloudProvider(_acr_settings(test_settings), http_client=no_match_client)
        .recognize(b"RIFF")
        .matched
        is False
    )

    # 3014 -> auth error
    auth_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json={"status": {"code": 3014, "msg": "Invalid signature"}})
        )
    )
    with pytest.raises(ProviderAuthError):
        ACRCloudProvider(_acr_settings(test_settings), http_client=auth_client).recognize(b"RIFF")

    # 3015 -> rate limit
    rate_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json={"status": {"code": 3015, "msg": "QPS limit"}})
        )
    )
    with pytest.raises(ProviderRateLimitError):
        ACRCloudProvider(_acr_settings(test_settings), http_client=rate_client).recognize(b"RIFF")


def test_recognition_engine_fallback_and_error_isolation(test_settings: Settings) -> None:
    """Engine skips secondary on primary match, falls back on no-match/outage, and preserves auth errors."""
    match_a = NormalizedTrackMatch(title="Track A", artist="Artist A", provider="audd")
    match_b = NormalizedTrackMatch(title="Track B", artist="Artist B", provider="acrcloud", confidence=90.0)

    # 1. Primary matches -> secondary never called
    p1 = StubProvider("audd", result=ProviderRecognitionResult("audd", True, [match_a]))
    p2 = StubProvider("acrcloud", result=ProviderRecognitionResult("acrcloud", True, [match_b]))
    engine = RecognitionEngine(registry=ProviderRegistry({"audd": p1, "acrcloud": p2}), settings=test_settings)
    outcome = engine.recognize_audio_sample(b"audio")
    assert outcome.status == "matched"
    assert outcome.provider == "audd"
    assert outcome.fallback_used is False
    assert p1.call_count == 1
    assert p2.call_count == 0

    # 2. Primary recoverable outage -> falls back to secondary
    p1_err = StubProvider("audd", error=ProviderOutageError("audd", "down"))
    p2_ok = StubProvider("acrcloud", result=ProviderRecognitionResult("acrcloud", True, [match_b]))
    engine2 = RecognitionEngine(registry=ProviderRegistry({"audd": p1_err, "acrcloud": p2_ok}), settings=test_settings)
    outcome2 = engine2.recognize_audio_sample(b"audio")
    assert outcome2.status == "matched"
    assert outcome2.provider == "acrcloud"
    assert outcome2.fallback_used is True

    # 3. Primary auth error -> raises BadGatewayException immediately (NOT no_match or masked)
    p1_auth = StubProvider("audd", error=ProviderAuthError("audd", "bad token"))
    p2_unused = StubProvider("acrcloud", result=ProviderRecognitionResult("acrcloud", True, [match_b]))
    engine3 = RecognitionEngine(registry=ProviderRegistry({"audd": p1_auth, "acrcloud": p2_unused}), settings=test_settings)
    with pytest.raises(BadGatewayException) as auth_exc:
        engine3.recognize_audio_sample(b"audio")
    assert auth_exc.value.error_code == "PROVIDER_AUTH_ERROR"
    assert p2_unused.call_count == 0

    # 4. Both providers unavailable -> 503 NO_RECOGNITION_PROVIDERS
    p1_off = StubProvider("audd", available=False)
    p2_off = StubProvider("acrcloud", available=False)
    engine4 = RecognitionEngine(registry=ProviderRegistry({"audd": p1_off, "acrcloud": p2_off}), settings=test_settings)
    with pytest.raises(ServiceUnavailableException) as no_prov_exc:
        engine4.recognize_audio_sample(b"audio")
    assert no_prov_exc.value.error_code == "NO_RECOGNITION_PROVIDERS"

    # 5. Primary timeout without fallback -> 504 PROVIDER_TIMEOUT
    no_fb_settings = test_settings.model_copy(update={"recognition_fallback_enabled": False})
    p1_to = StubProvider("audd", error=ProviderTimeoutError("audd", "timed out"))
    engine5 = RecognitionEngine(registry=ProviderRegistry({"audd": p1_to, "acrcloud": p2_ok}), settings=no_fb_settings)
    with pytest.raises(GatewayTimeoutException) as to_exc:
        engine5.recognize_audio_sample(b"audio")
    assert to_exc.value.error_code == "PROVIDER_TIMEOUT"
