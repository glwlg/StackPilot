FROM node:24-bookworm-slim AS frontend-build
WORKDIR /build/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    STACKPILOT_ENVIRONMENT=production \
    STACKPILOT_DATA_DIR=/data \
    STACKPILOT_DATABASE_URL=sqlite+aiosqlite:////data/stackpilot.db \
    STACKPILOT_MANAGED_APPS_DIR=/data/apps \
    STACKPILOT_FILE_WORKSPACE_DIR=/data/files \
    STACKPILOT_BACKUP_DIR=/data/backups \
    STACKPILOT_FRONTEND_DIR=/app/app/static/dist

WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl systemd \
    && install -m 0755 -d /usr/libexec/docker/cli-plugins \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY --from=frontend-build /build/frontend/dist ./app/static/dist
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 CMD curl -fsS http://127.0.0.1:8080/api/health || exit 1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
