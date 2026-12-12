#!/usr/bin/env bash
# Starts the worker (private) and the api (public) in one container; if either stops, the container exits and Railway
# restarts it. Everything that must survive a redeploy lives on the volume at $DATA_DIR (database and uploads).
set -euo pipefail
cd /app

DATA="${DATA_DIR:-/data}"
mkdir -p "$DATA/uploads"
ln -sfn "$DATA/uploads" /app/uploads            # api and worker both use <repo>/uploads
if [ ! -d "$DATA/uploads/demo" ]; then           # cached demo clips and the VOLT logo, first start only
  mkdir -p "$DATA/uploads/demo" && unzip -q -o -j docs/pillar-1/stage-rehearsal.zip -d "$DATA/uploads/demo"
fi
export DATABASE_URL="${DATABASE_URL:-sqlite:///$DATA/hypeup.db}"

(cd services/ai-worker && exec python -m uvicorn main:app --host 127.0.0.1 --port 8001) &
PYTHONPATH=/app:/app/apps/api python -m uvicorn --factory hypeup_api.main:create_app \
  --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips='*' &

wait -n
exit 1
