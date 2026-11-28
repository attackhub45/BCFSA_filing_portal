#!/bin/bash
# Azure App Service startup command: bash startup.sh
# One worker only. Sessions and the store live in a single SQLite file.
export BCFSA_DB="${BCFSA_DB:-/home/data/bcfsa_prototype.db}"
mkdir -p "$(dirname "$BCFSA_DB")"
exec gunicorn -w 1 -k uvicorn.workers.UvicornWorker main:app \
  --bind "0.0.0.0:${PORT:-8000}" --timeout 120 --access-logfile -
