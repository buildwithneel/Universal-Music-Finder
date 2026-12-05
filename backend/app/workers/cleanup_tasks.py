"""Celery maintenance tasks for temporary processing workspace cleanup."""

from pathlib import Path
import shutil
import time

from app.config import get_settings
from app.core.logging import get_logger
from app.workers.celery_app import celery_app

logger = get_logger("workers.cleanup")


@celery_app.task(name="app.workers.cleanup_tasks.cleanup_temp_workspaces")
def cleanup_temp_workspaces(max_age_hours: int = 24) -> dict[str, int]:
    """Remove stale temporary processing directories older than max_age_hours."""
    settings = get_settings()
    base_dir = Path(settings.temp_storage_dir).resolve()
    if not base_dir.is_dir():
        return {"removed_directories": 0}

    cutoff = time.time() - (max_age_hours * 3600)
    removed = 0

    for entry in base_dir.iterdir():
        if not entry.is_dir():
            continue
        try:
            if entry.stat().st_mtime < cutoff:
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
        except OSError:
            logger.warning("Skipping inaccessible temp workspace during cleanup")

    return {"removed_directories": removed}
