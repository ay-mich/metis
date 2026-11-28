from __future__ import annotations

import asyncio
import logging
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
    worker = IngestWorker(pool)
    await worker.start()
    app.state.ingest_worker = worker

    # 6. Optional Demo Mode auto-seeding into the isolated Demo Workspace
    if settings.metis_demo_mode:
        await seed_demo_data(pool, worker, app.state.analytics_repo, demo_org_id)

    try:
        yield
    finally:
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


@app.get("/healthz", tags=["health"])
async def healthz(request: Request) -> JSONResponse:
    """Lightweight ALB/Kubernetes health check verifying PostgreSQL connectivity."""
    pool = getattr(request.app.state, "pool", None)
    if pool is None:
        return JSONResponse(
            status_code=503, content={"status": "unhealthy", "detail": "DB pool unavailable"}
        )
    try:
        async with pool.acquire(timeout=2.0) as conn:
            await asyncio.wait_for(conn.fetchval("SELECT 1"), timeout=2.0)
    except (asyncpg.PostgresError, OSError, TimeoutError):
        logger.warning("Health check failed: PostgreSQL unreachable")
        return JSONResponse(
            status_code=503, content={"status": "unhealthy", "detail": "PostgreSQL unreachable"}
        )
    return JSONResponse(status_code=200, content={"status": "ok"})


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
