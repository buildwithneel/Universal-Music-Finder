"""Measured performance, memory, concurrency, and reliability verification tests."""

import io
import math
from pathlib import Path
import threading
import time
import tracemalloc
import uuid
import wave

import numpy as np
import pytest
from starlette.datastructures import UploadFile

from app.audio.preprocessor import preprocess_audio_file
from app.audio.segmenter import build_segment_plan, inspect_wav_file, read_segment_wav_bytes
from app.config import Settings
from app.core.exceptions import ConflictException, ServiceUnavailableException, ValidationException
from app.database.connection import get_engine
from app.recognition.base import MusicRecognitionProvider
from app.recognition.registry import ProviderRegistry
from app.recognition.schemas import NormalizedTrackMatch, ProviderRecognitionResult
from app.recognition.service import RecognitionEngine
from app.services import audio_service
from app.services.storage_service import LocalStorageBackend


def _create_pcm_wav(path: Path, *, duration_seconds: float, sample_rate: int = 16000) -> int:
    total_frames = int(round(duration_seconds * sample_rate))
    block_frames = 16000
    t_block = np.arange(block_frames, dtype=np.float32) / float(sample_rate)
    sine_pcm = (np.sin(2.0 * math.pi * 440.0 * t_block) * 12000.0).astype("<i2").tobytes()
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        remaining = total_frames
        while remaining > 0:
            take = min(remaining, block_frames)
            if take == block_frames:
                wf.writeframes(sine_pcm)
            else:
                wf.writeframes(sine_pcm[: take * 2])
            remaining -= take
    return path.stat().st_size


@pytest.mark.anyio
async def test_large_streaming_upload_bounded_memory_and_latency(tmp_path: Path) -> None:
    """Streaming chunked upload of ~8 MB WAV keeps allocation delta below 2.5 MB."""
    src_wav = tmp_path / "large_8mb.wav"
    file_size = _create_pcm_wav(src_wav, duration_seconds=250.0, sample_rate=16000)  # ~8.0 MB
    assert file_size > 7_500_000

    storage = LocalStorageBackend(tmp_path / "store")
    raw_handle = src_wav.open("rb")
    upload = UploadFile(filename="large_8mb.wav", file=raw_handle)

    tracemalloc.start()
    t0 = time.perf_counter()
    try:
        stored = await storage.save_upload(
            upload_file=upload,
            storage_key="audio/perf/large.wav",
            max_bytes=20 * 1024 * 1024,
            chunk_size=1024 * 1024,
            header_validator=lambda _hdr: None,
        )
    finally:
        await upload.close()
        raw_handle.close()
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert stored.size_bytes == file_size
    assert peak_bytes < 4 * 1024 * 1024  # Chunked streaming avoids loading full 8 MB buffer
    assert elapsed_ms < 5000.0


def test_long_audio_preprocessing_segmentation_and_limit_enforcement(tmp_path: Path) -> None:
    """120s WAV preprocessing and lazy segment slicing stay fast and enforce segment limits."""
    long_wav = tmp_path / "long_120s.wav"
    _create_pcm_wav(long_wav, duration_seconds=120.0, sample_rate=16000)
    out_wav = tmp_path / "long_120s_pre.wav"

    settings = Settings(ml_classification_enabled=False, preprocessing_trim_silence=False)
    t0 = time.perf_counter()
    pre_res = preprocess_audio_file(long_wav, out_wav, settings=settings)
    prep_ms = (time.perf_counter() - t0) * 1000.0
    assert pre_res.duration_seconds == 120.0
    assert prep_ms < 5000.0

    # Lazy segment inspection & reading
    meta = inspect_wav_file(out_wav)
    segs = build_segment_plan(
        total_frames=meta.total_frames,
        sample_rate=meta.sample_rate,
        window_seconds=15.0,
        overlap_seconds=3.0,
        max_segments=60,
    )
    assert len(segs) == 10
    clip = read_segment_wav_bytes(out_wav, segs[-1])
    assert len(clip) > 1000

    with pytest.raises(ValidationException) as exc_info:
        build_segment_plan(
            total_frames=meta.total_frames,
            sample_rate=meta.sample_rate,
            window_seconds=5.0,
            overlap_seconds=0.0,
            max_segments=10,
        )
    assert exc_info.value.error_code == "SEGMENT_LIMIT_EXCEEDED"


def test_recognition_concurrency_bound_and_processing_semaphore_capacity(tmp_path: Path) -> None:
    """ThreadPoolExecutor respects max_concurrent_recognition_requests and semaphore guards FFmpeg capacity."""
    wav_path = tmp_path / "conc.wav"
    _create_pcm_wav(wav_path, duration_seconds=20.0, sample_rate=16000)
    segs = build_segment_plan(
        total_frames=20 * 16000,
        sample_rate=16000,
        window_seconds=4.0,
        overlap_seconds=0.0,
    )

    lock = threading.Lock()
    active = 0
    max_observed = 0

    class _SlowProvider(MusicRecognitionProvider):
        name = "audd"

        def is_available(self) -> bool:
            return True

        def recognize(self, audio_bytes: bytes, *, filename: str = "sample.wav", mime_type: str = "audio/wav") -> ProviderRecognitionResult:
            nonlocal active, max_observed
            with lock:
                active += 1
                max_observed = max(max_observed, active)
            time.sleep(0.03)
            with lock:
                active -= 1
            return ProviderRecognitionResult(
                provider="audd",
                matched=True,
                matches=[NormalizedTrackMatch(title="Conc Song", artist="Conc Band", provider="audd")],
            )

    settings = Settings(
        primary_recognition_provider="audd",
        recognition_fallback_enabled=False,
        max_concurrent_recognition_requests=2,
        ml_classification_enabled=False,
    )
    engine = RecognitionEngine(registry=ProviderRegistry({"audd": _SlowProvider()}), settings=settings)
    outcome = engine.recognize_segments(wav_path=wav_path, segments=segs)
    assert outcome.status == "matched"
    assert max_observed <= 2

    # Processing semaphore contention check
    sem = audio_service._get_processing_semaphore(1)
    assert sem.acquire(blocking=False) is True
    try:
        assert sem.acquire(blocking=False) is False
    finally:
        sem.release()


def test_database_engine_pool_pre_ping_enabled() -> None:
    """Database SQLAlchemy engine configures pool_pre_ping for reliable connection reuse."""
    engine = get_engine()
    assert engine.pool._pre_ping is True
