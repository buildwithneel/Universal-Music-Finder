#!/usr/bin/env bash
set -euo pipefail

echo "[start-worker] Starting Celery worker across backend queues..."
exec celery -A app.workers.celery_app:celery_app worker \
  --loglevel="${LOG_LEVEL:-INFO}" \
  --concurrency="${CELERY_WORKER_CONCURRENCY:-1}" \
  -Q default,media,recognition,analysis,metadata,maintenance
