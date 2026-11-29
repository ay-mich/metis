from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import httpx
import pytest

from metis.analytics.repository import AnalyticsRepository
from metis.auth import ResolvedKey
from metis.ingest.router import SlidingWindowRateLimiter
from metis.ingest.worker import IngestWorker
from metis.main import app
from metis.models import KeyUsageEvent


class _FakeConn:
    def __init__(self, fetchrow_results: list | None = None, fetch_results: list | None = None) -> None:
        self._fetchrow_iter = iter(fetchrow_results or [])
        self._fetch_iter = iter(fetch_results or [])
        self.executemany_calls: list[tuple[str, list]] = []

    @asynccontextmanager
    async def transaction(self):
        yield

    async def fetchrow(self, query: str, *args):
        return next(self._fetchrow_iter)

    async def fetch(self, query: str, *args):
        return next(self._fetch_iter)

    async def executemany(self, query: str, records: list) -> None:
        self.executemany_calls.append((query, list(records)))


class _FakePool:
    def __init__(self, fetchrow_results: list | None = None, fetch_results: list | None = None) -> None:
        self.conn = _FakeConn(fetchrow_results, fetch_results)

    @asynccontextmanager
    async def acquire(self, timeout: float | None = None):
        yield self.conn


class _RecordingWorker:
    def __init__(self) -> None:
        self.items: list = []
        self.key_events: list[KeyUsageEvent] = []

    def enqueue_many(self, items: list) -> bool:
        self.items.extend(items)
        return True

    def record_key_usage(self, event: KeyUsageEvent) -> None:
        self.key_events.append(event)


class _FakeKeyCache:
    def __init__(self, valid_token: str) -> None:
        self.valid_token = valid_token
        self.org_id = uuid4()
        self.key_id = uuid4()

    async def resolve(self, raw_token: str) -> ResolvedKey | None:
        if raw_token == self.valid_token:
            return ResolvedKey(
                key_id=self.key_id,
                org_id=self.org_id,
                default_team="Platform",
                expires_at=9_999_999_999.0,
            )
        return None


@pytest.mark.asyncio
async def test_otlp_ingest_records_key_usage_for_success_and_error() -> None:
    token = "mt_live_usage_tracking_token"
    cache = _FakeKeyCache(token)
    worker = _RecordingWorker()
    app.state.key_cache = cache
    app.state.ingest_worker = worker
    app.state.ingest_rate_limiter = SlidingWindowRateLimiter(max_requests=100)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        ok = await client.post(
            "/v1/logs",
            content=b"{}",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        assert ok.status_code == 200

        bad = await client.post(
            "/v1/metrics",
            content=b"not-valid-json",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        assert bad.status_code == 400

    assert len(worker.key_events) == 2
    ev_ok, ev_bad = worker.key_events
    assert ev_ok.key_id == cache.key_id
    assert ev_ok.signal == "logs"
    assert ev_ok.status_code == 200
    assert ev_ok.is_error is False
    assert ev_ok.bytes_received == 2

    assert ev_bad.key_id == cache.key_id
    assert ev_bad.signal == "metrics"
    assert ev_bad.status_code == 400
    assert ev_bad.is_error is True


@pytest.mark.asyncio
async def test_worker_flush_key_usage_aggregates_lifetime_and_daily() -> None:
    pool = _FakePool()
    worker = IngestWorker(pool)  # type: ignore[arg-type]
    key_id = uuid4()
    org_id = uuid4()
    t1 = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)
    t2 = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)

    await worker.flush_key_usage(
        [
            KeyUsageEvent(
                key_id=key_id,
                org_id=org_id,
                occurred_at=t1,
                signal="logs",
                status_code=200,
                duration_ms=12,
                bytes_received=1500,
                events_count=5,
                is_error=False,
            ),
            KeyUsageEvent(
                key_id=key_id,
                org_id=org_id,
                occurred_at=t2,
                signal="metrics",
                status_code=400,
                duration_ms=45,
                bytes_received=300,
                events_count=0,
                is_error=True,
            ),
        ]
    )

    assert len(pool.conn.executemany_calls) == 2
    update_sql, update_rows = pool.conn.executemany_calls[0]
    assert "UPDATE ingest_keys" in update_sql
    assert len(update_rows) == 1
    row = update_rows[0]
    assert row[0] == key_id
    assert row[1] == t1  # first_used_at
    assert row[2] == t2  # last_used_at
    assert row[3] == 2  # request_count
    assert row[4] == 1  # error_count
    assert row[5] == 5  # events_ingested
    assert row[6] == 1800  # bytes_ingested
    assert row[7] == 57  # total_latency_ms
    assert row[8] == 1  # logs_requests
    assert row[9] == 1  # metrics_requests
    assert row[10] == 0  # traces_requests
    assert row[11] == 400  # last_status_code
    assert row[12] == "metrics"  # last_signal

    daily_sql, daily_rows = pool.conn.executemany_calls[1]
    assert "INSERT INTO ingest_key_daily_stats" in daily_sql
    assert len(daily_rows) == 1
    drow = daily_rows[0]
    assert drow[2] == date(2026, 11, 27)
    assert drow[3] == 2  # request_count
    assert drow[8] == 45  # max_latency_ms


@pytest.mark.asyncio
async def test_keys_overview_and_detail_endpoints() -> None:
    now = datetime.now(UTC)
    key_id = uuid4()
    org_id = uuid4()

    overview_pool = _FakePool(
        fetch_results=[
            [
                {
                    "id": key_id,
                    "name": "MDM Rollout",
                    "key_prefix": "mt_live_abc123",
                    "default_team": "Platform",
                    "created_at": now - timedelta(days=20),
                    "first_used_at": now - timedelta(days=19),
                    "last_used_at": now - timedelta(hours=1),
                    "revoked_at": None,
                    "expires_at": now - timedelta(minutes=1),
                    "request_count": 500,
                    "error_count": 5,
                    "events_ingested": 2500,
                    "bytes_ingested": 1_200_000,
                    "total_latency_ms": 10_000,
                    "logs_requests": 300,
                    "metrics_requests": 150,
                    "traces_requests": 50,
                    "last_status_code": 200,
                    "last_signal": "logs",
                    "window_requests": 200,
                    "window_errors": 2,
                    "window_events": 1000,
                    "window_bytes": 500_000,
                    "window_latency_ms": 3_600,
                    "window_max_latency_ms": 92,
                    "active_days": 10,
                    "requests_24h": 25,
                    "requests_7d": 110,
                    "requests_30d": 200,
                }
            ]
        ]
    )
    app.state.analytics_repo = AnalyticsRepository(overview_pool)  # type: ignore[arg-type]
    app.state.default_org_id = org_id

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        resp = await client.get("/api/v1/keys?days=30&include_revoked=true")
        assert resp.status_code == 200
        body = resp.json()
        assert body["summary"]["active_keys"] == 0
        assert body["summary"]["expired_keys"] == 1
        assert body["summary"]["window_requests"] == 200
        assert body["summary"]["avg_latency_ms"] == 18.0
        assert body["summary"]["error_rate_pct"] == 1.0
        k = body["keys"][0]
        assert k["status"] == "expired"
        assert k["avg_daily_requests"] == 20.0
        assert k["first_used_at"] is not None
        assert k["last_used_at"] is not None

    detail_pool = _FakePool(
        fetchrow_results=[
            {
                "id": key_id,
                "name": "MDM Rollout",
                "key_prefix": "mt_live_abc123",
                "default_team": "Platform",
                "created_at": now - timedelta(days=20),
                "first_used_at": now - timedelta(days=19),
                "last_used_at": now - timedelta(hours=1),
                "revoked_at": None,
                "expires_at": None,
                "request_count": 500,
                "error_count": 5,
                "events_ingested": 2500,
                "bytes_ingested": 1_200_000,
                "total_latency_ms": 10_000,
                "logs_requests": 300,
                "metrics_requests": 150,
                "traces_requests": 50,
                "last_status_code": 200,
                "last_signal": "logs",
            }
        ],
        fetch_results=[
            [
                {
                    "day": date(2026, 11, 27),
                    "request_count": 100,
                    "error_count": 1,
                    "events_ingested": 600,
                    "bytes_ingested": 250_000,
                    "total_latency_ms": 1800,
                    "max_latency_ms": 84,
                    "logs_requests": 60,
                    "metrics_requests": 30,
                    "traces_requests": 10,
                }
            ]
        ],
    )
    app.state.analytics_repo = AnalyticsRepository(detail_pool)  # type: ignore[arg-type]

    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        resp = await client.get(f"/api/v1/keys/{key_id}?days=30")
        assert resp.status_code == 200
        d = resp.json()
        assert d["key"]["status"] == "active"
        assert d["key"]["expires_at"] is None
        assert d["window_summary"]["requests"] == 100
        assert d["window_summary"]["avg_latency_ms"] == 18.0
        assert d["window_summary"]["max_latency_ms"] == 84
        assert d["window_summary"]["events_per_request"] == 6.0
        assert d["signals"][0] == {"signal": "logs", "requests": 60, "share_pct": 60.0}
