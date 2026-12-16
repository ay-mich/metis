# Stage 1: Build React/Vite frontend
FROM node:22-alpine@sha256:1314fb30ec37592d5845e5a160d522c0e680972aa534549940b8d73bde88481a AS frontend-builder
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
ARG METIS_SOURCE_URL
RUN VITE_METIS_SOURCE_URL="$METIS_SOURCE_URL" npm run build

# Install frozen Python dependencies in a build stage so uv stays out of the runtime.
FROM ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0fa28872489c48436636abdb8b81f1a7cb4ad2052e73cb28b834f0027 AS uv
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS python-base
FROM python-base AS python-builder
WORKDIR /app
COPY --from=uv /uv /usr/local/bin/uv
COPY backend/pyproject.toml backend/uv.lock backend/LICENSE ./
COPY backend/metis ./metis
RUN uv sync --frozen --no-dev --no-editable --compile-bytecode --link-mode copy

FROM python-base AS runtime
WORKDIR /app
LABEL org.opencontainers.image.licenses="AGPL-3.0-only"
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    STATIC_DIR=/app/static
# Apply Debian security updates for zstd and OpenSSL while using the pinned base.
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get -o APT::Update::Error-Mode=any update \
    && apt-get install -y --no-install-recommends --only-upgrade libzstd1 openssl libssl3t64 openssl-provider-legacy \
    && rm -rf /var/lib/apt/lists/*
RUN groupadd --gid 10001 appuser \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin appuser \
    && chown 10001:10001 /tmp && chmod 0700 /tmp
COPY --from=python-builder /app/.venv /app/.venv
COPY LICENSE ./
COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
COPY --from=frontend-builder /app/frontend/dist /app/static

# CA bundle for RDS DSNs that use sslmode=verify-full.
ADD --chmod=0444 --checksum=sha256:90a6f1a7978a1b1b096dca6c57511ca48d3b8cf052f8e704baf358f34ea2f21b https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem /app/certs/rds-global-bundle.pem

USER appuser

VOLUME ["/tmp"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"]

# Keep pooled OTLP connections open across five-second export intervals.
CMD ["uvicorn", "metis.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers", "--no-access-log", "--timeout-keep-alive", "61"]
