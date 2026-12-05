"""Database-backed audio classification, embedding extraction, and similarity search service."""

from datetime import datetime, timezone
import math
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.audio.segmenter import build_segment_plan, inspect_wav_file
from app.config import Settings
from app.core.exceptions import (
    AppException,
    ForbiddenException,
    NotFoundException,
    ValidationException,
)
from app.core.logging import get_logger
from app.ml.embeddings import (
    SIMILARITY_DISCLAIMER,
    AudioEmbeddingExtractor,
    AudioEmbeddingResult,
    ExactCosineVectorSearchBackend,
    StoredSegmentEmbeddingRecord,
    VectorSearchBackend,
    get_cached_embedding_extractor,
)
from app.ml.music_detection import (
    AudioSegmentClassifier,
    SegmentClassificationResult,
    get_cached_audio_classifier,
)
from app.models.audio_analysis import (
    AudioAnalysis,
    AudioEmbedding,
    AudioSegmentAnalysis,
)
from app.models.user import User
from app.schemas.audio_analysis import (
    AudioAnalysisRequest,
    AudioSimilarityHitResponse,
    AudioSimilaritySearchRequest,
    AudioSimilaritySearchResponse,
)
from app.services.media_service import get_user_media_file
from app.services.storage_service import StorageBackend
from app.utils.file_handler import TemporaryProcessingWorkspace

logger = get_logger("services.audio_analysis")


def analyze_media_file(
    *,
    db: Session,
    user: User,
    media_id: uuid.UUID,
    settings: Settings,
    storage: StorageBackend,
    request: AudioAnalysisRequest | None = None,
    job_id: uuid.UUID | None = None,
    classifier: AudioSegmentClassifier | None = None,
    embedder: AudioEmbeddingExtractor | None = None,
) -> AudioAnalysis:
    """Classify segments and optionally extract normalized embeddings for an owned MediaFile."""
    media = get_user_media_file(db=db, user=user, media_id=media_id)

    if media.upload_status != "processed" or not media.processed_storage_key:
        raise ValidationException(
            message="Media file must be processed before audio analysis can run",
            error_code="MEDIA_NOT_PROCESSED",
        )

    if not storage.exists(media.processed_storage_key):
        raise NotFoundException(
            message="Processed audio file is missing from storage",
            error_code="PROCESSED_AUDIO_MISSING",
        )

    cfg_request = request or AudioAnalysisRequest()
    window_seconds = (
        cfg_request.segment_window_seconds
        if cfg_request.segment_window_seconds is not None
        else settings.ml_analysis_segment_seconds
    )
    overlap_seconds = (
        cfg_request.segment_overlap_seconds
        if cfg_request.segment_overlap_seconds is not None
        else settings.ml_analysis_overlap_seconds
    )
    if overlap_seconds >= window_seconds:
        raise ValidationException(
            message="Segment overlap must be smaller than segment window duration",
            error_code="INVALID_SEGMENT_CONFIG",
        )

    use_preprocessed = bool(
        media.preprocessed_storage_key and storage.exists(media.preprocessed_storage_key)
    )
    active_storage_key = (
        media.preprocessed_storage_key if use_preprocessed else media.processed_storage_key
    )
    timeline_offset = float(media.trim_offset_seconds or 0.0) if use_preprocessed else 0.0

    analysis = AudioAnalysis(
        user_id=user.id,
        media_file_id=media.id,
        job_id=job_id,
        status="processing",
        duration_seconds=media.duration_seconds,
    )
    db.add(analysis)
    db.commit()
    db.refresh(analysis)

    active_classifier = classifier or get_cached_audio_classifier(settings)
    active_embedder: AudioEmbeddingExtractor | None = None
    if cfg_request.extract_embeddings:
        active_embedder = embedder or get_cached_embedding_extractor(settings)

    try:
        with TemporaryProcessingWorkspace(settings.temp_storage_dir) as workspace:
            local_wav = workspace / "analysis_input.wav"
            storage.materialize_to_path(active_storage_key, local_wav)

            wav_meta = inspect_wav_file(local_wav)
            segments = build_segment_plan(
                total_frames=wav_meta.total_frames,
                sample_rate=wav_meta.sample_rate,
                window_seconds=window_seconds,
                overlap_seconds=overlap_seconds,
                min_segment_duration_seconds=settings.min_segment_duration_seconds,
                max_segments=settings.ml_max_analysis_segments,
            )

            classifications: list[SegmentClassificationResult] = active_classifier.classify_wav_segments(
                local_wav,
                segments,
                timeline_offset_seconds=timeline_offset,
            )

            embeddings_by_index: dict[int, AudioEmbeddingResult] = {}
            if active_embedder is not None:
                emb_results = active_embedder.extract_wav_segment_embeddings(
                    local_wav,
                    segments,
                    timeline_offset_seconds=timeline_offset,
                )
                embeddings_by_index = {emb.segment_index: emb for emb in emb_results}
    except AppException as exc:
        analysis.status = "failed"
        analysis.error_code = exc.error_code
        analysis.error_message = exc.message
        analysis.analyzed_at = datetime.now(timezone.utc)
        db.commit()
        raise
    except Exception:
        analysis.status = "failed"
        analysis.error_code = "AUDIO_ANALYSIS_ERROR"
        analysis.error_message = "Unexpected error during audio classification and embedding extraction"
        analysis.analyzed_at = datetime.now(timezone.utc)
        db.commit()
        logger.exception("Unexpected error during audio analysis media_id=%s", media_id)
        raise

    now = datetime.now(timezone.utc)
    counts = {"music": 0, "speech": 0, "mixed": 0, "silence": 0}
    rec_recommended_count = 0

    for seg_spec, pred in zip(segments, classifications):
        counts[pred.label] = counts.get(pred.label, 0) + 1
        if pred.recognition_recommended:
            rec_recommended_count += 1

        seg_row = AudioSegmentAnalysis(
            analysis_id=analysis.id,
            segment_index=pred.segment_index,
            start_time=pred.start_time,
            end_time=pred.end_time,
            duration_seconds=seg_spec.duration_seconds,
            label=pred.label,
            confidence=pred.confidence,
            music_score=pred.music_score,
            speech_score=pred.speech_score,
            rms_dbfs=pred.rms_dbfs,
            recognition_recommended=pred.recognition_recommended,
        )
        db.add(seg_row)
        db.flush()

        emb = embeddings_by_index.get(pred.segment_index)
        if emb is not None:
            db.add(
                AudioEmbedding(
                    user_id=user.id,
                    media_file_id=media.id,
                    analysis_id=analysis.id,
                    segment_id=seg_row.id,
                    segment_index=emb.segment_index,
                    start_time=emb.start_time,
                    end_time=emb.end_time,
                    model_name=emb.model_name,
                    model_version=emb.model_version,
                    dimension=emb.dimension,
                    normalized=emb.normalized,
                    vector=emb.vector,
                )
            )

    analysis.status = "completed"
    analysis.classifier_model_name = active_classifier.model_name
    analysis.classifier_model_version = active_classifier.model_version
    analysis.embedding_model_name = active_embedder.model_name if active_embedder else None
    analysis.embedding_model_version = active_embedder.model_version if active_embedder else None
    analysis.embedding_dimension = active_embedder.dimension if active_embedder else None
    analysis.device_used = classifications[0].device_used if classifications else "cpu"
    analysis.confidence_supported = active_classifier.confidence_supported
    analysis.total_segments = len(classifications)
    analysis.music_segments = counts["music"]
    analysis.speech_segments = counts["speech"]
    analysis.mixed_segments = counts["mixed"]
    analysis.silence_segments = counts["silence"]
    analysis.recognition_recommended_segments = rec_recommended_count
    analysis.analyzed_at = now
    analysis.error_code = None
    analysis.error_message = None
    analysis.summary = {
        "window_seconds": window_seconds,
        "overlap_seconds": overlap_seconds,
        "timeline_offset_seconds": timeline_offset,
        "preprocessed_audio_used": use_preprocessed,
        "embeddings_extracted": len(embeddings_by_index),
        "vector_backend": "postgres_float_array_exact_cosine",
        "pgvector_enabled": False,
    }

    db.commit()
    return get_user_audio_analysis(db=db, user=user, analysis_id=analysis.id)


def get_user_audio_analysis(
    *,
    db: Session,
    user: User,
    analysis_id: uuid.UUID,
) -> AudioAnalysis:
    """Retrieve an AudioAnalysis with ordered segments and embedding metadata, enforcing ownership."""
    stmt = (
        select(AudioAnalysis)
        .options(
            selectinload(AudioAnalysis.segments).selectinload(AudioSegmentAnalysis.embedding)
        )
        .where(AudioAnalysis.id == analysis_id)
    )
    analysis = db.scalar(stmt)
    if analysis is None:
        raise NotFoundException(
            message="Audio analysis record not found",
            error_code="AUDIO_ANALYSIS_NOT_FOUND",
        )
    if analysis.user_id != user.id:
        raise ForbiddenException(
            message="You do not have permission to access this audio analysis",
            error_code="AUDIO_ANALYSIS_ACCESS_DENIED",
        )
    return analysis


def search_similar_audio_segments(
    *,
    db: Session,
    user: User,
    payload: AudioSimilaritySearchRequest,
    settings: Settings,
    vector_backend: VectorSearchBackend | None = None,
) -> AudioSimilaritySearchResponse:
    """Search owned stored segment embeddings for acoustically similar segments."""
    if payload.limit > settings.ml_similarity_max_limit:
        raise ValidationException(
            message=f"Search limit cannot exceed configured maximum ({settings.ml_similarity_max_limit})",
            error_code="SEARCH_LIMIT_EXCEEDED",
        )

    min_similarity = (
        payload.min_similarity
        if payload.min_similarity is not None
        else settings.ml_similarity_default_threshold
    )

    query_vector: list[float]
    query_model_name = payload.model_name
    query_model_version = payload.model_version
    source_analysis_id: uuid.UUID | None = None

    if payload.source_embedding_id is not None:
        src_emb = db.scalar(
            select(AudioEmbedding).where(AudioEmbedding.id == payload.source_embedding_id)
        )
        if src_emb is None:
            raise NotFoundException(
                message="Source audio embedding not found",
                error_code="EMBEDDING_NOT_FOUND",
            )
        if src_emb.user_id != user.id:
            raise ForbiddenException(
                message="You do not have permission to use this audio embedding",
                error_code="EMBEDDING_ACCESS_DENIED",
            )
        query_vector = list(src_emb.vector)
        query_model_name = query_model_name or src_emb.model_name
        query_model_version = query_model_version or src_emb.model_version
        source_analysis_id = src_emb.analysis_id
    elif payload.source_analysis_id is not None:
        analysis = get_user_audio_analysis(
            db=db,
            user=user,
            analysis_id=payload.source_analysis_id,
        )
        target_seg = next(
            (s for s in analysis.segments if s.segment_index == payload.source_segment_index),
            None,
        )
        if target_seg is None or target_seg.embedding is None:
            raise NotFoundException(
                message="Requested source segment embedding does not exist in this analysis",
                error_code="EMBEDDING_NOT_FOUND",
            )
        query_vector = list(target_seg.embedding.vector)
        query_model_name = query_model_name or target_seg.embedding.model_name
        query_model_version = query_model_version or target_seg.embedding.model_version
        source_analysis_id = analysis.id
    else:
        assert payload.query_vector is not None
        if not all(isinstance(v, (int, float)) and math.isfinite(float(v)) for v in payload.query_vector):
            raise ValidationException(
                message="Query embedding vector must contain only finite numeric values",
                error_code="INVALID_QUERY_VECTOR",
            )
        query_vector = [float(v) for v in payload.query_vector]

    query_dim = len(query_vector)
    filters = [
        AudioEmbedding.user_id == user.id,
        AudioEmbedding.dimension == query_dim,
    ]
    if query_model_name is not None:
        filters.append(AudioEmbedding.model_name == query_model_name)
    if query_model_version is not None:
        filters.append(AudioEmbedding.model_version == query_model_version)
    if payload.exclude_source_analysis and source_analysis_id is not None:
        filters.append(AudioEmbedding.analysis_id != source_analysis_id)
    if payload.exclude_media_id is not None:
        filters.append(AudioEmbedding.media_file_id != payload.exclude_media_id)

    stmt = (
        select(AudioEmbedding, AudioSegmentAnalysis.label)
        .join(AudioSegmentAnalysis, AudioEmbedding.segment_id == AudioSegmentAnalysis.id)
        .where(*filters)
    )
    rows = db.execute(stmt).all()

    candidates = [
        StoredSegmentEmbeddingRecord(
            embedding_id=emb.id,
            analysis_id=emb.analysis_id,
            media_file_id=emb.media_file_id,
            segment_id=emb.segment_id,
            segment_index=emb.segment_index,
            start_time=emb.start_time,
            end_time=emb.end_time,
            label=seg_label,
            model_name=emb.model_name,
            model_version=emb.model_version,
            dimension=emb.dimension,
            vector=list(emb.vector),
        )
        for emb, seg_label in rows
    ]

    backend = vector_backend or ExactCosineVectorSearchBackend()
    hits = backend.rank_matches(
        query_vector=query_vector,
        candidates=candidates,
        min_similarity=min_similarity,
        limit=payload.limit,
    )

    return AudioSimilaritySearchResponse(
        query_model_name=query_model_name,
        query_model_version=query_model_version,
        query_dimension=query_dim,
        vector_backend="postgres_float_array_exact_cosine",
        similarity_metric="cosine",
        min_similarity=min_similarity,
        disclaimer=SIMILARITY_DISCLAIMER,
        total_matches=len(hits),
        matches=[
            AudioSimilarityHitResponse(
                embedding_id=h.embedding_id,
                analysis_id=h.analysis_id,
                media_file_id=h.media_file_id,
                segment_id=h.segment_id,
                segment_index=h.segment_index,
                start_time=h.start_time,
                end_time=h.end_time,
                label=h.label,
                similarity=h.similarity,
                model_name=h.model_name,
                model_version=h.model_version,
            )
            for h in hits
        ],
    )
