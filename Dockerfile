# syntax=docker/dockerfile:1

FROM node:22-alpine AS frontend-builder
WORKDIR /build/frontend

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/index.html frontend/tsconfig.json frontend/vite.config.ts ./
COPY frontend/src ./src
RUN npm run build


FROM python:3.12-slim-bookworm AS backend-builder
WORKDIR /app/backend

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY backend/pyproject.toml ./
COPY backend/app ./app
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -e .


FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    DATA_DIR=/data \
    HOST=0.0.0.0 \
    PORT=8000 \
    MAX_CONCURRENT_EXECUTIONS=5 \
    MAX_QUEUED_RUNS=50 \
    EXECUTION_TIMEOUT_SECONDS=1800 \
    BUILD_TIMEOUT_SECONDS=300 \
    MAX_UPLOAD_SIZE_MB=50 \
    MAX_FINISHED_RUNS=500 \
    LOG_LEVEL=INFO

RUN groupadd --gid 10001 appuser \
    && useradd --uid 10001 --gid 10001 --create-home --shell /bin/sh appuser \
    && mkdir -p /app/backend /app/frontend /data \
    && chown -R appuser:appuser /app /data

COPY --from=backend-builder --chown=appuser:appuser /opt/venv /opt/venv
COPY --chown=appuser:appuser backend/pyproject.toml /app/backend/pyproject.toml
COPY --chown=appuser:appuser backend/app /app/backend/app
COPY --chown=appuser:appuser test/packages /app/test/packages
COPY --from=frontend-builder --chown=appuser:appuser /build/frontend/dist /app/frontend/dist

WORKDIR /app/backend
USER appuser

VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; port = os.environ.get('PORT', '8000'); urllib.request.urlopen(f'http://127.0.0.1:{port}/api/health', timeout=3).read()"]

CMD ["sh", "-c", "exec uvicorn app.main:app --host \"${HOST:-0.0.0.0}\" --port \"${PORT:-8000}\" --log-level \"$(printf '%s' \"${LOG_LEVEL:-info}\" | tr '[:upper:]' '[:lower:]')\""]
