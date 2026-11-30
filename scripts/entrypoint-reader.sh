#!/bin/sh
set -eu
mkdir -p /app/data
chmod 0700 /app/data 2>/dev/null || true
if [ -f "${TELEGRAM_SESSION_PATH:-/app/data/telegram.session}" ]; then
  chmod 0600 "${TELEGRAM_SESSION_PATH:-/app/data/telegram.session}" 2>/dev/null || true
fi
alembic upgrade head
if [ -f /app/data/telegram_jobs.db ]; then
  chmod 0600 /app/data/telegram_jobs.db 2>/dev/null || true
fi
if [ "$#" -gt 0 ]; then
  exec "$@"
fi
exec tgjob-reader

