#!/usr/bin/env bash
# Start the ai-worker on port 8001 from the repo root, so `contracts` and `uploads/` resolve.
set -euo pipefail
cd "$(dirname "$0")/../.."
PY="services/ai-worker/.venv/bin/python"; [ -x "$PY" ] || PY=python3
PYTHONPATH=".:services/ai-worker" exec "$PY" -m uvicorn main:app --app-dir services/ai-worker --host 0.0.0.0 --port "${WORKER_PORT:-8001}" "$@"
