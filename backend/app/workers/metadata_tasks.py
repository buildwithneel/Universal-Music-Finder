"""Celery background task for asynchronous non-blocking song metadata enrichment."""

from typing import Any
import uuid

from app.config import get_settings
from app.core.logging import get_logger
from app.services.metadata_service import MetadataEnrichmentService
from app.workers.base import worker_db_session
from app.workers.celery_app import celery_app

logger = get_logger("workers.metadata")


@celery_app.task(name="app.workers.metadata_tasks.enrich_songs_metadata_job")
def enrich_songs_metadata_job(song_ids: list[str]) -> dict[str, Any]:
    """Asynchronously enrich newly recognized Song records without delaying recognition."""
    settings = get_settings()
    if not settings.metadata_enrichment_enabled:
        return {"status": "skipped", "reason": "disabled", "enriched": 0}

    service = MetadataEnrichmentService(settings=settings)
    enriched_count = 0
    cache_hits = 0
    errors: list[dict[str, str]] = []

    with worker_db_session() as db:
        for raw_id in song_ids:
            try:
                song_uuid = uuid.UUID(str(raw_id))
                _, cache_hit, song_errors = service.enrich_song(db=db, song_id=song_uuid)
                enriched_count += 1
                if cache_hit:
                    cache_hits += 1
                errors.extend(song_errors)
            except Exception as exc:
                logger.warning("Failed background metadata enrichment for song_id=%s: %s", raw_id, type(exc).__name__)
                db.rollback()
                errors.append({"song_id": str(raw_id), "error": type(exc).__name__})

    return {
        "status": "completed",
        "enriched": enriched_count,
        "cache_hits": cache_hits,
        "errors": errors,
    }
