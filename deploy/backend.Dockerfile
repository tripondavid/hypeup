# Backend for Railway: the api (public, $PORT) and the AI worker (private, 127.0.0.1:8001) in ONE container,
# because Railway volumes can't be shared between services and both need the same uploaded videos.
FROM python:3.13-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg unzip \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY apps/api/requirements.txt apps/api/requirements.txt
COPY services/ai-worker/requirements.txt services/ai-worker/requirements.txt
# FFmpeg comes from apt above, so the worker's static-ffmpeg fallback never downloads binaries at runtime.
RUN pip install --no-cache-dir -r apps/api/requirements.txt -r services/ai-worker/requirements.txt

COPY contracts contracts
COPY apps/api apps/api
COPY services/ai-worker services/ai-worker
COPY docs/pillar-1/stage-rehearsal.zip docs/pillar-1/stage-rehearsal.zip
COPY deploy/start-backend.sh deploy/start-backend.sh

# Safe defaults: the worker makes no paid AI calls unless MOCK_AI=false is set in Railway's variables.
ENV PYTHONUNBUFFERED=1 \
    MOCK_AI=true \
    WORKER_MODE=worker \
    AI_WORKER_URL=http://127.0.0.1:8001 \
    DATA_DIR=/data

CMD ["bash", "deploy/start-backend.sh"]
