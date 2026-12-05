"""Unit tests for WAV segmentation, timeline timestamp mapping, and match deduplication."""

import io
from pathlib import Path
import threading
import wave

import pytest

from app.audio.segmenter import (
    AudioSegmentSpec,
    build_segment_plan,
    inspect_wav_file,
    read_segment_wav_bytes,
    trim_wav_bytes_to_duration,
)
from app.config import Settings
from app.core.exceptions import ValidationException
from app.recognition.base import (
    MusicRecognitionProvider,
    ProviderRateLimitError,
    ProviderTimeoutError,
)
from app.recognition.deduplicator import (
    deduplicate_matches,
    map_match_to_segment_timeline,
)
from app.recognition.registry import ProviderRegistry
from app.recognition.schemas import NormalizedTrackMatch, ProviderRecognitionResult
from app.recognition.service import RecognitionEngine


def _write_test_wav(path: Path, *, duration_seconds: float, sample_rate: int = 16000) -> None:
    total_frames = int(round(duration_seconds * sample_rate))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x01\x02" * total_frames)


def test_segment_plan_covers_short_long_overlap_and_partial_tail() -> None:
    """Short files produce 1 partial segment; longer files cover full duration with overlap & tail."""
    # Short 3.5s audio (< 15s window)
    short_plan = build_segment_plan(
        total_frames=int(3.5 * 16000),
        sample_rate=16000,
        window_seconds=15.0,
        overlap_seconds=3.0,
    )
    assert len(short_plan) == 1
    assert short_plan[0].start_time == 0.0
    assert short_plan[0].end_time == 3.5
    assert short_plan[0].is_partial is True

    # Long 40.0s audio: 15s window, 3s overlap -> 12s step -> [0..15], [12..27], [24..39], [36..40]
    long_plan = build_segment_plan(
        total_frames=40 * 16000,
        sample_rate=16000,
        window_seconds=15.0,
        overlap_seconds=3.0,
        min_segment_duration_seconds=1.0,
    )
    assert [(s.start_time, s.end_time, s.is_partial) for s in long_plan] == [
        (0.0, 15.0, False),
        (12.0, 27.0, False),
        (24.0, 39.0, False),
        (36.0, 40.0, True),
    ]

    # Tiny <1s trailing fragment after full coverage is skipped
    no_tiny_tail = build_segment_plan(
        total_frames=int(39.4 * 16000),
        sample_rate=16000,
        window_seconds=15.0,
        overlap_seconds=3.0,
        min_segment_duration_seconds=1.0,
    )
    assert [(s.start_time, s.end_time) for s in no_tiny_tail] == [
        (0.0, 15.0),
        (12.0, 27.0),
        (24.0, 39.0),
    ]


def test_segment_plan_supports_custom_interval_and_enforces_limit() -> None:
    """Explicit interval_seconds overrides overlap step and max_segments limit is enforced."""
    interval_plan = build_segment_plan(
        total_frames=50 * 16000,
        sample_rate=16000,
        window_seconds=10.0,
        interval_seconds=20.0,
    )
    assert [(s.start_time, s.end_time) for s in interval_plan] == [
        (0.0, 10.0),
        (20.0, 30.0),
        (40.0, 50.0),
    ]

    with pytest.raises(ValidationException) as exc_info:
        build_segment_plan(
            total_frames=120 * 16000,
            sample_rate=16000,
            window_seconds=10.0,
            overlap_seconds=0.0,
            max_segments=5,
        )
    assert exc_info.value.error_code == "SEGMENT_LIMIT_EXCEEDED"


def test_wav_inspection_slicing_and_invalid_audio_rejection(tmp_path: Path) -> None:
    """Slicing extracts valid standalone WAV clips; empty or corrupt WAV raises ValidationException."""
    wav_path = tmp_path / "long.wav"
    _write_test_wav(wav_path, duration_seconds=6.0, sample_rate=16000)

    meta = inspect_wav_file(wav_path)
    assert meta.duration_seconds == 6.0
    seg = AudioSegmentSpec(
        index=1,
        start_time=2.0,
        end_time=4.5,
        duration_seconds=2.5,
        start_frame=32000,
        frame_count=40000,
        is_partial=False,
    )
    clip_bytes = read_segment_wav_bytes(wav_path, seg)
    with wave.open(io.BytesIO(clip_bytes), "rb") as wf:
        assert wf.getframerate() == 16000
        assert wf.getnframes() == 40000

    trimmed = trim_wav_bytes_to_duration(clip_bytes, 1.0)
    with wave.open(io.BytesIO(trimmed), "rb") as wf:
        assert wf.getnframes() == 16000

    # Empty (0-frame) WAV
    empty_wav = tmp_path / "empty.wav"
    _write_test_wav(empty_wav, duration_seconds=0.0, sample_rate=16000)
    with pytest.raises(ValidationException) as empty_exc:
        inspect_wav_file(empty_wav)
    assert empty_exc.value.error_code == "EMPTY_AUDIO_STREAM"

    # Corrupt file
    corrupt_wav = tmp_path / "corrupt.wav"
    corrupt_wav.write_bytes(b"not-a-wav-file")
    with pytest.raises(ValidationException) as corrupt_exc:
        inspect_wav_file(corrupt_wav)
    assert corrupt_exc.value.error_code == "INVALID_AUDIO_STREAM"


def test_timestamp_mapping_and_deduplication_rules() -> None:
    """Maps relative offsets, preserves track timecodes, merges overlaps, keeps repeated occurrences."""
    seg0 = AudioSegmentSpec(0, 0.0, 15.0, 15.0, 0, 240000, False)
    seg1 = AudioSegmentSpec(1, 12.0, 27.0, 15.0, 192000, 240000, False)
    seg2 = AudioSegmentSpec(2, 24.0, 39.0, 15.0, 384000, 240000, False)
    seg3 = AudioSegmentSpec(3, 36.0, 51.0, 15.0, 576000, 240000, False)

    # Relative offset inside seg0 + overlapping seg1 for Song A
    m0 = map_match_to_segment_timeline(
        NormalizedTrackMatch(
            title="Song A",
            artist="Artist A",
            isrc="ISRC-A",
            start_time=2.5,
            timecode="00:02.5",
            confidence=80.0,
            provider="acrcloud",
        ),
        seg0,
    )
    assert m0.start_time == 2.5
    assert m0.end_time == 15.0
    assert m0.segment_start_time == 0.0
    assert m0.segment_end_time == 15.0
    assert m0.timecode == "00:02.5"

    # Track-level timecode (>= segment duration) stays anchored at segment start
    m1 = map_match_to_segment_timeline(
        NormalizedTrackMatch(
            title="Song A",
            artist="Artist A",
            isrc="ISRC-A",
            start_time=75.0,
            timecode="01:15",
            confidence=92.0,
            provider="audd",
        ),
        seg1,
    )
    assert m1.start_time == 12.0
    assert m1.end_time == 27.0
    assert m1.timecode == "01:15"

    # Different Song B in seg2
    m2 = map_match_to_segment_timeline(
        NormalizedTrackMatch(title="Song B", artist="Artist B", provider="audd"),
        seg2,
    )

    # Genuine repeated occurrence of Song A in seg3 (after Song B)
    m3 = map_match_to_segment_timeline(
        NormalizedTrackMatch(title="Song A", artist="Artist A", isrc="ISRC-A", provider="audd"),
        seg3,
    )

    deduped = deduplicate_matches([m3, m1, m2, m0], merge_gap_seconds=5.0)
    assert len(deduped) == 3
    assert [(m.title, m.start_time, m.end_time) for m in deduped] == [
        ("Song A", 2.5, 27.0),
        ("Song B", 24.0, 39.0),
        ("Song A", 36.0, 51.0),
    ]
    assert deduped[0].confidence == 92.0


def test_engine_respects_provider_clip_limit_and_cancellation(
    test_settings: Settings,
    tmp_path: Path,
) -> None:
    """Engine trims clips per provider max_clip_duration_seconds and honors cancellation."""
    wav_path = tmp_path / "clip20s.wav"
    _write_test_wav(wav_path, duration_seconds=20.0, sample_rate=16000)

    seen_durations: list[float] = []

    class ShortClipProvider(MusicRecognitionProvider):
        @property
        def name(self) -> str:
            return "audd"

        @property
        def max_clip_duration_seconds(self) -> float | None:
            return 8.0

        def is_available(self) -> bool:
            return True

        def recognize(self, audio_bytes: bytes, *, filename: str = "sample.wav", mime_type: str = "audio/wav") -> ProviderRecognitionResult:
            with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
                seen_durations.append(wf.getnframes() / float(wf.getframerate()))
            return ProviderRecognitionResult("audd", False, [])

    settings = test_settings.model_copy(
        update={
            "segment_window_seconds": 15.0,
            "segment_overlap_seconds": 0.0,
            "max_concurrent_recognition_requests": 1,
        }
    )
    engine = RecognitionEngine(
        registry=ProviderRegistry({"audd": ShortClipProvider()}),
        settings=settings,
    )
    segs = build_segment_plan(
        total_frames=20 * 16000,
        sample_rate=16000,
        window_seconds=15.0,
        overlap_seconds=0.0,
    )
    outcome = engine.recognize_segments(wav_path=wav_path, segments=segs)
    assert outcome.status == "no_match"
    # Segment 0 (15s) trimmed to 8.0s for this provider; segment 1 (5s) left at 5.0s
    assert seen_durations == [8.0, 5.0]

    # Cancelled before starting -> raises safe cancellation error
    cancel_event = threading.Event()
    cancel_event.set()
    with pytest.raises(Exception) as cancel_exc:
        engine.recognize_segments(wav_path=wav_path, segments=segs, cancel_event=cancel_event)
    assert getattr(cancel_exc.value, "error_code", None) == "RECOGNITION_CANCELLED"
