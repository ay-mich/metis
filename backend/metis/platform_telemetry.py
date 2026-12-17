"""Self-observability telemetry collector for Metis instance health.

Buffers HTTP traffic/bandwidth rollups, message pipeline metrics, privacy-safe
DLQ metadata, admin auth events, and periodic instance resource snapshots so
admins can monitor the Metis instance itself without adding hot-path latency.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import platform
import resource
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import asyncpg

from metis import __version__
from metis.config import settings
from metis.tenant import control_connection

logger = logging.getLogger("metis.platform_telemetry")

_PROCESS_START_MONOTONIC = time.monotonic()
_PROCESS_START_UTC = datetime.now(UTC)
_AUTH_EVENT_TIMEOUT_SECONDS = 1.0


def classify_route_group(path: str) -> str:
    """Map an HTTP request path to a low-cardinality route group."""
    if path == "/v1/logs":
        return "otlp_logs"
    if path == "/v1/metrics":
        return "otlp_metrics"
    if path == "/v1/traces":
        return "otlp_traces"
    if path == "/v1/collectors/heartbeat":
        return "collector_heartbeat"
    if path in ("/healthz", "/livez", "/api/v1/health") or path.startswith("/readyz"):
        return "health"
    if path.startswith("/api/v1/auth/"):
        return "auth_api"
    if path.startswith("/api/v1/system/"):
        return "system_api"
    if path.startswith("/api/v1/"):
        return "analytics_api"
    if path in ("/setup/install.sh", "/setup/install-collector.ps1") or path.startswith("/install"):
        return "installer"
    if path == "/" or path.startswith("/assets/") or path.endswith((".js", ".css", ".svg", ".ico", ".png")):
        return "static_ui"
    return "other"


def _truncate_hour(ts: datetime) -> datetime:
    utc = ts.astimezone(UTC)
    return utc.replace(minute=0, second=0, microsecond=0)


async def _live_workspace_records(
    conn: asyncpg.Connection, records: list[tuple],
) -> list[tuple]:
    if not records:
        return records
    # Hold key-share locks through the write so a concurrent delete cannot
    # invalidate another workspace's buffered telemetry through the foreign key.
    parents = await conn.fetch(
        "SELECT id FROM lock_platform_telemetry_orgs($1::uuid[]) AS orgs(id)",
        sorted({record[0] for record in records}),
    )
    live_orgs = {row["id"] for row in parents}
    return [record for record in records if record[0] in live_orgs]


def get_process_resource_usage() -> dict[str, float]:
    """Return current process uptime, RSS memory (MB), and CPU times using stdlib only."""
    usage = resource.getrusage(resource.RUSAGE_SELF)
    # macOS reports ru_maxrss in bytes; Linux reports kilobytes.
    if sys.platform == "darwin":
        rss_mb = usage.ru_maxrss / (1024.0 * 1024.0)
    else:
        rss_mb = usage.ru_maxrss / 1024.0
    uptime_sec = max(0.0, time.monotonic() - _PROCESS_START_MONOTONIC)
    return {
        "process_uptime_sec": round(uptime_sec, 1),
        "memory_rss_mb": round(rss_mb, 2),
        "cpu_user_sec": round(float(usage.ru_utime), 2),
        "cpu_sys_sec": round(float(usage.ru_stime), 2),
    }


def sanitize_user_agent(raw: str | None) -> str | None:
    if not raw or not raw.strip():
        return None
    if raw in ("Edge", "Firefox", "Chrome", "Safari", "curl", "Other"):
        return raw
    value = raw[:1024].lower()
    for marker, family in (
        ("edg/", "Edge"),
        ("edga/", "Edge"),
        ("edgios/", "Edge"),
        ("firefox/", "Firefox"),
        ("fxios/", "Firefox"),
        ("chrome/", "Chrome"),
        ("crios/", "Chrome"),
        ("safari/", "Safari"),
        ("curl/", "curl"),
    ):
        if marker in value:
            return family
    return "Other"


def sanitize_client_network(raw: str) -> str:
    try:
        client = ipaddress.ip_interface(raw)
    except ValueError:
        return "unknown"
    address = client.ip
    prefix = client.network.prefixlen
    if address.version == 6 and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
        prefix = max(0, prefix - 96)
    prefix = min(prefix, 24 if address.version == 4 else 56)
    return str(ipaddress.ip_network(f"{address}/{prefix}", strict=False))


@dataclass(slots=True)
class HttpMetricSample:
    org_id: UUID | None
    occurred_at: datetime
    route_group: str
    status_code: int
    bytes_in: int
    bytes_out: int
    duration_ms: int


@dataclass(slots=True)
class PipelineMetricSample:
    org_id: UUID
    occurred_at: datetime
    ingest_backend: str
    messages_received: int = 0
    messages_published: int = 0
    messages_consumed: int = 0
    messages_deduplicated: int = 0
    captures_policy_discarded: int = 0
    dlq_count: int = 0
    publish_timeouts: int = 0
    offset_commit_failures: int = 0
    flush_batches: int = 0
    flush_errors: int = 0
    flush_duration_ms: int = 0
    queue_depth: int = 0
    lag_sec: float = 0.0


@dataclass(slots=True)
class DlqEventSample:
    org_id: UUID
    occurred_at: datetime
    source_topic: str
    source_partition: int
    source_offset: int
    error_type: str
    signal: str
    payload_bytes: int
    payload_omitted: bool = True


class PlatformTelemetryCollector:
    """Async background collector for Metis self-observability."""

    def __init__(
        self,
        pool: asyncpg.Pool,
        default_org_id: UUID,
        *,
        worker: Any | None = None,
        flush_interval_sec: float = 10.0,
        snapshot_interval_sec: float = 300.0,
    ) -> None:
        self.pool = pool
        self.default_org_id = default_org_id
        self.worker = worker
        self.flush_interval_sec = flush_interval_sec
        self.snapshot_interval_sec = snapshot_interval_sec

        self._http_buffer: list[HttpMetricSample] = []
        self._pipeline_buffer: list[PipelineMetricSample] = []
        self._dlq_buffer: list[DlqEventSample] = []

        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._last_snapshot_monotonic: float = 0.0

    def record_http(
        self,
        *,
        route_group: str,
        status_code: int,
        bytes_in: int,
        bytes_out: int,
        duration_ms: int,
        org_id: UUID | None = None,
        occurred_at: datetime | None = None,
    ) -> None:
        if len(self._http_buffer) >= 50_000:
            return
        self._http_buffer.append(
            HttpMetricSample(
                org_id=org_id,
                occurred_at=occurred_at or datetime.now(UTC),
                route_group=route_group,
                status_code=status_code,
                bytes_in=max(0, int(bytes_in)),
                bytes_out=max(0, int(bytes_out)),
                duration_ms=max(0, int(duration_ms)),
            )
        )

    def record_pipeline(
        self,
        *,
        org_id: UUID | None = None,
        ingest_backend: str | None = None,
        messages_received: int = 0,
        messages_published: int = 0,
        messages_consumed: int = 0,
        messages_deduplicated: int = 0,
        captures_policy_discarded: int = 0,
        dlq_count: int = 0,
        publish_timeouts: int = 0,
        offset_commit_failures: int = 0,
        flush_batches: int = 0,
        flush_errors: int = 0,
        flush_duration_ms: int = 0,
        queue_depth: int = 0,
        lag_sec: float = 0.0,
        occurred_at: datetime | None = None,
    ) -> None:
        if len(self._pipeline_buffer) >= 20_000:
            return
        backend = ingest_backend or (settings.ingest_backend or "memory").strip().lower()
        self._pipeline_buffer.append(
            PipelineMetricSample(
                org_id=org_id or self.default_org_id,
                occurred_at=occurred_at or datetime.now(UTC),
                ingest_backend=backend,
                messages_received=max(0, int(messages_received)),
                messages_published=max(0, int(messages_published)),
                messages_consumed=max(0, int(messages_consumed)),
                messages_deduplicated=max(0, int(messages_deduplicated)),
                captures_policy_discarded=max(0, int(captures_policy_discarded)),
                dlq_count=max(0, int(dlq_count)),
                publish_timeouts=max(0, int(publish_timeouts)),
                offset_commit_failures=max(0, int(offset_commit_failures)),
                flush_batches=max(0, int(flush_batches)),
                flush_errors=max(0, int(flush_errors)),
                flush_duration_ms=max(0, int(flush_duration_ms)),
                queue_depth=max(0, int(queue_depth)),
                lag_sec=max(0.0, float(lag_sec)),
            )
        )

    def record_dlq_event(
        self,
        *,
        error_type: str,
        signal: str = "stream",
        source_topic: str = "otlp",
        source_partition: int = 0,
        source_offset: int = 0,
        payload_bytes: int = 0,
        payload_omitted: bool = True,
        org_id: UUID | None = None,
        occurred_at: datetime | None = None,
    ) -> None:
        if len(self._dlq_buffer) >= 5_000:
            return
        self._dlq_buffer.append(
            DlqEventSample(
                org_id=org_id or self.default_org_id,
                occurred_at=occurred_at or datetime.now(UTC),
                source_topic=source_topic[:120],
                source_partition=max(0, int(source_partition)),
                source_offset=max(0, int(source_offset)),
                error_type=error_type[:120],
                signal=signal[:32],
                payload_bytes=max(0, int(payload_bytes)),
                payload_omitted=bool(payload_omitted),
            )
        )

    async def record_auth_event(
        self,
        *,
        event_type: str,
        actor: str = "admin",
        client_ip: str = "unknown",
        user_agent: str | None = None,
        auth_mode: str | None = None,
        failure_reason: str | None = None,
        org_id: UUID | None = None,
    ) -> None:
        """Persist an authentication event within the request's telemetry budget."""
        try:
            async with (
                asyncio.timeout(_AUTH_EVENT_TIMEOUT_SECONDS),
                control_connection(self.pool, transaction=True) as conn,
            ):
                await conn.execute(
                    """
                    INSERT INTO platform_auth_events (
                        org_id, occurred_at, event_type, actor, client_ip,
                        user_agent, auth_mode, failure_reason
                    )
                    VALUES ($1, NOW(), $2, $3, $4, $5, $6, $7)
                    """,
                    org_id or self.default_org_id,
                    event_type[:64],
                    (actor or "admin")[:120],
                    sanitize_client_network(client_ip),
                    sanitize_user_agent(user_agent),
                    (auth_mode or settings.auth_mode or "none").lower()[:32],
                    failure_reason[:120] if failure_reason else None,
                )
        except Exception as exc:  # noqa: BLE001
            logger.debug("Failed to record platform auth event (%s)", type(exc).__name__)

    async def start(self) -> None:
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run(), name="metis-platform-telemetry")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=5.0)
            except TimeoutError:
                self._task.cancel()
            self._task = None
        await self.flush_all()

    async def _run(self) -> None:
        # Capture an initial snapshot shortly after startup so charts aren't empty on fresh boot
        try:
            await self.capture_snapshot()
            self._last_snapshot_monotonic = time.monotonic()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Initial platform snapshot skipped (%s)", type(exc).__name__)

        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.flush_interval_sec)
            except TimeoutError:
                pass

            await self.flush_all()

            now_mono = time.monotonic()
            if (
                not self._stop_event.is_set()
                and (now_mono - self._last_snapshot_monotonic) >= self.snapshot_interval_sec
            ):
                try:
                    await self.capture_snapshot()
                    self._last_snapshot_monotonic = now_mono
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Periodic platform snapshot failed (%s)", type(exc).__name__)

    async def flush_all(self) -> None:
        http_items = self._http_buffer
        self._http_buffer = []
        pipeline_items = self._pipeline_buffer
        self._pipeline_buffer = []
        dlq_items = self._dlq_buffer
        self._dlq_buffer = []

        if http_items:
            try:
                await self._flush_http(http_items)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Failed to flush %d HTTP telemetry samples (%s)", len(http_items), type(exc).__name__)

        if pipeline_items:
            try:
                await self._flush_pipeline(pipeline_items)
            except Exception as exc:  # noqa: BLE001
                logger.debug(
                    "Failed to flush %d pipeline telemetry samples (%s)",
                    len(pipeline_items),
                    type(exc).__name__,
                )

        if dlq_items:
            try:
                await self._flush_dlq(dlq_items)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Failed to flush %d DLQ metadata events (%s)", len(dlq_items), type(exc).__name__)

    async def _flush_http(self, samples: list[HttpMetricSample]) -> None:
        # Aggregate by (owner, bucket_hour, route_group). A None owner is the instance.
        # value: [req, s2xx, s4xx, s5xx, bytes_in, bytes_out, dur_ms, max_dur, rl_cnt]
        buckets: dict[tuple[UUID | None, datetime, str], list[int]] = {}
        for s in samples:
            hour = _truncate_hour(s.occurred_at)
            s2 = 1 if 200 <= s.status_code < 300 else 0
            s4 = 1 if 400 <= s.status_code < 499 else 0
            s5 = 1 if s.status_code >= 500 else 0
            rl = 1 if s.status_code == 429 else 0
            owners = (None, s.org_id) if s.org_id is not None else (None,)
            for owner in owners:
                cur = buckets.setdefault((owner, hour, s.route_group), [0] * 9)
                cur[0] += 1
                cur[1] += s2
                cur[2] += s4
                cur[3] += s5
                cur[4] += s.bytes_in
                cur[5] += s.bytes_out
                cur[6] += s.duration_ms
                cur[7] = max(cur[7], s.duration_ms)
                cur[8] += rl

        instance_records, workspace_records = [], []
        for (org_id, hour, route_group), vals in buckets.items():
            records = workspace_records if org_id is not None else instance_records
            records.append((org_id or self.default_org_id, hour, route_group, *vals))
        async with control_connection(self.pool, transaction=True) as conn:
            workspace_records = await _live_workspace_records(conn, workspace_records)
            for table, records in (
                ("platform_http_hourly", instance_records),
                ("platform_workspace_http_hourly", workspace_records),
            ):
                if not records:
                    continue
                await conn.executemany(
                    f"""
                    INSERT INTO {table} AS current_rollup (
                        org_id, bucket_hour, route_group,
                        request_count, status_2xx, status_4xx, status_5xx,
                        bytes_in, bytes_out, total_duration_ms, max_duration_ms, rate_limited_count
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
                    ON CONFLICT (org_id, bucket_hour, route_group) DO UPDATE SET
                        request_count      = current_rollup.request_count + EXCLUDED.request_count,
                        status_2xx         = current_rollup.status_2xx + EXCLUDED.status_2xx,
                        status_4xx         = current_rollup.status_4xx + EXCLUDED.status_4xx,
                        status_5xx         = current_rollup.status_5xx + EXCLUDED.status_5xx,
                        bytes_in           = current_rollup.bytes_in + EXCLUDED.bytes_in,
                        bytes_out          = current_rollup.bytes_out + EXCLUDED.bytes_out,
                        total_duration_ms  = current_rollup.total_duration_ms + EXCLUDED.total_duration_ms,
                        max_duration_ms    = GREATEST(current_rollup.max_duration_ms, EXCLUDED.max_duration_ms),
                        rate_limited_count = current_rollup.rate_limited_count + EXCLUDED.rate_limited_count
                    """,
                    records,
                )

    async def _flush_pipeline(self, samples: list[PipelineMetricSample]) -> None:
        # Aggregate by (org_id, bucket_hour, ingest_backend)
        buckets: dict[tuple[UUID, datetime, str], list[Any]] = {}
        for s in samples:
            key = (s.org_id, _truncate_hour(s.occurred_at), s.ingest_backend)
            cur = buckets.get(key)
            if cur is None:
                buckets[key] = [
                    s.messages_received,
                    s.messages_published,
                    s.messages_consumed,
                    s.messages_deduplicated,
                    s.dlq_count,
                    s.publish_timeouts,
                    s.offset_commit_failures,
                    s.flush_batches,
                    s.flush_errors,
                    s.flush_duration_ms,
                    s.flush_duration_ms,
                    s.queue_depth,
                    s.lag_sec,
                    s.captures_policy_discarded,
                ]
            else:
                cur[0] += s.messages_received
                cur[1] += s.messages_published
                cur[2] += s.messages_consumed
                cur[3] += s.messages_deduplicated
                cur[4] += s.dlq_count
                cur[5] += s.publish_timeouts
                cur[6] += s.offset_commit_failures
                cur[7] += s.flush_batches
                cur[8] += s.flush_errors
                cur[9] += s.flush_duration_ms
                cur[10] = max(cur[10], s.flush_duration_ms)
                cur[11] = max(cur[11], s.queue_depth)
                cur[12] = max(cur[12], s.lag_sec)
                cur[13] += s.captures_policy_discarded

        records = [
            (org_id, hour, backend, *vals)
            for (org_id, hour, backend), vals in buckets.items()
        ]
        async with control_connection(self.pool, transaction=True) as conn:
            records = await _live_workspace_records(conn, records)
            if not records:
                return
            await conn.executemany(
                """
                INSERT INTO platform_pipeline_hourly (
                    org_id, bucket_hour, ingest_backend,
                    messages_received, messages_published, messages_consumed,
                    messages_deduplicated, dlq_count, publish_timeouts,
                    offset_commit_failures, flush_batches, flush_errors,
                    total_flush_ms, max_flush_ms, max_queue_depth, max_lag_sec, captures_policy_discarded
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17)
                ON CONFLICT (org_id, bucket_hour, ingest_backend) DO UPDATE SET
                    messages_received      = platform_pipeline_hourly.messages_received + EXCLUDED.messages_received,
                    messages_published     = platform_pipeline_hourly.messages_published + EXCLUDED.messages_published,
                    messages_consumed      = platform_pipeline_hourly.messages_consumed + EXCLUDED.messages_consumed,
                    messages_deduplicated  = platform_pipeline_hourly.messages_deduplicated + EXCLUDED.messages_deduplicated,
                    dlq_count              = platform_pipeline_hourly.dlq_count + EXCLUDED.dlq_count,
                    publish_timeouts       = platform_pipeline_hourly.publish_timeouts + EXCLUDED.publish_timeouts,
                    offset_commit_failures = platform_pipeline_hourly.offset_commit_failures + EXCLUDED.offset_commit_failures,
                    flush_batches          = platform_pipeline_hourly.flush_batches + EXCLUDED.flush_batches,
                    flush_errors           = platform_pipeline_hourly.flush_errors + EXCLUDED.flush_errors,
                    total_flush_ms         = platform_pipeline_hourly.total_flush_ms + EXCLUDED.total_flush_ms,
                    max_flush_ms           = GREATEST(platform_pipeline_hourly.max_flush_ms, EXCLUDED.max_flush_ms),
                    max_queue_depth        = GREATEST(platform_pipeline_hourly.max_queue_depth, EXCLUDED.max_queue_depth),
                    max_lag_sec            = GREATEST(platform_pipeline_hourly.max_lag_sec, EXCLUDED.max_lag_sec),
                    captures_policy_discarded = platform_pipeline_hourly.captures_policy_discarded
                                                + EXCLUDED.captures_policy_discarded
                """,
                records,
            )

    async def _flush_dlq(self, samples: list[DlqEventSample]) -> None:
        records = [
            (
                s.org_id,
                s.occurred_at,
                s.source_topic,
                s.source_partition,
                s.source_offset,
                s.error_type,
                s.signal,
                s.payload_bytes,
                s.payload_omitted,
            )
            for s in samples
        ]
        async with control_connection(self.pool, transaction=True) as conn:
            records = await _live_workspace_records(conn, records)
            if not records:
                return
            await conn.executemany(
                """
                INSERT INTO platform_dlq_events (
                    org_id, occurred_at, source_topic, source_partition, source_offset,
                    error_type, signal, payload_bytes, payload_omitted
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
                """,
                records,
            )

    async def capture_snapshot(self) -> dict[str, Any]:
        """Capture and persist a point-in-time instance health snapshot."""
        res = get_process_resource_usage()
        pool_size = self.pool.get_size() if hasattr(self.pool, "get_size") else 0
        pool_free = self.pool.get_idle_size() if hasattr(self.pool, "get_idle_size") else 0
        pool_max = self.pool.get_max_size() if hasattr(self.pool, "get_max_size") else 0

        t0 = time.perf_counter()
        db_size_bytes = 0
        async with control_connection(self.pool, transaction=True) as conn:
            db_size_bytes = int(await conn.fetchval("SELECT pg_database_size(current_database())") or 0)
            db_ping_ms = round((time.perf_counter() - t0) * 1000.0, 2)

            stream = self.worker.stream_status() if (self.worker and hasattr(self.worker, "stream_status")) else {}
            queue = getattr(self.worker, "queue", None)
            queue_depth = queue.qsize() if queue is not None else 0
            queue_capacity = queue.maxsize if queue is not None else settings.ingest_queue_size
            stream_connected = bool(stream.get("stream_connected", False))
            worker_state = str(stream.get("worker_state", "running" if self.worker else "idle"))

            await conn.execute(
                """
                INSERT INTO platform_instance_snapshots (
                    org_id, captured_at, process_uptime_sec, memory_rss_mb,
                    cpu_user_sec, cpu_sys_sec, db_pool_size, db_pool_free, db_pool_max,
                    db_ping_ms, queue_depth, queue_capacity, stream_connected,
                    worker_state, db_size_bytes
                )
                VALUES ($1, NOW(), $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14)
                """,
                self.default_org_id,
                int(res["process_uptime_sec"]),
                res["memory_rss_mb"],
                res["cpu_user_sec"],
                res["cpu_sys_sec"],
                pool_size,
                pool_free,
                pool_max,
                db_ping_ms,
                queue_depth,
                queue_capacity,
                stream_connected,
                worker_state,
                db_size_bytes,
            )

        return {
            **res,
            "db_pool_size": pool_size,
            "db_pool_free": pool_free,
            "db_pool_max": pool_max,
            "db_ping_ms": db_ping_ms,
            "db_size_bytes": db_size_bytes,
            "queue_depth": queue_depth,
            "queue_capacity": queue_capacity,
            "stream_connected": stream_connected,
            "worker_state": worker_state,
        }


async def collect_live_runtime(pool: asyncpg.Pool, worker: Any | None) -> dict[str, Any]:
    """Return real-time Metis instance status, DB pool, queue, stream, and storage breakdown."""
    res = get_process_resource_usage()
    pool_size = pool.get_size() if hasattr(pool, "get_size") else 0
    pool_free = pool.get_idle_size() if hasattr(pool, "get_idle_size") else 0
    pool_max = pool.get_max_size() if hasattr(pool, "get_max_size") else 0
    pool_in_use = max(0, pool_size - pool_free)

    db_ping_ms = 0.0
    db_size_bytes = 0
    table_storage: list[dict[str, Any]] = []
    db_ok = True
    try:
        t0 = time.perf_counter()
        async with pool.acquire(timeout=2.0) as conn:
            db_size_bytes = int(await conn.fetchval("SELECT pg_database_size(current_database())") or 0)
            db_ping_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            rows = await conn.fetch(
                """
                SELECT
                    relname AS table_name,
                    pg_total_relation_size(relid) AS total_bytes,
                    n_live_tup AS approx_rows
                FROM pg_stat_user_tables
                WHERE schemaname = 'public'
                ORDER BY pg_total_relation_size(relid) DESC
                LIMIT 10
                """
            )
            table_storage = [
                {
                    "table_name": str(r["table_name"]),
                    "total_bytes": int(r["total_bytes"] or 0),
                    "approx_rows": int(r["approx_rows"] or 0),
                }
                for r in rows
            ]
    except Exception:  # noqa: BLE001
        db_ok = False

    stream = worker.stream_status() if (worker and hasattr(worker, "stream_status")) else {}
    queue = getattr(worker, "queue", None)
    queue_depth = queue.qsize() if queue is not None else 0
    queue_capacity = queue.maxsize if queue is not None else settings.ingest_queue_size
    uses_stream = bool(getattr(worker, "uses_stream", False))
    stream_connected = bool(stream.get("stream_connected", False))

    if not db_ok or (uses_stream and not stream_connected):
        status = "degraded"
    else:
        status = "healthy"

    return {
        "scope": "instance",
        "status": status,
        "version": __version__,
        "python_version": platform.python_version(),
        "started_at": _PROCESS_START_UTC.isoformat(),
        "process_uptime_sec": int(res["process_uptime_sec"]),
        "memory_rss_mb": res["memory_rss_mb"],
        "cpu_user_sec": res["cpu_user_sec"],
        "cpu_sys_sec": res["cpu_sys_sec"],
        "ingest_backend": str(stream.get("ingest_backend", settings.ingest_backend)),
        "run_mode": str(stream.get("run_mode", settings.metis_run_mode)),
        "auth_mode": settings.auth_mode.lower(),
        "retention_days": settings.retention_days,
        "db_ok": db_ok,
        "db_ping_ms": db_ping_ms,
        "db_size_bytes": db_size_bytes,
        "db_pool_size": pool_size,
        "db_pool_in_use": pool_in_use,
        "db_pool_free": pool_free,
        "db_pool_max": pool_max,
        "queue_depth": queue_depth,
        "queue_capacity": queue_capacity,
        "uses_stream": uses_stream,
        "stream_connected": stream_connected,
        "memory_flush_failures": int(stream.get("memory_flush_failures", 0) or 0),
        "memory_dropped_items": int(stream.get("memory_dropped_items", 0) or 0),
        "ingest_key_cache_ttl_seconds": settings.ingest_key_cache_ttl_seconds,
        "worker_state": str(stream.get("worker_state", "running" if worker else "idle")),
        "oldest_unprocessed_event_age_sec": stream.get("oldest_unprocessed_event_age_sec"),
        "events_topic": stream.get("events_topic"),
        "usage_topic": stream.get("usage_topic"),
        "metrics_topic": stream.get("metrics_topic"),
        "content_topic": stream.get("content_topic"),
        "dlq_topic": stream.get("dlq_topic"),
        "table_storage": table_storage,
    }


async def collect_workspace_runtime(pool: asyncpg.Pool) -> dict[str, Any]:
    """Return a tenant-safe workspace runtime summary without host, pool, or topic metadata."""
    db_ok = True
    try:
        async with pool.acquire(timeout=2.0) as conn:
            await conn.fetchval("SELECT 1")
    except Exception:  # noqa: BLE001
        db_ok = False

    return {
        "scope": "workspace",
        "status": "healthy" if db_ok else "degraded",
        "version": __version__,
        "python_version": None,
        "started_at": None,
        "process_uptime_sec": None,
        "memory_rss_mb": None,
        "cpu_user_sec": None,
        "cpu_sys_sec": None,
        "ingest_backend": None,
        "run_mode": None,
        "auth_mode": settings.auth_mode.lower(),
        "retention_days": settings.retention_days,
        "db_ok": db_ok,
        "db_ping_ms": None,
        "db_size_bytes": None,
        "db_pool_size": None,
        "db_pool_in_use": None,
        "db_pool_free": None,
        "db_pool_max": None,
        "queue_depth": None,
        "queue_capacity": None,
        "uses_stream": None,
        "stream_connected": None,
        "worker_state": None,
        "oldest_unprocessed_event_age_sec": None,
        "events_topic": None,
        "usage_topic": None,
        "metrics_topic": None,
        "content_topic": None,
        "dlq_topic": None,
        "table_storage": [],
    }


def render_prometheus_metrics(runtime: dict[str, Any]) -> str:
    """Render instance runtime metrics in Prometheus text exposition format (0.0.4)."""
    up = 1 if runtime.get("status") == "healthy" else 0
    uptime_sec = float(runtime.get("process_uptime_sec") or 0.0)
    rss_bytes = round(float(runtime.get("memory_rss_mb") or 0.0) * 1024 * 1024)
    db_ok = 1 if runtime.get("db_ok") else 0
    db_ping_ms = float(runtime.get("db_ping_ms") or 0.0)
    pool_in_use = int(runtime.get("db_pool_in_use") or 0)
    pool_free = int(runtime.get("db_pool_free") or 0)
    pool_max = int(runtime.get("db_pool_max") or 0)
    queue_depth = int(runtime.get("queue_depth") or 0)
    stream_connected = 1 if runtime.get("stream_connected") else 0
    memory_flush_failures = int(runtime.get("memory_flush_failures") or 0)
    memory_dropped_items = int(runtime.get("memory_dropped_items") or 0)
    key_cache_ttl = runtime.get("ingest_key_cache_ttl_seconds")
    if key_cache_ttl is None:
        key_cache_ttl = settings.ingest_key_cache_ttl_seconds

    metrics = [
        ("metis_up", "gauge", "1 if Metis instance status is healthy, 0 otherwise.", up),
        ("metis_process_uptime_seconds", "gauge", "Process uptime in seconds.", uptime_sec),
        ("metis_process_memory_rss_bytes", "gauge", "Process resident set size in bytes.", rss_bytes),
        ("metis_db_ok", "gauge", "1 if PostgreSQL connectivity check succeeded, 0 otherwise.", db_ok),
        ("metis_db_ping_ms", "gauge", "PostgreSQL round-trip ping latency in milliseconds.", db_ping_ms),
        ("metis_db_pool_in_use", "gauge", "PostgreSQL pool connections currently in use.", pool_in_use),
        ("metis_db_pool_free", "gauge", "PostgreSQL pool idle connections.", pool_free),
        ("metis_db_pool_max", "gauge", "Maximum PostgreSQL pool size.", pool_max),
        ("metis_ingest_queue_depth", "gauge", "Current in-memory ingest queue depth.", queue_depth),
        (
            "metis_stream_connected",
            "gauge",
            "1 if stream broker producer/consumer is connected, 0 otherwise.",
            stream_connected,
        ),
        (
            "metis_memory_flush_failures_total",
            "counter",
            "Total failed memory-backend ingest batch flushes after bounded retries.",
            memory_flush_failures,
        ),
        (
            "metis_memory_dropped_items_total",
            "counter",
            "Total telemetry items dropped by memory backend after exhausted flush retries.",
            memory_dropped_items,
        ),
        (
            "metis_ingest_key_cache_ttl_seconds",
            "gauge",
            "Configured OTLP ingest key cache TTL in seconds (0 disables result caching).",
            key_cache_ttl,
        ),
    ]
    lines: list[str] = []
    for name, metric_type, help_text, value in metrics:
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} {metric_type}")
        lines.append(f"{name} {value}")
    return "\n".join(lines) + "\n"
