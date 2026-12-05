"""Celery application configuration backed by Redis broker and result backend."""

from celery import Celery
import ssl
from typing import Any

from app.config import Settings, get_settings


def create_celery_app(settings: Settings | None = None) -> Celery:
    """Create and configure the Celery application instance."""
    cfg = settings or get_settings()

    broker_url = cfg.resolved_celery_broker_url
    result_backend = cfg.resolved_celery_result_backend

    celery = Celery(
        "universal_music_finder",
        broker=broker_url,
        backend=result_backend,
        include=[
            "app.workers.media_tasks",
            "app.workers.recognition_tasks",
            "app.workers.analysis_tasks",
            "app.workers.metadata_tasks",
            "app.workers.cleanup_tasks",
        ],
    )

    transport_opts = {
        "socket_connect_timeout": cfg.celery_broker_connect_timeout_seconds,
        "socket_timeout": cfg.celery_broker_connect_timeout_seconds,
    }

    ssl_opts: dict[str, Any] | None = None
    if broker_url.startswith("rediss://") or result_backend.startswith("rediss://"):
        ssl_opts = {"ssl_cert_reqs": ssl.CERT_REQUIRED}

    conf_updates: dict[str, Any] = dict(
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
        task_always_eager=cfg.celery_task_always_eager,
        task_eager_propagates=True,
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        worker_concurrency=cfg.celery_worker_concurrency,
        worker_max_tasks_per_child=100,
        task_soft_time_limit=cfg.celery_task_soft_time_limit_seconds,
        task_time_limit=cfg.celery_task_time_limit_seconds,
        broker_connection_retry_on_startup=True,
        broker_pool_limit=3,
        broker_transport_options=transport_opts,
        result_backend_transport_options=transport_opts,
        task_routes={
            "app.workers.media_tasks.*": {"queue": "media"},
            "app.workers.recognition_tasks.*": {"queue": "recognition"},
            "app.workers.analysis_tasks.*": {"queue": "analysis"},
            "app.workers.metadata_tasks.*": {"queue": "metadata"},
            "app.workers.cleanup_tasks.*": {"queue": "maintenance"},
        },
        task_default_queue="default",
    )
    if ssl_opts is not None:
        if broker_url.startswith("rediss://"):
            conf_updates["broker_use_ssl"] = ssl_opts
        if result_backend.startswith("rediss://"):
            conf_updates["redis_backend_use_ssl"] = ssl_opts

    celery.conf.update(conf_updates)
    return celery


celery_app = create_celery_app()
