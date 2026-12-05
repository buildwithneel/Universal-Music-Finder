"""Unit tests for FFmpeg/FFprobe detection, probing, normalization, and temp cleanup."""

import io
import json
from pathlib import Path
import subprocess
import wave

import pytest

from app.audio.extractor import (
    MediaTools,
    check_ffmpeg_tools,
    extract_audio_to_wav,
    probe_media_file,
)
from app.audio.normalizer import get_target_audio_spec, is_already_target_wav, normalize_to_wav
from app.config import Settings
from app.core.exceptions import (
    GatewayTimeoutException,
    PayloadTooLargeException,
    ServiceUnavailableException,
    ValidationException,
)
from app.utils.file_handler import TemporaryProcessingWorkspace


def make_wav_bytes(
    *,
    sample_rate: int = 16000,
    channels: int = 1,
    frames: int = 1600,
) -> bytes:
    """Generate valid PCM 16-bit WAV bytes using Python's standard library."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * frames * channels)
    return buf.getvalue()


def test_ffmpeg_availability_detection(
    test_settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Detect available executables and raise 503 FFMPEG_UNAVAILABLE when missing."""
    monkeypatch.setattr("app.audio.extractor.shutil.which", lambda _: None)
    missing_settings = test_settings.model_copy(
        update={
            "ffmpeg_path": str(tmp_path / "missing_ffmpeg.exe"),
            "ffprobe_path": str(tmp_path / "missing_ffprobe.exe"),
        }
    )
    with pytest.raises(ServiceUnavailableException) as exc_info:
        check_ffmpeg_tools(missing_settings)
    assert exc_info.value.error_code == "FFMPEG_UNAVAILABLE"

    fake_ffmpeg = tmp_path / "ffmpeg.exe"
    fake_ffprobe = tmp_path / "ffprobe.exe"
    fake_ffmpeg.write_bytes(b"")
    fake_ffprobe.write_bytes(b"")
    found_settings = test_settings.model_copy(
        update={
            "ffmpeg_path": str(fake_ffmpeg),
            "ffprobe_path": str(fake_ffprobe),
        }
    )
    tools = check_ffmpeg_tools(found_settings)
    assert tools.ffmpeg_path == str(fake_ffmpeg)
    assert tools.ffprobe_path == str(fake_ffprobe)


def test_ffprobe_metadata_parsing_and_error_cases(
    isolated_settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify FFprobe parsing for valid audio, no-audio video, duration limit, and corrupt input."""
    sample_file = tmp_path / "sample.mp4"
    sample_file.write_bytes(b"\x00\x00\x00\x18ftypisom")
    tools = MediaTools(ffmpeg_path="ffmpeg", ffprobe_path="ffprobe")

    def mock_probe_output(payload: dict, returncode: int = 0):
        def _fake_run(args, **kwargs):
            assert kwargs.get("shell") is False
            assert isinstance(args, list)
            return subprocess.CompletedProcess(
                args=args,
                returncode=returncode,
                stdout=json.dumps(payload),
                stderr="error" if returncode else "",
            )

        monkeypatch.setattr("app.audio.extractor.subprocess.run", _fake_run)

    # 1. Valid video with audio stream
    mock_probe_output(
        {
            "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "12.5"},
            "streams": [
                {"codec_type": "video", "codec_name": "h264"},
                {
                    "codec_type": "audio",
                    "codec_name": "aac",
                    "sample_rate": "44100",
                    "channels": 2,
                    "duration": "12.5",
                },
            ],
        }
    )
    probe = probe_media_file(sample_file, settings=isolated_settings, tools=tools)
    assert probe.has_video is True
    assert probe.has_audio is True
    assert probe.duration_seconds == 12.5
    assert probe.audio_stream is not None
    assert probe.audio_stream.codec_name == "aac"
    assert probe.audio_stream.sample_rate == 44100
    assert probe.audio_stream.channels == 2

    # 2. Video without audio stream
    mock_probe_output(
        {
            "format": {"format_name": "mp4", "duration": "5.0"},
            "streams": [{"codec_type": "video", "codec_name": "h264"}],
        }
    )
    with pytest.raises(ValidationException) as no_audio_exc:
        probe_media_file(sample_file, settings=isolated_settings, tools=tools)
    assert no_audio_exc.value.error_code == "NO_AUDIO_STREAM"

    # 3. Duration limit exceeded
    short_limit = isolated_settings.model_copy(update={"max_media_duration_seconds": 10})
    mock_probe_output(
        {
            "format": {"format_name": "mp3", "duration": "15.0"},
            "streams": [
                {
                    "codec_type": "audio",
                    "codec_name": "mp3",
                    "sample_rate": "44100",
                    "channels": 2,
                    "duration": "15.0",
                }
            ],
        }
    )
    with pytest.raises(ValidationException) as dur_exc:
        probe_media_file(sample_file, settings=short_limit, tools=tools)
    assert dur_exc.value.error_code == "MEDIA_DURATION_EXCEEDED"

    # 4. Unreasonable audio stream parameters
    mock_probe_output(
        {
            "format": {"format_name": "wav", "duration": "2.0"},
            "streams": [
                {
                    "codec_type": "audio",
                    "codec_name": "pcm_s16le",
                    "sample_rate": "9999999",
                    "channels": 128,
                    "duration": "2.0",
                }
            ],
        }
    )
    with pytest.raises(ValidationException) as stream_exc:
        probe_media_file(sample_file, settings=isolated_settings, tools=tools)
    assert stream_exc.value.error_code == "UNSUPPORTED_MEDIA_STREAM"

    # 5. Corrupted media (non-zero returncode)
    mock_probe_output({}, returncode=1)
    with pytest.raises(ValidationException) as corrupt_exc:
        probe_media_file(sample_file, settings=isolated_settings, tools=tools)
    assert corrupt_exc.value.error_code == "CORRUPTED_MEDIA"


def test_ffmpeg_timeout_raises_gateway_timeout(
    isolated_settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FFmpeg subprocess timeouts must raise 504 FFMPEG_TIMEOUT."""
    input_path = tmp_path / "input.mp3"
    output_path = tmp_path / "output.wav"
    input_path.write_bytes(b"ID3" + b"\x00" * 32)
    tools = MediaTools(ffmpeg_path="ffmpeg", ffprobe_path="ffprobe")

    def _timeout_run(args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args, timeout=kwargs["timeout"])

    monkeypatch.setattr("app.audio.extractor.subprocess.run", _timeout_run)

    with pytest.raises(GatewayTimeoutException) as exc_info:
        extract_audio_to_wav(
            input_path=input_path,
            output_path=output_path,
            settings=isolated_settings,
            tools=tools,
        )
    assert exc_info.value.error_code == "FFMPEG_TIMEOUT"


def test_normalize_skips_reencode_for_target_wav_and_verifies_output(
    isolated_settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Target-compliant 16kHz mono pcm_s16le WAV must be copied without re-encoding."""
    wav_bytes = make_wav_bytes(sample_rate=16000, channels=1, frames=1600)
    input_path = tmp_path / "already_normalized.wav"
    output_path = tmp_path / "out.wav"
    input_path.write_bytes(wav_bytes)
    tools = MediaTools(ffmpeg_path="ffmpeg", ffprobe_path="ffprobe")

    # Fail test if subprocess.run is called unnecessarily
    def _unexpected_call(*args, **kwargs):
        raise AssertionError("FFmpeg should not be invoked when already target WAV")

    monkeypatch.setattr("app.audio.extractor.subprocess.run", _unexpected_call)

    from app.audio.extractor import AudioStreamInfo, MediaProbeResult

    probe = MediaProbeResult(
        format_name="wav",
        duration_seconds=0.1,
        has_video=False,
        has_audio=True,
        audio_stream=AudioStreamInfo(
            codec_name="pcm_s16le",
            sample_rate=16000,
            channels=1,
            duration_seconds=0.1,
        ),
    )
    assert is_already_target_wav(probe, get_target_audio_spec(isolated_settings)) is True

    result = normalize_to_wav(
        input_path=input_path,
        output_path=output_path,
        probe=probe,
        settings=isolated_settings,
        tools=tools,
    )
    assert result.reencoded is False
    assert result.sample_rate == 16000
    assert result.channels == 1
    assert result.audio_codec == "pcm_s16le"
    assert output_path.read_bytes() == wav_bytes


def test_extract_enforces_max_processed_output_size(
    isolated_settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Processed WAV exceeding max_processed_audio_size_mb raises 413."""
    input_path = tmp_path / "in.mp3"
    output_path = tmp_path / "out.wav"
    input_path.write_bytes(b"ID3" + b"\x00" * 32)
    tools = MediaTools(ffmpeg_path="ffmpeg", ffprobe_path="ffprobe")
    small_out_settings = isolated_settings.model_copy(
        update={"max_processed_audio_size_mb": 1}
    )

    def _fake_ffmpeg(args, **kwargs):
        Path(args[-1]).write_bytes(b"RIFF" + b"\x00" * (1024 * 1024 + 64))
        return subprocess.CompletedProcess(args=args, returncode=0, stdout="", stderr="")

    monkeypatch.setattr("app.audio.extractor.subprocess.run", _fake_ffmpeg)

    with pytest.raises(PayloadTooLargeException) as exc_info:
        extract_audio_to_wav(
            input_path=input_path,
            output_path=output_path,
            settings=small_out_settings,
            tools=tools,
        )
    assert exc_info.value.error_code == "PROCESSED_AUDIO_TOO_LARGE"


def test_temporary_workspace_cleans_up_on_exception(tmp_path: Path) -> None:
    """TemporaryProcessingWorkspace must delete temp files even when errors occur."""
    created_dir: Path | None = None
    with pytest.raises(RuntimeError):
        with TemporaryProcessingWorkspace(tmp_path) as ws:
            created_dir = ws
            (ws / "partial.wav").write_bytes(b"temp-data")
            raise RuntimeError("boom")

    assert created_dir is not None
    assert not created_dir.exists()
