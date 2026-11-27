# Stage 1: Build React/Vite frontend
FROM node:22-alpine AS frontend-builder
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci || npm install
COPY frontend/ ./
RUN npm run build

# Stage 2: Python 3.12 + uv runtime serving FastAPI + static UI as non-root user
FROM python:3.12-slim AS runtime
WORKDIR /app

# Install uv from official distroless image
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH" \
    STATIC_DIR=/app/static

# Create non-root user and group
RUN groupadd --gid 10001 appuser \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin appuser

# Install strictly pinned dependencies from uv.lock (--frozen)
COPY backend/pyproject.toml backend/uv.lock backend/alembic.ini ./
COPY backend/migrations ./migrations
COPY backend/metis ./metis

RUN uv sync --frozen --no-dev --no-editable

# Copy built frontend static assets
COPY --from=frontend-builder /app/frontend/dist /app/static

# Ensure non-root ownership of application directory
RUN chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)" || exit 1

CMD ["uvicorn", "metis.main:app", "--host", "0.0.0.0", "--port", "8000"]
