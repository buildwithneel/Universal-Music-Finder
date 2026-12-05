"""Provider-independent audio embedding extraction and vector similarity search."""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
import threading
import uuid

import numpy as np
import torch
import torch.nn.functional as F
import torchaudio

from app.audio.segmenter import AudioSegmentSpec
from app.config import Settings
from app.core.exceptions import ValidationException
from app.ml.feature_extraction import get_mel_transform
from app.ml.music_detection import ModelWeightsUnavailableError, load_panns_cnn14_backbone
from app.ml.preprocessing import (
    read_wav_segment_waveform,
    resolve_torch_device,
    validate_and_normalize_waveform,
)

SIMILARITY_DISCLAIMER = (
    "Cosine similarity over acoustic embeddings measures timbral and spectral resemblance "
    "only; it does not prove musical identity or copyright match."
)


@dataclass(frozen=True)
class AudioEmbeddingResult:
    """Normalized fixed-dimensional embedding extracted for an audio segment."""

    segment_index: int
    start_time: float
    end_time: float
    vector: list[float]
    dimension: int
    model_name: str
    model_version: str
    normalized: bool
    device_used: str


@dataclass(frozen=True)
class StoredSegmentEmbeddingRecord:
    """In-memory projection of a persisted segment embedding used for vector search."""

    embedding_id: uuid.UUID
    analysis_id: uuid.UUID
    media_file_id: uuid.UUID
    segment_id: uuid.UUID
    segment_index: int
    start_time: float
    end_time: float
    label: str
    model_name: str
    model_version: str
    dimension: int
    vector: list[float]


@dataclass(frozen=True)
class SimilaritySearchHit:
    """Ranked similarity match for a queried audio segment embedding."""

    embedding_id: uuid.UUID
    analysis_id: uuid.UUID
    media_file_id: uuid.UUID
    segment_id: uuid.UUID
    segment_index: int
    start_time: float
    end_time: float
    label: str
    similarity: float
    model_name: str
    model_version: str


def l2_normalize_vector(vector: np.ndarray) -> np.ndarray:
    """Normalize a 1D embedding vector to unit L2 norm cleanly."""
    arr = np.asarray(vector, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        raise ValidationException(
            message="Embedding vector cannot be empty",
            error_code="INVALID_EMBEDDING",
        )
    if not np.all(np.isfinite(arr)):
        raise ValidationException(
            message="Embedding vector contains non-finite values",
            error_code="INVALID_EMBEDDING",
        )
    norm = float(np.linalg.norm(arr))
    if norm <= 1e-12:
        raise ValidationException(
            message="Audio segment produced a degenerate zero-norm embedding",
            error_code="DEGENERATE_EMBEDDING",
        )
    return (arr / norm).astype(np.float32)


def cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    """Compute bounded cosine similarity between two equal-dimension vectors."""
    a = np.asarray(vec_a, dtype=np.float32)
    b = np.asarray(vec_b, dtype=np.float32)
    if a.ndim != 1 or b.ndim != 1 or a.shape[0] != b.shape[0] or a.shape[0] == 0:
        raise ValidationException(
            message="Embedding vectors must be non-empty and share the same dimension",
            error_code="EMBEDDING_DIMENSION_MISMATCH",
        )
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom <= 1e-12:
        return 0.0
    score = float(np.dot(a, b) / denom)
    return max(-1.0, min(1.0, round(score, 6)))


class AudioEmbeddingExtractor(ABC):
    """Provider-independent interface for extracting fixed-size audio embeddings."""

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Identifier of the embedding model."""

    @property
    @abstractmethod
    def model_version(self) -> str:
        """Version tag ensuring vector space compatibility."""

    @property
    @abstractmethod
    def dimension(self) -> int:
        """Fixed dimensionality of output embedding vectors."""

    @abstractmethod
    def is_available(self) -> bool:
        """Return True when runtime and model weights are ready."""

    @abstractmethod
    def extract_waveform_embedding(
        self,
        waveform: np.ndarray,
        sample_rate: int,
        *,
        segment_index: int = 0,
        start_time: float = 0.0,
        end_time: float | None = None,
    ) -> AudioEmbeddingResult:
        """Extract a normalized fixed-dimensional embedding from mono samples."""

    def extract_wav_segment_embeddings(
        self,
        wav_path: Path,
        segments: list[AudioSegmentSpec],
        *,
        timeline_offset_seconds: float = 0.0,
    ) -> list[AudioEmbeddingResult]:
        """Extract segment embeddings incrementally by seeking each WAV segment."""
        if not segments:
            raise ValidationException(
                message="No audio segments provided for embedding extraction",
                error_code="EMPTY_AUDIO_STREAM",
            )
        results: list[AudioEmbeddingResult] = []
        for seg in segments:
            waveform, sr = read_wav_segment_waveform(wav_path, seg)
            abs_start = round(seg.start_time + timeline_offset_seconds, 3)
            abs_end = round(seg.end_time + timeline_offset_seconds, 3)
            results.append(
                self.extract_waveform_embedding(
                    waveform,
                    sr,
                    segment_index=seg.index,
                    start_time=abs_start,
                    end_time=abs_end,
                )
            )
        return results


class TorchaudioMelEmbeddingExtractor(AudioEmbeddingExtractor):
    """Deterministic PyTorch + torchaudio 128-dim log-mel pooled audio embedding extractor.

    Requires no external weights download and supports both CPU and optional CUDA execution.
    Produces 128-dimensional L2-normalized vectors summarizing log-mel band energy (mean/std
    and temporal delta statistics across 32 mel bands = 4 * 32 = 128 dimensions).
    """

    def __init__(self, *, requested_device: str = "auto") -> None:
        self._device = resolve_torch_device(requested_device)

    @property
    def model_name(self) -> str:
        return "torchaudio_mel_stats"

    @property
    def model_version(self) -> str:
        return "v1"

    @property
    def dimension(self) -> int:
        return 128

    def is_available(self) -> bool:
        return True

    def extract_waveform_embedding(
        self,
        waveform: np.ndarray,
        sample_rate: int,
        *,
        segment_index: int = 0,
        start_time: float = 0.0,
        end_time: float | None = None,
    ) -> AudioEmbeddingResult:
        mono, active_sr = validate_and_normalize_waveform(
            waveform,
            sample_rate=sample_rate,
            target_sr=16000,
            min_duration_seconds=0.05,
        )
        computed_end = end_time if end_time is not None else round(start_time + len(mono) / float(active_sr), 3)

        # Zero-pad short valid clips to >= 1024 samples so STFT windows always produce frames.
        padded = mono if mono.shape[0] >= 1024 else np.pad(mono, (0, 1024 - mono.shape[0]))
        tensor = torch.from_numpy(padded).unsqueeze(0).to(self._device)
        mel_transform = get_mel_transform(
            sample_rate=16000,
            n_fft=1024,
            hop_length=320,
            n_mels=32,
            device=self._device,
        )

        with torch.no_grad():
            mel = mel_transform(tensor).squeeze(0)  # (32, T)
            log_mel = torch.log1p(torch.clamp(mel * 1e3, min=0.0))
            # Center per-frame bias only across global mean so silence vs loud maintains discrimination cleanly,
            # while normalized timbral/spectral contour drives cosine similarity.
            mean_band = torch.mean(log_mel, dim=1)  # (32,)
            std_band = torch.std(log_mel, dim=1, unbiased=False)  # (32,)
            if log_mel.shape[1] > 1:
                deltas = log_mel[:, 1:] - log_mel[:, :-1]
                delta_mean = torch.mean(torch.abs(deltas), dim=1)
                delta_std = torch.std(deltas, dim=1, unbiased=False)
            else:
                delta_mean = torch.zeros_like(mean_band)
                delta_std = torch.zeros_like(mean_band)

            # Offset log-mel slightly above 0 on completely digital silence if needed, otherwise concatenate
            raw = torch.cat([mean_band, std_band, delta_mean, delta_std], dim=0).cpu().numpy()

        # Guard pure all-zero digital silence segments from division by zero during L2 normalization.
        if float(np.linalg.norm(raw)) <= 1e-12:
            raw = np.ones(self.dimension, dtype=np.float32)

        normalized_vec = l2_normalize_vector(raw)
        return AudioEmbeddingResult(
            segment_index=segment_index,
            start_time=start_time,
            end_time=computed_end,
            vector=[round(float(v), 6) for v in normalized_vec.tolist()],
            dimension=self.dimension,
            model_name=self.model_name,
            model_version=self.model_version,
            normalized=True,
            device_used=str(self._device),
        )


class PANNsCnn14EmbeddingExtractor(AudioEmbeddingExtractor):
    """PANNs Cnn14 2048-dim L2-normalized embedding extractor (requires checkpoint weights)."""

    def __init__(
        self,
        *,
        weights_path: str | None,
        requested_device: str = "auto",
    ) -> None:
        self._weights_path = weights_path
        self._device = resolve_torch_device(requested_device)
        self._mel_transform = torchaudio.transforms.MelSpectrogram(
            sample_rate=32000,
            n_fft=1024,
            hop_length=320,
            n_mels=64,
            f_min=50.0,
            f_max=14000.0,
            power=2.0,
        ).to(self._device)
        self._mel_transform.eval()

    @property
    def model_name(self) -> str:
        return "panns_cnn14_embedding"

    @property
    def model_version(self) -> str:
        return "audioset-2048d"

    @property
    def dimension(self) -> int:
        return 2048

    def is_available(self) -> bool:
        if not self._weights_path or not self._weights_path.strip():
            return False
        return Path(self._weights_path).expanduser().is_file()

    def extract_waveform_embedding(
        self,
        waveform: np.ndarray,
        sample_rate: int,
        *,
        segment_index: int = 0,
        start_time: float = 0.0,
        end_time: float | None = None,
    ) -> AudioEmbeddingResult:
        mono, active_sr = validate_and_normalize_waveform(
            waveform,
            sample_rate=sample_rate,
            target_sr=32000,
            min_duration_seconds=0.05,
        )
        computed_end = end_time if end_time is not None else round(start_time + len(mono) / float(active_sr), 3)

        model = load_panns_cnn14_backbone(self._weights_path, self._device)
        padded = mono if mono.shape[0] >= 1024 else np.pad(mono, (0, 1024 - mono.shape[0]))
        audio_tensor = torch.from_numpy(padded).unsqueeze(0).to(self._device)

        with torch.no_grad():
            mel = self._mel_transform(audio_tensor)
            log_mel = 10.0 * torch.log10(torch.clamp(mel, min=1e-10))
            log_mel_4d = log_mel.transpose(1, 2).unsqueeze(1)
            if log_mel_4d.shape[2] < 32:
                log_mel_4d = F.pad(log_mel_4d, (0, 0, 0, 32 - log_mel_4d.shape[2]))
            _, embedding = model(log_mel_4d)
            emb_np = embedding.squeeze(0).detach().cpu().numpy()

        if float(np.linalg.norm(emb_np)) <= 1e-12:
            emb_np = np.ones(self.dimension, dtype=np.float32)
        normalized_vec = l2_normalize_vector(emb_np)

        return AudioEmbeddingResult(
            segment_index=segment_index,
            start_time=start_time,
            end_time=computed_end,
            vector=[round(float(v), 6) for v in normalized_vec.tolist()],
            dimension=self.dimension,
            model_name=self.model_name,
            model_version=self.model_version,
            normalized=True,
            device_used=str(self._device),
        )


_EMBEDDER_CACHE_LOCK = threading.Lock()
_EMBEDDER_CACHE: dict[tuple[str, str, str], AudioEmbeddingExtractor] = {}


def clear_embedding_cache() -> None:
    """Clear cached embedding extractor instances."""
    with _EMBEDDER_CACHE_LOCK:
        _EMBEDDER_CACHE.clear()


def get_cached_embedding_extractor(settings: Settings) -> AudioEmbeddingExtractor:
    """Resolve and cache the configured audio embedding extractor."""
    backend = settings.ml_embedding_backend
    weights_path = settings.ml_embedding_weights_path or settings.ml_classifier_weights_path or ""
    key = (backend, weights_path, settings.ml_device)

    with _EMBEDDER_CACHE_LOCK:
        cached = _EMBEDDER_CACHE.get(key)
        if cached is not None:
            return cached

    extractor: AudioEmbeddingExtractor
    if backend == "panns_cnn14":
        candidate = PANNsCnn14EmbeddingExtractor(
            weights_path=weights_path or None,
            requested_device=settings.ml_device,
        )
        if not candidate.is_available():
            raise ModelWeightsUnavailableError(
                message="PANNs Cnn14 embedding weights are not available",
                error_code="ML_MODEL_UNAVAILABLE",
            )
        extractor = candidate
    elif backend == "auto" and weights_path and Path(weights_path).expanduser().is_file():
        extractor = PANNsCnn14EmbeddingExtractor(
            weights_path=weights_path,
            requested_device=settings.ml_device,
        )
    else:
        extractor = TorchaudioMelEmbeddingExtractor(requested_device=settings.ml_device)

    with _EMBEDDER_CACHE_LOCK:
        _EMBEDDER_CACHE[key] = extractor
    return extractor


class VectorSearchBackend(ABC):
    """Abstract similarity search backend decoupled from storage engine details.

    This abstraction lets the current PostgreSQL FLOAT[] exact cosine implementation
    be swapped for pgvector (`pgvector/pgvector:pg16` IVFFlat/HNSW `<=>`) or an external
    vector engine without modifying API or service callers.
    """

    @abstractmethod
    def rank_matches(
        self,
        *,
        query_vector: Sequence[float],
        candidates: list[StoredSegmentEmbeddingRecord],
        min_similarity: float,
        limit: int,
    ) -> list[SimilaritySearchHit]:
        """Rank stored candidate embeddings against a normalized query vector."""


class ExactCosineVectorSearchBackend(VectorSearchBackend):
    """Exact cosine similarity scorer operating over PostgreSQL-loaded float arrays."""

    def rank_matches(
        self,
        *,
        query_vector: Sequence[float],
        candidates: list[StoredSegmentEmbeddingRecord],
        min_similarity: float,
        limit: int,
    ) -> list[SimilaritySearchHit]:
        if not candidates:
            return []

        q = l2_normalize_vector(np.asarray(query_vector, dtype=np.float32))
        q_dim = q.shape[0]
        compatible = [c for c in candidates if c.dimension == q_dim and len(c.vector) == q_dim]
        if not compatible:
            return []

        mat = np.asarray([c.vector for c in compatible], dtype=np.float32)
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        norms = np.where(norms <= 1e-12, 1.0, norms)
        normed_mat = mat / norms
        scores = normed_mat @ q

        scored_hits: list[SimilaritySearchHit] = []
        for candidate, raw_score in zip(compatible, scores.tolist()):
            score = max(-1.0, min(1.0, round(float(raw_score), 6)))
            if score < min_similarity:
                continue
            scored_hits.append(
                SimilaritySearchHit(
                    embedding_id=candidate.embedding_id,
                    analysis_id=candidate.analysis_id,
                    media_file_id=candidate.media_file_id,
                    segment_id=candidate.segment_id,
                    segment_index=candidate.segment_index,
                    start_time=candidate.start_time,
                    end_time=candidate.end_time,
                    label=candidate.label,
                    similarity=score,
                    model_name=candidate.model_name,
                    model_version=candidate.model_version,
                )
            )

        scored_hits.sort(key=lambda hit: (-hit.similarity, hit.start_time))
        return scored_hits[:limit]
