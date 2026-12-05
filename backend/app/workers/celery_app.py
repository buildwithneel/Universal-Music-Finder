"""Celery application configuration backed by Redis broker and result backend."""

from celery import Celery

from app.config import Settings, get_settings


def create_celery_app(settings: Settings | None = None) -> Celery:
    """Create and configure the Celery application instance."""
    cfg = settings or get_settings()

    celery = Celery(
        "universal_music_finder",
        broker=cfg.resolved_celery_broker_url,
        backend=cfg.resolved_celery_result_backend,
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

    celery.conf.update(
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
        task_soft_time_limit=cfg.celery_task_soft_time_limit_seconds,
        task_time_limit=cfg.celery_task_time_limit_seconds,
        broker_connection_retry_on_startup=True,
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
    return celery


celery_app = create_celery_app()
