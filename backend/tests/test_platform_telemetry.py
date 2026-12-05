from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from uuid import uuid4

import httpx
import pytest

from metis.analytics.insights import compute_platform_health_insights
from metis.analytics.repository import AnalyticsRepository
from metis.config import settings
from metis.main import app
from metis.platform_telemetry import (
    PlatformTelemetryCollector,
    classify_route_group,
    collect_live_runtime,
    get_process_resource_usage,
    render_prometheus_metrics,
    sanitize_user_agent,
)


async def test_fractional_ingest_key_cache_ttl_is_reported(monkeypatch) -> None:
    monkeypatch.setattr(settings, "ingest_key_cache_ttl_seconds", 0.5)
    runtime = await collect_live_runtime(None, None)
    assert runtime["ingest_key_cache_ttl_seconds"] == 0.5
    assert "metis_ingest_key_cache_ttl_seconds 0.5\n" in render_prometheus_metrics(runtime)


class _RecordingConn:
    def __init__(
        self,
        fetchrow_results: list | None = None,
        fetch_results: list | None = None,
        fetchval_results: list | None = None,
    ) -> None:
        self._fetchrow_iter = iter(fetchrow_results or [])
        self._fetch_iter = iter(fetch_results or [])
        self._fetchval_iter = iter(fetchval_results or [])
        self.executed: list[tuple[str, tuple]] = []
        self.executemany_calls: list[tuple[str, list]] = []
        self.queries: list[tuple[str, tuple]] = []

    @asynccontextmanager
    async def transaction(self):
        yield

    async def fetchrow(self, query: str, *args):
        self.queries.append((query, args))
        return next(self._fetchrow_iter)

    async def fetch(self, query: str, *args):
        self.queries.append((query, args))
        return next(self._fetch_iter)

    async def fetchval(self, query: str, *args):
        self.queries.append((query, args))
        return next(self._fetchval_iter)

    async def execute(self, query: str, *args):
        self.executed.append((query, args))
        return "INSERT 0 1"

    async def executemany(self, query: str, records):
        self.executemany_calls.append((query, list(records)))


class _RecordingPool:
    def __init__(
        self,
        fetchrow_results: list | None = None,
        fetch_results: list | None = None,
        fetchval_results: list | None = None,
    ) -> None:
        self.conn = _RecordingConn(fetchrow_results, fetch_results, fetchval_results)

    @asynccontextmanager
    async def acquire(self, timeout: float | None = None):
        yield self.conn

    def get_size(self) -> int:
        return 4

    def get_idle_size(self) -> int:
        return 3

    def get_max_size(self) -> int:
        return 15


def test_classify_route_group_and_sanitizers() -> None:
    assert classify_route_group("/v1/logs") == "otlp_logs"
    assert classify_route_group("/v1/metrics") == "otlp_metrics"
    assert classify_route_group("/v1/traces") == "otlp_traces"
    assert classify_route_group("/api/v1/auth/login") == "auth_api"
    assert classify_route_group("/api/v1/system/health") == "system_api"
    assert classify_route_group("/api/v1/spend") == "analytics_api"
    assert classify_route_group("/healthz") == "health"
    assert classify_route_group("/readyz/ingest") == "health"
    assert classify_route_group("/install.sh") == "installer"
    assert classify_route_group("/assets/app.js") == "static_ui"
    assert classify_route_group("/unknown/path") == "other"

    assert sanitize_user_agent(None) is None
    assert sanitize_user_agent("   ") is None
    assert sanitize_user_agent("Mozilla/5.0\x00\x0aTest") == "Other"
    assert sanitize_user_agent("Mozilla/5.0 Chrome/fixture") == "Chrome"
    assert sanitize_user_agent("x" * 500) == "Other"

    res = get_process_resource_usage()
    assert res["memory_rss_mb"] > 0
    assert res["process_uptime_sec"] >= 0


@pytest.mark.asyncio
async def test_collector_flushes_hourly_http_pipeline_and_dlq() -> None:
    org_id = uuid4()
    pool = _RecordingPool(fetch_results=[[{"id": org_id}], [{"id": org_id}]])
    collector = PlatformTelemetryCollector(pool, org_id)  # type: ignore[arg-type]

    ts = datetime(2026, 11, 29, 10, 15, tzinfo=UTC)
    collector.record_http(
        route_group="otlp_logs",
        status_code=200,
        bytes_in=2048,
        bytes_out=64,
        duration_ms=12,
        occurred_at=ts,
    )
    collector.record_http(
        route_group="otlp_logs",
        status_code=429,
        bytes_in=512,
        bytes_out=128,
        duration_ms=25,
        occurred_at=ts.replace(minute=42),
    )
    collector.record_pipeline(
        ingest_backend="memory",
        messages_received=50,
        messages_published=50,
        messages_consumed=48,
        messages_deduplicated=2,
        flush_batches=1,
        flush_duration_ms=18,
        queue_depth=7,
        occurred_at=ts,
    )
    collector.record_dlq_event(
        error_type="InvalidOtlpPayload",
        signal="logs",
        source_topic="otlp.logs",
        payload_bytes=980,
        occurred_at=ts,
    )

    await collector.flush_all()

    assert len(pool.conn.executemany_calls) == 3

    http_sql, http_rows = pool.conn.executemany_calls[0]
    assert "INSERT INTO platform_http_hourly" in http_sql
    assert len(http_rows) == 1
    row = http_rows[0]
    assert row[0] == org_id
    assert row[1] == datetime(2026, 11, 29, 10, 0, tzinfo=UTC)
    assert row[2] == "otlp_logs"
    assert row[3] == 2  # request_count
    assert row[4] == 1  # status_2xx
    assert row[5] == 1  # status_4xx
    assert row[6] == 0  # status_5xx
    assert row[7] == 2560  # bytes_in
    assert row[8] == 192  # bytes_out
    assert row[9] == 37  # total_duration_ms
    assert row[10] == 25  # max_duration_ms
    assert row[11] == 1  # rate_limited_count

    pipe_sql, pipe_rows = pool.conn.executemany_calls[1]
    assert "INSERT INTO platform_pipeline_hourly" in pipe_sql
    assert pipe_rows[0][3] == 50  # messages_received
    assert pipe_rows[0][5] == 48  # messages_consumed
    assert pipe_rows[0][6] == 2   # messages_deduplicated

    dlq_sql, dlq_rows = pool.conn.executemany_calls[2]
    assert "INSERT INTO platform_dlq_events" in dlq_sql
    assert dlq_rows[0][5] == "InvalidOtlpPayload"
    assert dlq_rows[0][8] is True  # payload_omitted


def test_compute_platform_health_insights_empty_and_zero_denominators() -> None:
    empty_data = {
        "runtime": {"status": "healthy", "db_pool_max": 0, "db_pool_in_use": 0, "db_ping_ms": 0.0},
        "summary": {},
        "daily": [],
        "dlq_summary": {"total": 0, "quarantined": 0, "acknowledged": 0, "resolved": 0},
        "snapshots": [],
    }
    res = compute_platform_health_insights(empty_data, days=30)
    assert "online and ready" in res["headline"]
    assert res["highlights"] == []
    assert res["metrics"]["pool_utilization_pct"] == 0.0
    assert res["metrics"]["login_failure_rate_pct"] == 0.0


def test_compute_platform_health_insights_flags_anomalies_and_risks() -> None:
    daily = [
        {"day": f"2026-11-{day:02d}", "bytes_in": 1_000_000, "bytes_out": 500_000}
        for day in range(1, 10)
    ]
    # Spike on day 10
    daily.append({"day": "2026-11-10", "bytes_in": 12_000_000, "bytes_out": 4_000_000})

    data = {
        "runtime": {
            "status": "healthy",
            "db_pool_max": 10,
            "db_pool_in_use": 8,
            "db_ping_ms": 62.5,
            "memory_rss_mb": 210.0,
        },
        "summary": {
            "total_requests": 10_000,
            "error_5xx": 15,
            "error_rate_pct": 2.5,
            "rate_limited_count": 0,
            "avg_latency_ms": 44.0,
            "total_bandwidth_bytes": 29_500_000,
            "messages_received": 5000,
            "messages_consumed": 4980,
            "messages_deduplicated": 20,
            "dlq_count": 12,
            "flush_errors": 2,
            "publish_timeouts": 1,
            "login_success_count": 8,
            "login_failure_count": 6,
        },
        "daily": daily,
        "dlq_summary": {"total": 12, "quarantined": 10, "acknowledged": 1, "resolved": 1},
        "snapshots": [{"memory_rss_mb": 245.5}],
    }
    res = compute_platform_health_insights(data, days=10)
    ids = {h["id"] for h in res["highlights"]}
    assert "platform_dlq_quarantined" in ids
    assert "platform_auth_failures" in ids
    assert "platform_http_errors" in ids
    assert "platform_pipeline_errors" in ids
    assert "platform_bandwidth_spike" in ids
    assert "platform_db_pressure" in ids
    assert res["metrics"]["peak_memory_rss_mb"] == 245.5
    assert res["metrics"]["pool_utilization_pct"] == 80.0
    assert res["metrics"]["anomaly_count"] == 1


@pytest.mark.asyncio
async def test_repository_get_platform_health_scopes_by_org_id() -> None:
    org_id = uuid4()
    pool = _RecordingPool(
        fetchrow_results=[
            {
                "total_requests": 100,
                "status_2xx": 98,
                "status_4xx": 2,
                "status_5xx": 0,
                "bytes_in": 50_000,
                "bytes_out": 12_000,
                "total_duration_ms": 1_500,
                "max_duration_ms": 110,
                "rate_limited_count": 0,
            },
            {
                "messages_received": 400,
                "messages_published": 400,
                "messages_consumed": 395,
                "messages_deduplicated": 5,
                "captures_policy_discarded": 3,
                "dlq_count": 0,
                "publish_timeouts": 0,
                "offset_commit_failures": 0,
                "flush_batches": 4,
                "flush_errors": 0,
                "total_flush_ms": 80,
                "max_flush_ms": 30,
                "max_queue_depth": 12,
                "max_lag_sec": 0.2,
            },
            {
                "login_success_count": 3,
                "login_failure_count": 0,
                "logout_count": 1,
                "unique_login_ips": 2,
            },
            {"total": 0, "quarantined": 0, "acknowledged": 0, "resolved": 0},
        ],
        fetch_results=[
            [
                {
                    "day": date(2026, 11, 29),
                    "requests": 100,
                    "errors": 2,
                    "errors_5xx": 0,
                    "bytes_in": 50_000,
                    "bytes_out": 12_000,
                    "total_duration_ms": 1_500,
                    "rate_limited": 0,
                    "messages_received": 400,
                    "messages_consumed": 395,
                    "messages_deduplicated": 5,
                    "captures_policy_discarded": 3,
                    "dlq_count": 0,
                    "max_queue_depth": 12,
                    "login_success": 3,
                    "login_failure": 0,
                }
            ],
            [],  # by_route
            [],  # dlq_by_error
            [],  # dlq_events
            [{
                "id": 1,
                "occurred_at": datetime(2026, 11, 29, tzinfo=UTC),
                "event_type": "login_success",
                "actor": "admin",
                "client_ip": "198.51.100.45",
                "user_agent": "Mozilla Chrome/140 Safari/537 private detail",
                "auth_mode": "password",
                "failure_reason": None,
            }],
            [],  # snapshots
        ],
    )

    repo = AnalyticsRepository(pool)  # type: ignore[arg-type]
    result = await repo.get_platform_health(org_id, days=7)

    assert result["summary"]["total_requests"] == 100
    assert result["summary"]["total_bandwidth_bytes"] == 62_000
    assert result["summary"]["avg_latency_ms"] == 15.0
    assert result["summary"]["avg_flush_ms"] == 20.0
    assert result["summary"]["messages_consumed"] == 395
    assert result["summary"]["login_success_count"] == 3
    assert result["auth_events"][0]["client_ip"] == "198.51.100.0/24"
    assert result["auth_events"][0]["user_agent"] == "Chrome"
    # Every SQL query must be scoped to org_id as $1
    assert len(pool.conn.queries) == 10
    for _, args in pool.conn.queries:
        assert args[0] == org_id


@pytest.mark.asyncio
async def test_patch_dlq_status_records_audit_log_and_handles_404(monkeypatch) -> None:
    org_id = uuid4()
    pool = _RecordingPool(
        fetchrow_results=[
            {
                "id": 42,
                "status": "resolved",
                "prev_status": "quarantined",
                "error_type": "InvalidOtlpPayload",
                "signal": "logs",
                "source_topic": "otlp.logs",
            },
            None,
        ]
    )
    repo = AnalyticsRepository(pool)  # type: ignore[arg-type]
    monkeypatch.setattr(settings, "auth_mode", "none")

    app.state.pool = pool
    app.state.analytics_repo = repo
    app.state.default_org_id = org_id
    app.state.demo_org_id = uuid4()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        resp = await client.patch(
            "/api/v1/system/dlq/42",
            json={"status": "resolved"},
            headers={"x-metis-actor": "ops-admin"},
        )
        assert resp.status_code == 200
        assert resp.json() == {"id": 42, "status": "resolved"}

        # Audit log written with status diff
        assert len(pool.conn.executed) == 1
        sql, args = pool.conn.executed[0]
        assert "INSERT INTO audit_logs" in sql
        assert args[0] == org_id
        assert args[1] == "admin"
        assert args[2] == "system"
        assert args[3] == "dlq.updated"
        assert args[5] == "dlq-42"

        # Non-existent or other-org DLQ event returns 404
        resp_404 = await client.patch("/api/v1/system/dlq/999", json={"status": "acknowledged"})
        assert resp_404.status_code == 404


@pytest.mark.asyncio
async def test_login_records_auth_event_without_exposing_password(monkeypatch) -> None:
    org_id = uuid4()
    pool = _RecordingPool()
    collector = PlatformTelemetryCollector(pool, org_id)  # type: ignore[arg-type]

    monkeypatch.setattr(settings, "auth_mode", "password")
    monkeypatch.setattr(settings, "admin_password", "super-secret-pw")
    monkeypatch.setattr(app.state, "dashboard_login_limits", None, raising=False)

    app.state.pool = pool
    app.state.platform_telemetry = collector
    app.state.default_org_id = org_id

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        bad = await client.post("/api/v1/auth/login", json={"password": "wrong-password-123"}, headers={"X-Metis-CSRF": "1"})
        assert bad.status_code == 401

        good = await client.post("/api/v1/auth/login", json={"password": "super-secret-pw"}, headers={"X-Metis-CSRF": "1"})
        assert good.status_code == 200

    auth_inserts = [entry for entry in pool.conn.executed if "INSERT INTO platform_auth_events" in entry[0]]
    assert len(auth_inserts) == 2
    fail_sql, fail_args = auth_inserts[0]
    assert "INSERT INTO platform_auth_events" in fail_sql
    assert fail_args[1] == "login_failure"
    assert fail_args[6] == "invalid_password"
    # Verify raw password never appears in any stored argument
    assert all("wrong-password-123" not in str(a) for a in fail_args)

    ok_sql, ok_args = auth_inserts[1]
    assert "INSERT INTO platform_auth_events" in ok_sql
    assert ok_args[1] == "login_success"
    assert all("super-secret-pw" not in str(a) for a in ok_args)


@pytest.mark.parametrize("stage", ["acquire", "insert"])
async def test_auth_event_telemetry_cannot_wait_indefinitely(monkeypatch, stage: str) -> None:
    waiting = asyncio.Event()
    stalled = asyncio.Event()

    class _StalledPool:
        @asynccontextmanager
        async def acquire(self):
            if stage == "acquire":
                waiting.set()
                await stalled.wait()
            yield self

        @asynccontextmanager
        async def transaction(self):
            yield

        async def execute(self, _query, *_args):
            waiting.set()
            await stalled.wait()

    monkeypatch.setattr("metis.platform_telemetry._AUTH_EVENT_TIMEOUT_SECONDS", 0)
    collector = PlatformTelemetryCollector(_StalledPool(), uuid4())  # type: ignore[arg-type]
    await asyncio.wait_for(collector.record_auth_event(event_type="login_success"), timeout=1)
    assert waiting.is_set()
