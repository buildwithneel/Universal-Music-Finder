"""Unit tests for audio embedding extraction, normalization, invalid audio, and similarity ranking."""

import math
from pathlib import Path
import uuid

import numpy as np
import pytest
import soundfile as sf
import torch

from app.audio.segmenter import AudioSegmentSpec, build_segment_plan
from app.core.exceptions import ValidationException
from app.ml.embeddings import (
    ExactCosineVectorSearchBackend,
    PANNsCnn14EmbeddingExtractor,
    StoredSegmentEmbeddingRecord,
    TorchaudioMelEmbeddingExtractor,
    clear_embedding_cache,
    cosine_similarity,
)
from app.ml.music_detection import (
    ModelWeightsUnavailableError,
    PANNsCnn14Backbone,
    clear_model_caches,
)


def _tone(freq_hz: float, duration_s: float = 2.0, sr: int = 16000) -> np.ndarray:
    t = np.arange(int(duration_s * sr), dtype=np.float32) / float(sr)
    return (
        0.35 * np.sin(2.0 * math.pi * freq_hz * t)
        + 0.15 * np.sin(2.0 * math.pi * (freq_hz * 1.5) * t)
    ).astype(np.float32)


def test_torchaudio_embedding_dimensions_l2_normalization_and_short_clip() -> None:
    """Embeddings have fixed 128-dim unit L2 norm and pad short valid clips cleanly."""
    extractor = TorchaudioMelEmbeddingExtractor(requested_device="cpu")
    assert extractor.dimension == 128

    emb_music = extractor.extract_waveform_embedding(_tone(440.0, 2.5), 16000)
    assert emb_music.dimension == 128
    assert len(emb_music.vector) == 128
    assert emb_music.normalized is True
    assert abs(float(np.linalg.norm(emb_music.vector)) - 1.0) < 1e-4

    # Short 0.08s clip pads safely and still produces exact 128-dim unit vector
    emb_short = extractor.extract_waveform_embedding(_tone(440.0, 0.08), 16000)
    assert emb_short.dimension == 128
    assert abs(float(np.linalg.norm(emb_short.vector)) - 1.0) < 1e-4


def test_panns_embedding_extractor_weights_handling_and_2048_dim(tmp_path: Path) -> None:
    """PANNs embedder outputs 2048-d L2-normalized vectors and handles missing weights cleanly."""
    clear_model_caches()
    clear_embedding_cache()

    missing = PANNsCnn14EmbeddingExtractor(weights_path="missing.pth", requested_device="cpu")
    assert missing.is_available() is False
    with pytest.raises(ModelWeightsUnavailableError):
        missing.extract_waveform_embedding(_tone(440.0, 1.5), 16000)

    ckpt_path = tmp_path / "cnn14_emb.pth"
    model = PANNsCnn14Backbone(classes_num=527)
    torch.save(model.state_dict(), ckpt_path)

    extractor = PANNsCnn14EmbeddingExtractor(weights_path=str(ckpt_path), requested_device="cpu")
    assert extractor.is_available() is True
    result = extractor.extract_waveform_embedding(_tone(440.0, 1.5), 16000)
    assert result.dimension == 2048
    assert len(result.vector) == 2048
    assert abs(float(np.linalg.norm(result.vector)) - 1.0) < 1e-3


def test_invalid_empty_and_short_audio_rejected(tmp_path: Path) -> None:
    """Empty, NaN, too-short, and corrupt WAV inputs raise structured ValidationException."""
    extractor = TorchaudioMelEmbeddingExtractor(requested_device="cpu")

    with pytest.raises(ValidationException) as empty_exc:
        extractor.extract_waveform_embedding(np.array([], dtype=np.float32), 16000)
    assert empty_exc.value.error_code == "EMPTY_AUDIO_STREAM"

    with pytest.raises(ValidationException) as short_exc:
        extractor.extract_waveform_embedding(_tone(440.0, 0.01), 16000)
    assert short_exc.value.error_code == "AUDIO_TOO_SHORT"

    nan_wave = _tone(440.0, 1.0)
    nan_wave[100] = np.nan
    with pytest.raises(ValidationException) as nan_exc:
        extractor.extract_waveform_embedding(nan_wave, 16000)
    assert nan_exc.value.error_code == "CORRUPTED_MEDIA"

    bad_wav = tmp_path / "corrupt.wav"
    bad_wav.write_bytes(b"not-a-valid-wav")
    with pytest.raises(ValidationException) as bad_exc:
        extractor.extract_wav_segment_embeddings(
            bad_wav,
            [AudioSegmentSpec(0, 0.0, 1.0, 1.0, 0, 16000, True)],
        )
    assert bad_exc.value.error_code == "INVALID_AUDIO_STREAM"


def test_cosine_similarity_ranking_and_lazy_segment_reading(tmp_path: Path) -> None:
    """Cosine backend ranks matching timbral segments above contrasting audio and filters thresholds."""
    extractor = TorchaudioMelEmbeddingExtractor(requested_device="cpu")
    rng = np.random.default_rng(19)
    noise = rng.normal(0.0, 0.2, 32000).astype(np.float32)

    wav_path = tmp_path / "multi.wav"
    full = np.concatenate([_tone(440.0, 2.0), noise])
    sf.write(str(wav_path), full, 16000, subtype="PCM_16", format="WAV")
    segs = build_segment_plan(total_frames=len(full), sample_rate=16000, window_seconds=2.0, overlap_seconds=0.0)
    extracted = extractor.extract_wav_segment_embeddings(wav_path, segs)

    query = extractor.extract_waveform_embedding(_tone(440.0, 2.0), 16000)
    candidates = [
        StoredSegmentEmbeddingRecord(
            embedding_id=uuid.uuid4(),
            analysis_id=uuid.uuid4(),
            media_file_id=uuid.uuid4(),
            segment_id=uuid.uuid4(),
            segment_index=1,
            start_time=2.0,
            end_time=4.0,
            label="speech",
            model_name=query.model_name,
            model_version=query.model_version,
            dimension=128,
            vector=extracted[1].vector,
        ),
        StoredSegmentEmbeddingRecord(
            embedding_id=uuid.uuid4(),
            analysis_id=uuid.uuid4(),
            media_file_id=uuid.uuid4(),
            segment_id=uuid.uuid4(),
            segment_index=0,
            start_time=0.0,
            end_time=2.0,
            label="music",
            model_name=query.model_name,
            model_version=query.model_version,
            dimension=128,
            vector=extracted[0].vector,
        ),
    ]

    backend = ExactCosineVectorSearchBackend()
    hits = backend.rank_matches(query_vector=query.vector, candidates=candidates, min_similarity=0.5, limit=5)
    assert len(hits) >= 1
    assert hits[0].segment_index == 0
    assert hits[0].similarity > 0.99

    with pytest.raises(ValidationException) as dim_exc:
        cosine_similarity([1.0, 0.0], [1.0, 0.0, 0.0])
    assert dim_exc.value.error_code == "EMBEDDING_DIMENSION_MISMATCH"
