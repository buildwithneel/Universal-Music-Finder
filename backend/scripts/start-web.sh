#!/usr/bin/env bash
set -euo pipefail

echo "[start-web] Running database migrations (alembic upgrade head)..."
alembic upgrade head

echo "[start-web] Starting FastAPI Uvicorn server..."
exec uvicorn app.main:app \
  --host 0.0.0.0 \
  --port "${PORT:-8000}" \
  --workers "${WEB_CONCURRENCY:-1}" \
  --proxy-headers \
  --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-*}" \
  --timeout-graceful-shutdown 30
