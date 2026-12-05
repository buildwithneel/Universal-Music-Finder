"""Pydantic request and response schemas for audio classification, embeddings, and search."""

from datetime import datetime
from typing import Any
import uuid

from pydantic import BaseModel, ConfigDict, Field, model_validator


class AudioAnalysisRequest(BaseModel):
    """Optional configuration overrides for analyzing processed media segments."""

    extract_embeddings: bool = Field(
        default=True,
        description="Whether to extract and store normalized segment embeddings for similarity search.",
    )
    segment_window_seconds: float | None = Field(
        default=None,
        gt=0.5,
        le=60.0,
        description="Optional analysis window size in seconds (defaults to configured ML window).",
    )
    segment_overlap_seconds: float | None = Field(
        default=None,
        ge=0.0,
        le=30.0,
        description="Optional window overlap in seconds (must be smaller than window size).",
    )


class AudioEmbeddingMetadataResponse(BaseModel):
    """Safe metadata for a persisted segment embedding (omits internal storage details)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    segment_index: int
    start_time: float
    end_time: float
    model_name: str
    model_version: str
    dimension: int
    normalized: bool
    created_at: datetime


class AudioSegmentAnalysisResponse(BaseModel):
    """Public representation of one classified audio segment."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    segment_index: int
    start_time: float
    end_time: float
    duration_seconds: float
    label: str
    confidence: float | None = None
    music_score: float | None = None
    speech_score: float | None = None
    rms_dbfs: float | None = None
    recognition_recommended: bool
    embedding: AudioEmbeddingMetadataResponse | None = None


class AudioAnalysisResponse(BaseModel):
    """Complete segment-level classification and embedding metadata for an owned MediaFile."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    media_file_id: uuid.UUID
    job_id: uuid.UUID | None = None
    status: str
    classifier_model_name: str | None = None
    classifier_model_version: str | None = None
    embedding_model_name: str | None = None
    embedding_model_version: str | None = None
    embedding_dimension: int | None = None
    device_used: str | None = None
    confidence_supported: bool
    duration_seconds: float | None = None
    total_segments: int
    music_segments: int
    speech_segments: int
    mixed_segments: int
    silence_segments: int
    recognition_recommended_segments: int
    summary: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    analyzed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    segments: list[AudioSegmentAnalysisResponse] = Field(default_factory=list)


class AudioSimilaritySearchRequest(BaseModel):
    """Query parameters for searching similar audio segments among owned embeddings."""

    source_embedding_id: uuid.UUID | None = Field(
        default=None,
        description="Search using an existing owned segment embedding ID.",
    )
    source_analysis_id: uuid.UUID | None = Field(
        default=None,
        description="Search using a segment from an existing owned AudioAnalysis.",
    )
    source_segment_index: int = Field(
        default=0,
        ge=0,
        description="Segment index within source_analysis_id when source_analysis_id is supplied.",
    )
    query_vector: list[float] | None = Field(
        default=None,
        min_length=8,
        max_length=4096,
        description="Explicit embedding vector to search against owned stored embeddings.",
    )
    model_name: str | None = Field(
        default=None,
        max_length=64,
        description="Optional filter restricting candidates to a specific embedding model.",
    )
    model_version: str | None = Field(
        default=None,
        max_length=64,
        description="Optional filter restricting candidates to a specific model version.",
    )
    min_similarity: float | None = Field(
        default=None,
        ge=-1.0,
        le=1.0,
        description="Minimum cosine similarity threshold [-1.0, 1.0].",
    )
    limit: int = Field(
        default=10,
        ge=1,
        le=200,
        description="Maximum number of ranked matches to return.",
    )
    exclude_source_analysis: bool = Field(
        default=True,
        description="Whether to exclude segments belonging to the same source analysis.",
    )
    exclude_media_id: uuid.UUID | None = Field(
        default=None,
        description="Optional media file ID to exclude from candidate matches.",
    )

    @model_validator(mode="after")
    def validate_query_source(self) -> "AudioSimilaritySearchRequest":
        """Ensure exactly one query source category is provided."""
        sources = [
            self.source_embedding_id is not None,
            self.source_analysis_id is not None,
            self.query_vector is not None,
        ]
        if sum(sources) != 1:
            raise ValueError(
                "Provide exactly one of 'source_embedding_id', 'source_analysis_id', or 'query_vector'"
            )
        return self


class AudioSimilarityHitResponse(BaseModel):
    """Ranked similarity match describing acoustic/timbral resemblance only."""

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


class AudioSimilaritySearchResponse(BaseModel):
    """Ranked similarity search response with explicit identity disclaimer."""

    query_model_name: str | None = None
    query_model_version: str | None = None
    query_dimension: int
    vector_backend: str
    similarity_metric: str
    min_similarity: float
    disclaimer: str
    total_matches: int
    matches: list[AudioSimilarityHitResponse] = Field(default_factory=list)
