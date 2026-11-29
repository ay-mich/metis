from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

import asyncpg
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from metis import __version__
from metis.analytics.repository import AnalyticsRepository
from metis.analytics.router import router as analytics_router
from metis.auth import IngestKeyCache, extract_bearer_token
from metis.config import settings
from metis.db import (
    PartitionManager,
    bootstrap_default_org,
    bootstrap_demo_org,
    run_alembic_migrations,
)
from metis.ingest.installer import router as installer_router
from metis.ingest.router import SlidingWindowRateLimiter
from metis.ingest.router import router as otlp_router
from metis.ingest.worker import IngestWorker
from metis.platform_telemetry import PlatformTelemetryCollector, classify_route_group
from metis.sim import seed_demo_data

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("metis.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 1. Run Alembic migrations
    run_alembic_migrations()

    # 2. Create asyncpg pool
    pool = await asyncpg.create_pool(
        dsn=settings.database_url,
        min_size=2,
        max_size=15,
        server_settings={"timezone": "UTC"},
    )
    app.state.pool = pool

    # 3. Ensure monthly partitions (+N months ahead), enforce retention, and start daily maintenance task
    partition_mgr = PartitionManager(pool)
    await partition_mgr.ensure_partitions()
    await partition_mgr.drop_expired_partitions()
    partition_mgr.start_daily_loop()
    app.state.partition_manager = partition_mgr

    # 4. Seed default (Live) org + initial ingest key, and isolated Demo org
    org_id = await bootstrap_default_org(pool)
    demo_org_id = await bootstrap_demo_org(pool)
    app.state.default_org_id = org_id
    app.state.demo_org_id = demo_org_id

    # 5. Initialize caches, rate limiter, analytics repository, and async batch ingest worker
    app.state.key_cache = IngestKeyCache(pool)
    app.state.ingest_rate_limiter = SlidingWindowRateLimiter(
        max_requests=settings.ingest_rate_limit_per_min,
        window_seconds=60.0,
    )
    app.state.analytics_repo = AnalyticsRepository(pool)
    platform_telemetry = PlatformTelemetryCollector(pool, org_id)
    worker = IngestWorker(pool, telemetry=platform_telemetry)
    platform_telemetry.worker = worker
    await worker.start()
    await platform_telemetry.start()
    app.state.ingest_worker = worker
    app.state.platform_telemetry = platform_telemetry

    # 6. Optional Demo Mode auto-seeding into the isolated Demo Workspace
    if settings.metis_demo_mode:
        await seed_demo_data(pool, worker, app.state.analytics_repo, demo_org_id)

    try:
        yield
    finally:
        await platform_telemetry.stop()
        await worker.stop()
        await partition_mgr.stop()
        await pool.close()


app = FastAPI(
    title="Metis",
    description="Open-source, privacy-first analytics dashboard for AI coding agents",
    version=__version__,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def record_platform_http_metrics(request: Request, call_next):
    """Capture low-cardinality HTTP traffic, latency, and bandwidth (bytes in/out) for Metis."""
    t0 = time.perf_counter()
    bytes_in = 0
    raw_cl = request.headers.get("content-length")
    if raw_cl:
        try:
            bytes_in = max(0, int(raw_cl))
        except ValueError:
            bytes_in = 0

    status_code = 500
    bytes_out = 0
    try:
        response = await call_next(request)
        status_code = response.status_code
        resp_cl = response.headers.get("content-length")
        if resp_cl:
            try:
                bytes_out = max(0, int(resp_cl))
            except ValueError:
                bytes_out = 0
        elif hasattr(response, "body") and isinstance(response.body, (bytes, bytearray)):
            bytes_out = len(response.body)
        return response
    finally:
        collector = getattr(request.app.state, "platform_telemetry", None)
        if collector is not None:
            # Attribute to Live org (demo workspace browsing is not live instance load)
            ws = (
                request.headers.get("x-metis-workspace")
                or request.query_params.get("workspace")
                or "live"
            ).strip().lower()
            if ws != "demo":
                duration_ms = max(0, int((time.perf_counter() - t0) * 1000))
                collector.record_http(
                    route_group=classify_route_group(request.url.path),
                    status_code=status_code,
                    bytes_in=bytes_in,
                    bytes_out=bytes_out,
                    duration_ms=duration_ms,
                )


@app.middleware("http")
async def enforce_write_only_ingest_keys(request: Request, call_next):
    """Explicitly reject ingest tokens (Bearer / X-Metis-Key) on all /api/* routes.

    Ingest keys (`mt_live_...`) are strictly write-only and valid ONLY on OTLP
    ingestion routes (`/v1/logs`, `/v1/metrics`, `/v1/traces`).
    """
    if request.url.path.startswith("/api/"):
        token = extract_bearer_token(request)
        if token is not None:
            return JSONResponse(
                status_code=403,
                content={
                    "detail": "Ingest keys are write-only and cannot access dashboard or admin APIs."
                },
            )
    return await call_next(request)


async def _check_dashboard_ready(request: Request) -> tuple[bool, str | None]:
    pool = getattr(request.app.state, "pool", None)
    if pool is None:
        return False, "DB pool unavailable"
    try:
        async with pool.acquire(timeout=2.0) as conn:
            await asyncio.wait_for(conn.fetchval("SELECT 1"), timeout=2.0)
        return True, None
    except (asyncpg.PostgresError, OSError, TimeoutError):
        return False, "PostgreSQL unreachable"


async def _check_ingest_ready(request: Request) -> tuple[bool, str | None]:
    worker = getattr(request.app.state, "ingest_worker", None)
    if worker is None:
        return True, None
    if getattr(worker, "uses_stream", False):
        producer = getattr(worker, "_producer", None)
        if producer is None:
            return False, "Redpanda producer unavailable"
        if hasattr(producer, "check_ready"):
            ready = await producer.check_ready(timeout_sec=1.5)
        else:
            ready = bool(getattr(producer, "connected", False))
        if not ready:
            return False, "Redpanda broker unreachable"
        return True, None
    queue = getattr(worker, "queue", None)
    if queue is not None and queue.full():
        return False, "In-memory ingest queue full"
    return True, None


@app.get("/livez", tags=["health"])
async def livez() -> JSONResponse:
    """Process liveness probe — succeeds whenever the FastAPI event loop is responsive."""
    return JSONResponse(status_code=200, content={"status": "ok", "version": __version__})


@app.get("/readyz/ingest", tags=["health"])
async def readyz_ingest(request: Request) -> JSONResponse:
    """Ingest readiness probe — actively checks Redpanda readiness independent of PostgreSQL."""
    ready, detail = await _check_ingest_ready(request)
    if not ready:
        return JSONResponse(
            status_code=503,
            content={"status": "unhealthy", "ingest_ready": False, "detail": detail},
        )
    return JSONResponse(status_code=200, content={"status": "ok", "ingest_ready": True})


@app.get("/readyz/dashboard", tags=["health"])
async def readyz_dashboard(request: Request) -> JSONResponse:
    """Dashboard readiness probe — reflects PostgreSQL connectivity."""
    ready, detail = await _check_dashboard_ready(request)
    if not ready:
        return JSONResponse(
            status_code=503,
            content={"status": "unhealthy", "dashboard_ready": False, "detail": detail},
        )
    return JSONResponse(status_code=200, content={"status": "ok", "dashboard_ready": True})


@app.get("/healthz", tags=["health"])
async def healthz(request: Request) -> JSONResponse:
    """Combined edge health check for ALB/Docker.

    In streaming mode (`INGEST_BACKEND=redpanda`), stays 200 (degraded) during a
    PostgreSQL-only outage so warm-key OTLP ingestion is not pulled from rotation,
    and returns 503 if ingest is down or both ingest and dashboard are down.
    """
    dashboard_ready, dashboard_detail = await _check_dashboard_ready(request)
    ingest_ready, ingest_detail = await _check_ingest_ready(request)
    worker = getattr(request.app.state, "ingest_worker", None)
    uses_stream = bool(getattr(worker, "uses_stream", False))

    if uses_stream:
        healthy = ingest_ready or dashboard_ready
    else:
        healthy = dashboard_ready and ingest_ready

    if not healthy:
        logger.warning(
            "Health check failed (ingest_ready=%s, dashboard_ready=%s)",
            ingest_ready,
            dashboard_ready,
        )
        return JSONResponse(
            status_code=503,
            content={
                "status": "unhealthy",
                "ingest_ready": ingest_ready,
                "dashboard_ready": dashboard_ready,
                "detail": ingest_detail or dashboard_detail,
            },
        )

    status_label = "ok" if (ingest_ready and dashboard_ready) else "degraded"
    return JSONResponse(
        status_code=200,
        content={
            "status": status_label,
            "ingest_ready": ingest_ready,
            "dashboard_ready": dashboard_ready,
        },
    )


# Mount OTLP/HTTP receiver, 1-line installer script, and Dashboard API
app.include_router(otlp_router)
app.include_router(installer_router)
app.include_router(analytics_router)

def _resolve_spa_file(static_dir: Path, full_path: str) -> Path:
    """Resolve a requested SPA path safely within static_dir, preventing path traversal."""
    static_root = static_dir.resolve()
    if full_path:
        try:
            candidate = (static_root / full_path).resolve()
        except (OSError, ValueError):
            candidate = None
        if (
            candidate is not None
            and candidate.is_relative_to(static_root)
            and candidate.is_file()
        ):
            return candidate
    return static_root / "index.html"


# Serve built React SPA when STATIC_DIR is present (Docker / production)
_static_dir = Path(settings.static_dir) if settings.static_dir else None
if _static_dir and _static_dir.is_dir():
    assets_dir = _static_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        return FileResponse(str(_resolve_spa_file(_static_dir, full_path)))
