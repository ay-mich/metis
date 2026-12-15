from __future__ import annotations

import asyncio
import ipaddress
import logging
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path

import asyncpg
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from metis import __version__
from metis.analytics.repository import AnalyticsRepository
from metis.analytics.router import router as analytics_router
from metis.auth import IngestKeyCache, IngestKeyLookupBusy, resolve_dashboard_principal
from metis.cloud.billing import SeatLimitExceededError
from metis.cloud.billing import router as billing_router
from metis.cloud.billing import webhook_router as billing_webhook_router
from metis.config import settings
from metis.dashboard_security import (
    DashboardSecurityMiddleware,
    dashboard_local_origins,
)
from metis.db import (
    PartitionManager,
    bootstrap_default_org,
    create_runtime_pool,
    manage_schema_on_startup,
    run_alembic_migrations,
)
from metis.ingest.installer import router as installer_router
from metis.ingest.router import SlidingWindowRateLimiter, _client_ip
from metis.ingest.router import router as otlp_router
from metis.ingest.worker import IngestWorker
from metis.logging_config import configure_logging
from metis.oidc import router as oidc_router
from metis.pipeline_monitor import emit_cloudwatch_metrics, monitor_pipeline
from metis.platform_telemetry import (
    PlatformTelemetryCollector,
    classify_route_group,
    collect_live_runtime,
    render_prometheus_metrics,
)
from metis.usage_telemetry import UsageTelemetryClient
from metis.workspaces import router as workspaces_router

configure_logging(settings.log_format)
logger = logging.getLogger("metis.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.metis_run_mode == "worker":
        raise RuntimeError("Start standalone workers with python -m metis.worker_main")
    manage_schema = manage_schema_on_startup()
    if manage_schema:
        await asyncio.to_thread(run_alembic_migrations)
    pool = await create_runtime_pool("edge")
    app.state.pool = pool

    partition_mgr = PartitionManager(pool) if manage_schema else None
    if partition_mgr is not None:
        await partition_mgr.ensure_partitions()
        await partition_mgr.drop_expired_partitions()
        partition_mgr.start_daily_loop()

    # 4. Seed the default workspace and its initial ingest key.
    org_id = await bootstrap_default_org(pool)
    app.state.default_org_id = org_id
    app.state.demo_org_id = None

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
    usage_telemetry = UsageTelemetryClient(pool)
    app.state.usage_telemetry = usage_telemetry

    monitor_task = None
    if settings.cloudwatch_pipeline_scope:
        probe_key = secrets.token_urlsafe(24)
        monitor_task = asyncio.create_task(monitor_pipeline(
            lambda: _sample_edge_pipeline(pool, worker, app.state.key_cache, probe_key)
        ), name="metis-edge-pipeline-monitor")
    try:
        if settings.metis_demo_mode:
            from metis.demo import provision_demo_workspace

            app.state.demo_org_id = await provision_demo_workspace(pool, worker, app.state.analytics_repo)
            usage_telemetry.set_demo_org_id(app.state.demo_org_id)
        await usage_telemetry.start()
        yield
    finally:
        await usage_telemetry.stop()
        if monitor_task is not None:
            monitor_task.cancel()
            await asyncio.gather(monitor_task, return_exceptions=True)
        await platform_telemetry.stop()
        await worker.stop()
        if partition_mgr is not None:
            await partition_mgr.stop()
        await pool.close()


app = FastAPI(
    title="Metis",
    description="Open-source, self-hostable analytics for AI coding agents",
    version=__version__,
    lifespan=lifespan,
    docs_url="/docs" if settings.deployment_mode == "local" else None,
    redoc_url="/redoc" if settings.deployment_mode == "local" else None,
    openapi_url="/openapi.json" if settings.deployment_mode == "local" else None,
)

if settings.deployment_mode == "local":
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(dashboard_local_origins()),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-Metis-CSRF", "X-Metis-Workspace"],
    )

app.add_middleware(DashboardSecurityMiddleware)


@app.exception_handler(RequestValidationError)
async def invalid_request(_request: Request, _exc: RequestValidationError) -> JSONResponse:
    return JSONResponse({"detail": "Request validation failed"}, status_code=422)


@app.exception_handler(SeatLimitExceededError)
async def seat_limit_exceeded(_request: Request, exc: SeatLimitExceededError) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=402)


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
        if collector is not None and getattr(request.state, "resolved_workspace", None) != "demo":
            duration_ms = max(0, int((time.perf_counter() - t0) * 1000))
            org_id = getattr(request.state, "resolved_org_id", None)
            if org_id is None and (ingest_key := getattr(request.state, "resolved_ingest_key", None)):
                org_id = ingest_key.org_id
            collector.record_http(
                route_group=classify_route_group(request.url.path),
                status_code=status_code,
                bytes_in=bytes_in,
                bytes_out=bytes_out,
                duration_ms=duration_ms,
                org_id=org_id,
            )


async def _check_dashboard_ready(request: Request) -> tuple[bool, str | None]:
    return await _check_db_ready(getattr(request.app.state, "pool", None))


async def _check_db_ready(pool: asyncpg.Pool | None) -> tuple[bool, str | None]:
    if pool is None:
        return False, "DB pool unavailable"
    try:
        async with pool.acquire(timeout=2.0) as conn:
            await asyncio.wait_for(conn.fetchval("SELECT 1"), timeout=2.0)
        return True, None
    except (asyncpg.PostgresError, OSError, TimeoutError):
        return False, "PostgreSQL unreachable"


async def _check_ingest_ready(request: Request) -> tuple[bool, str | None]:
    return await _check_transport_ready(getattr(request.app.state, "ingest_worker", None))


async def _check_transport_ready(worker: IngestWorker | None) -> tuple[bool, str | None]:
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


async def _sample_edge_pipeline(
    pool: asyncpg.Pool, worker: IngestWorker, key_cache: IngestKeyCache, probe_key: str,
) -> None:
    dashboard, transport = await asyncio.gather(_check_db_ready(pool), _check_transport_ready(worker))
    authenticated_ingest = False
    if transport[0]:
        try:
            # A synthetic key exercises the normal database lookup without using a customer key
            # or publishing an event. A negative-cache entry expires before the next sample.
            await key_cache.resolve(probe_key)
            authenticated_ingest = True
        except (IngestKeyLookupBusy, asyncpg.PostgresError, OSError, TimeoutError):
            pass
    emit_cloudwatch_metrics({
        "DashboardReady": int(dashboard[0]),
        "AuthenticatedIngestReady": int(authenticated_ingest),
    })


def _check_authenticated_ingest_ready(
    ingest_ready: bool,
    ingest_detail: str | None,
    dashboard_ready: bool,
) -> tuple[bool, str | None]:
    """Return whether authenticated OTLP ingest can accept requests right now."""
    if not ingest_ready:
        return False, ingest_detail
    if not dashboard_ready:
        return False, "PostgreSQL unreachable for ingest key lookups"
    return True, None


@app.get("/livez", tags=["health"])
async def livez() -> JSONResponse:
    """Process liveness probe — succeeds whenever the FastAPI event loop is responsive."""
    return JSONResponse(status_code=200, content={"status": "ok"})


@app.get("/readyz/ingest", tags=["health"])
async def readyz_ingest(request: Request) -> JSONResponse:
    """Ingest readiness probe for the broker/queue and database-backed key lookups."""
    broker_ready, detail = await _check_ingest_ready(request)
    if broker_ready:
        dashboard_ready, _ = await _check_dashboard_ready(request)
    else:
        dashboard_ready = True
    auth_ingest_ready, detail = _check_authenticated_ingest_ready(
        broker_ready, detail, dashboard_ready
    )
    if settings.deployment_mode == "shared":
        return _minimal_readiness(auth_ingest_ready)
    if not auth_ingest_ready:
        return JSONResponse(
            status_code=503,
            content={
                "status": "unhealthy",
                "ingest_ready": False,
                "broker_ready": broker_ready,
                "authenticated_ingest_ready": False,
                "detail": detail,
            },
        )
    return JSONResponse(
        status_code=200,
        content={
            "status": "ok",
            "ingest_ready": True,
            "broker_ready": broker_ready,
            "authenticated_ingest_ready": True,
        },
    )


@app.get("/readyz/dashboard", tags=["health"])
async def readyz_dashboard(request: Request) -> JSONResponse:
    """Dashboard readiness probe — reflects PostgreSQL connectivity."""
    ready, detail = await _check_dashboard_ready(request)
    if settings.deployment_mode == "shared":
        return _minimal_readiness(ready)
    if not ready:
        return JSONResponse(
            status_code=503,
            content={"status": "unhealthy", "dashboard_ready": False, "detail": detail},
        )
    return JSONResponse(status_code=200, content={"status": "ok", "dashboard_ready": True})


@app.get("/healthz", tags=["health"])
async def healthz(request: Request) -> JSONResponse:
    """Combined edge dependency health check for local Docker deployments.

    In streaming mode (`INGEST_BACKEND=redpanda`), stays 200 (degraded) during a
    PostgreSQL-only outage so warm-key OTLP ingestion / container stability is not
    disrupted, and returns 503 if the ingest broker is unavailable.
    """
    dashboard_ready, dashboard_detail = await _check_dashboard_ready(request)
    ingest_ready, ingest_detail = await _check_ingest_ready(request)
    auth_ingest_ready, auth_detail = _check_authenticated_ingest_ready(
        ingest_ready, ingest_detail, dashboard_ready
    )
    worker = getattr(request.app.state, "ingest_worker", None)
    uses_stream = bool(getattr(worker, "uses_stream", False))

    if uses_stream:
        healthy = ingest_ready
    else:
        healthy = dashboard_ready and ingest_ready

    if settings.deployment_mode == "shared":
        return _minimal_readiness(healthy)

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
                "authenticated_ingest_ready": auth_ingest_ready,
                "dashboard_ready": dashboard_ready,
                "detail": ingest_detail or dashboard_detail,
            },
        )

    status_label = (
        "ok" if (ingest_ready and auth_ingest_ready and dashboard_ready) else "degraded"
    )
    payload: dict[str, object] = {
        "status": status_label,
        "ingest_ready": ingest_ready,
        "authenticated_ingest_ready": auth_ingest_ready,
        "dashboard_ready": dashboard_ready,
    }
    if status_label == "degraded" and (detail := auth_detail or dashboard_detail):
        payload["detail"] = detail
    if not uses_stream and worker is not None:
        flush_failures = int(getattr(worker, "memory_flush_failures", 0) or 0)
        if flush_failures > 0:
            payload["memory_flush_failures"] = flush_failures
            payload["memory_dropped_items"] = int(
                getattr(worker, "memory_dropped_items", 0) or 0
            )
    return JSONResponse(status_code=200, content=payload)


def _minimal_readiness(ready: bool) -> JSONResponse:
    return JSONResponse(
        status_code=200 if ready else 503,
        content={"status": "ok" if ready else "unavailable"},
    )


def _is_loopback_ip(raw_ip: str) -> bool:
    try:
        return ipaddress.ip_address(raw_ip).is_loopback
    except ValueError:
        return False


async def _is_metrics_authorized(request: Request) -> bool:
    if _is_loopback_ip(_client_ip(request)):
        return True
    if getattr(request.app.state, "pool", None) is None:
        return False
    try:
        principal = await resolve_dashboard_principal(request)
    except (asyncpg.PostgresError, OSError, TimeoutError):
        return False
    if principal is None or principal.role != "admin" or principal.auth_method == "none":
        return False
    if principal.auth_method == "password":
        return True
    operator_emails = {
        email.strip().lower()
        for email in settings.operator_emails.split(",")
        if email.strip()
    }
    return (principal.email or "").lower() in operator_emails


@app.get("/metrics", include_in_schema=False)
async def prometheus_metrics(request: Request) -> PlainTextResponse:
    if not settings.metrics_enabled or not await _is_metrics_authorized(request):
        raise HTTPException(status_code=404, detail="Not found")
    pool = getattr(request.app.state, "pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Metrics unavailable")
    worker = getattr(request.app.state, "ingest_worker", None)
    runtime = await collect_live_runtime(pool, worker)
    return PlainTextResponse(
        render_prometheus_metrics(runtime),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


# Mount OTLP/HTTP receiver, 1-line installer script, Dashboard API, OIDC, Workspaces & optional Billing
app.include_router(otlp_router)
app.include_router(installer_router)
app.include_router(analytics_router)
app.include_router(oidc_router)
app.include_router(workspaces_router)
app.include_router(billing_router)
app.include_router(billing_webhook_router)

def _resolve_spa_file(static_dir: Path, full_path: str) -> Path:
    """Resolve a requested SPA path safely within static_dir, preventing path traversal."""
    static_root = static_dir.resolve()
    fallback = static_root / "index.html"
    if (
        not full_path
        or full_path.startswith("/")
        or full_path.endswith("/")
        or "\\" in full_path
        or "\x00" in full_path
    ):
        return fallback

    parts = full_path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return fallback

    current = static_root
    for part in parts:
        if not current.is_dir():
            return fallback
        try:
            match = next((entry for entry in current.iterdir() if entry.name == part), None)
        except OSError:
            return fallback
        if match is None:
            return fallback
        try:
            resolved = match.resolve()
        except (OSError, ValueError):
            return fallback
        if not resolved.is_relative_to(static_root):
            return fallback
        current = resolved

    return current if current.is_file() else fallback


# Serve built React SPA when STATIC_DIR is present (Docker / production)
_static_dir = Path(settings.static_dir) if settings.static_dir else None
if _static_dir and _static_dir.is_dir():
    assets_dir = _static_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        if full_path.split("/", 1)[0] in {"api", "v1"}:
            raise HTTPException(status_code=404, detail="Not found")
        path = _resolve_spa_file(_static_dir, full_path)
        headers = {"Cache-Control": "no-cache"} if path.name == "index.html" else None
        return FileResponse(path, headers=headers)
