from __future__ import annotations

import asyncio
import json
import os
import secrets
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import asyncpg
import httpx
import psycopg
import pytest
from fastapi import FastAPI
from psycopg import sql

from metis import __version__
from metis.analytics.repository import AnalyticsRepository
from metis.analytics.router import router as analytics_router
from metis.auth import ResolvedKey
from metis.config import settings
from metis.dashboard_security import DashboardSecurityMiddleware
from metis.db import EDGE_RUNTIME_ROLE, run_alembic_migrations
from metis.demo import _seed_demo_audit_logs, _seed_demo_collectors
from metis.ingest.installer import router as installer_router
from metis.ingest.router import SlidingWindowRateLimiter
from metis.ingest.router import router as ingest_router
from metis.platform_telemetry import classify_route_group
from metis.tenant import control_connection, tenant_connection


class _InMemoryCollectorConn:
    def __init__(self, state: _InMemoryCollectorPool) -> None:
        self._state = state
        self._tenant_id: UUID | None = None

    @asynccontextmanager
    async def transaction(self):
        yield

    async def execute(self, query: str, *args):
        if "set_config" in query:
            if args[0] == "metis.tenant_id":
                self._tenant_id = UUID(args[1])
            return "SET"
        if "INSERT INTO audit_logs" in query:
            if "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb)" in query:
                org_id, occurred_at, actor, category, action, entity_type, entity_id, summary, changes = args
            else:
                org_id, actor, category, action, entity_type, entity_id, summary, changes = args
                occurred_at = datetime.now(UTC)
            if self._tenant_id is not None:
                assert self._tenant_id == org_id
            self._state.audit_logs.append(
                {
                    "org_id": org_id,
                    "occurred_at": occurred_at,
                    "actor": actor,
                    "category": category,
                    "action": action,
                    "entity_type": entity_type,
                    "entity_id": entity_id,
                    "summary": summary,
                    "changes": json.loads(changes),
                }
            )
            return "INSERT 0 1"
        return "OK"

    async def executemany(self, query: str, records):
        if "INSERT INTO collectors" in query:
            for row in records:
                (
                    org_id,
                    collector_id,
                    hostname,
                    developer_identifier,
                    collector_version,
                    os_platform,
                    deployment_mode,
                    status,
                    pending_events,
                    pending_bytes,
                    max_buffer_bytes,
                    dropped_events,
                    rejected_events,
                    oldest_pending_event_at,
                    last_successful_delivery_at,
                    last_heartbeat_at,
                    first_seen_at,
                    key_prefix,
                ) = row
                if self._tenant_id is not None:
                    assert self._tenant_id == org_id
                key = (org_id, collector_id)
                if key not in self._state.collectors:
                    self._state.collectors[key] = {
                        "org_id": org_id,
                        "collector_id": collector_id,
                        "hostname": hostname,
                        "developer_identifier": developer_identifier,
                        "collector_version": collector_version,
                        "os_platform": os_platform,
                        "deployment_mode": deployment_mode,
                        "status": status,
                        "pending_events": pending_events,
                        "pending_bytes": pending_bytes,
                        "max_buffer_bytes": max_buffer_bytes,
                        "dropped_events": dropped_events,
                        "rejected_events": rejected_events,
                        "oldest_pending_event_at": oldest_pending_event_at,
                        "last_successful_delivery_at": last_successful_delivery_at,
                        "last_heartbeat_at": last_heartbeat_at,
                        "first_seen_at": first_seen_at,
                        "key_prefix": key_prefix,
                    }
        elif "INSERT INTO audit_logs" in query:
            for row in records:
                org_id, occurred_at, actor, category, action, entity_type, entity_id, summary, changes = row
                if self._tenant_id is not None:
                    assert self._tenant_id == org_id
                self._state.audit_logs.append(
                    {
                        "org_id": org_id,
                        "occurred_at": occurred_at,
                        "actor": actor,
                        "category": category,
                        "action": action,
                        "entity_type": entity_type,
                        "entity_id": entity_id,
                        "summary": summary,
                        "changes": json.loads(changes),
                    }
                )

    async def fetchval(self, query: str, *args):
        if "FROM collectors" in query and "EXISTS" in query:
            org_id = args[0]
            if self._tenant_id is not None:
                assert self._tenant_id == org_id
            return any(k[0] == org_id for k in self._state.collectors)
        if "FROM audit_logs" in query and "EXISTS" in query:
            org_id = args[0]
            if self._tenant_id is not None:
                assert self._tenant_id == org_id
            return any(entry["org_id"] == org_id for entry in self._state.audit_logs)
        if "SELECT enabled_agents FROM organizations" in query:
            return ["claude_code"]
        return None

    async def fetchrow(self, query: str, *args):
        if "INSERT INTO collectors" in query:
            (
                org_id,
                collector_id,
                hostname,
                developer_identifier,
                collector_version,
                os_platform,
                deployment_mode,
                status,
                pending_events,
                pending_bytes,
                max_buffer_bytes,
                dropped_events,
                rejected_events,
                oldest_pending_event_at,
                last_successful_delivery_at,
                key_prefix,
            ) = args
            if self._tenant_id is not None:
                assert self._tenant_id == org_id
            key = (org_id, collector_id)
            now = datetime.now(UTC)
            existing = self._state.collectors.get(key)
            inserted = existing is None
            first_seen_at = now if existing is None else existing["first_seen_at"]
            self._state.collectors[key] = {
                "org_id": org_id,
                "collector_id": collector_id,
                "hostname": hostname,
                "developer_identifier": developer_identifier,
                "collector_version": collector_version,
                "os_platform": os_platform,
                "deployment_mode": deployment_mode,
                "status": status,
                "pending_events": pending_events,
                "pending_bytes": pending_bytes,
                "max_buffer_bytes": max_buffer_bytes,
                "dropped_events": dropped_events,
                "rejected_events": rejected_events,
                "oldest_pending_event_at": oldest_pending_event_at,
                "last_successful_delivery_at": last_successful_delivery_at,
                "last_heartbeat_at": now,
                "first_seen_at": first_seen_at,
                "key_prefix": key_prefix,
            }
            return {"inserted": inserted}
        if "DELETE FROM collectors" in query:
            org_id, collector_id = args
            if self._tenant_id is not None:
                assert self._tenant_id == org_id
            removed = self._state.collectors.pop((org_id, collector_id), None)
            if removed is None:
                return None
            return {
                "collector_id": removed["collector_id"],
                "hostname": removed["hostname"],
                "deployment_mode": removed["deployment_mode"],
            }
        return None

    async def fetch(self, query: str, *args):
        if "FROM collectors" in query:
            org_id = args[0]
            if self._tenant_id is not None:
                assert self._tenant_id == org_id
            rows = [dict(v, reported=v["dropped_events"]) for (row_org, _), v in self._state.collectors.items() if row_org == org_id]
            rows.sort(key=lambda r: (r["last_heartbeat_at"], r["collector_id"]), reverse=True)
            return rows
        return []


class _InMemoryCollectorPool:
    def __init__(self) -> None:
        self.collectors: dict[tuple[UUID, str], dict] = {}
        self.audit_logs: list[dict] = []

    @asynccontextmanager
    async def acquire(self):
        yield _InMemoryCollectorConn(self)


class _MappingKeyCache:
    def __init__(self, tokens: dict[str, ResolvedKey]) -> None:
        self._tokens = tokens

    async def resolve(self, raw_token: str) -> ResolvedKey | None:
        return self._tokens.get(raw_token)


class _FakeWorker:
    uses_stream = False

    def enqueue_many(self, _items) -> bool:
        return True

    def record_key_usage(self, _event) -> None:
        pass


def _build_test_app(
    pool: _InMemoryCollectorPool,
    *,
    tokens: dict[str, ResolvedKey] | None = None,
    default_org_id: UUID | None = None,
    demo_org_id: UUID | None = None,
) -> FastAPI:
    app = FastAPI()
    app.include_router(ingest_router)
    app.include_router(analytics_router)
    app.include_router(installer_router)
    app.state.pool = pool
    app.state.analytics_repo = AnalyticsRepository(pool)  # type: ignore[arg-type]
    app.state.key_cache = _MappingKeyCache(tokens or {})
    app.state.ingest_worker = _FakeWorker()
    app.state.ingest_rate_limiter = SlidingWindowRateLimiter(10_000)
    app.state.default_org_id = default_org_id or uuid4()
    app.state.demo_org_id = demo_org_id
    return app


@pytest.mark.asyncio
async def test_collector_heartbeat_upsert_audit_and_privacy_isolation(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deployment_mode", "shared")
    pool = _InMemoryCollectorPool()
    org_a, org_b = uuid4(), uuid4()
    token_a = "mt_live_org_a_secret_token_value_123456"
    token_b = "mt_live_org_b_secret_token_value_987654"
    app = _build_test_app(
        pool,
        tokens={
            token_a: ResolvedKey(uuid4(), org_a, "Core", 0.0),
            token_b: ResolvedKey(uuid4(), org_b, "Platform", 0.0),
        },
        default_org_id=org_a,
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        # First heartbeat registers collector and logs audit entry
        resp1 = await client.post(
            "/v1/collectors/heartbeat",
            headers={"Authorization": f"Bearer {token_a}"},
            json={
                "collector_id": "col-dev001.local",
                "hostname": "dev001-mbp.local",
                "developer_identifier": "dev001@acme.dev",
                "collector_version": __version__,
                "os_platform": "darwin/arm64",
                "deployment_mode": "local",
                "status": "healthy",
                "pending_events": 0,
                "pending_bytes": 0,
                "max_buffer_bytes": 536_870_912,
                "dropped_events": 0,
                "rejected_events": 0,
            },
        )
        assert resp1.status_code == 200
        body1 = resp1.json()
        assert body1["status"] == "ok"
        assert body1["collector_id"] == "col-dev001.local"
        assert body1["recommended_heartbeat_interval_sec"] == 60
        assert "server_time" in body1

        # Second heartbeat updates state without duplicating registration audit log
        resp2 = await client.post(
            "/v1/collectors/heartbeat",
            headers={"Authorization": f"Bearer {token_a}"},
            json={
                "collector_id": "col-dev001.local",
                "hostname": "dev001-mbp.local",
                "developer_identifier": "dev001@acme.dev",
                "collector_version": __version__,
                "os_platform": "darwin/arm64",
                "deployment_mode": "local",
                "status": "recovering",
                "pending_events": 15,
                "pending_bytes": 65_536,
                "max_buffer_bytes": 536_870_912,
                "dropped_events": 0,
                "rejected_events": 0,
                "oldest_pending_event_at": (datetime.now(UTC) - timedelta(minutes=3)).isoformat(),
            },
        )
        assert resp2.status_code == 200

        # Invalid collector_id rejected
        bad = await client.post(
            "/v1/collectors/heartbeat",
            headers={"Authorization": f"Bearer {token_a}"},
            json={"collector_id": "../bad/id"},
        )
        assert bad.status_code == 422

        # Org B registers same collector_id under org B without colliding with org A
        resp_b = await client.post(
            "/v1/collectors/heartbeat",
            headers={"Authorization": f"Bearer {token_b}"},
            json={
                "collector_id": "col-dev001.local",
                "hostname": "beta-gw-01",
                "deployment_mode": "gateway",
                "status": "healthy",
            },
        )
        assert resp_b.status_code == 200

    # Verify raw tokens were never stored in collectors or audit_logs
    serialized = json.dumps(list(pool.collectors.values()), default=str) + json.dumps(
        pool.audit_logs, default=str
    )
    assert token_a not in serialized
    assert token_b not in serialized
    assert pool.collectors[(org_a, "col-dev001.local")]["key_prefix"] == token_a[:14]
    assert pool.collectors[(org_a, "col-dev001.local")]["status"] == "recovering"
    assert pool.collectors[(org_b, "col-dev001.local")]["deployment_mode"] == "gateway"

    reg_logs_a = [e for e in pool.audit_logs if e["org_id"] == org_a and e["action"] == "collector.registered"]
    assert len(reg_logs_a) == 1
    assert reg_logs_a[0]["actor"] == "system (collector)"
    assert reg_logs_a[0]["category"] == "collector"
    assert reg_logs_a[0]["changes"]["key_prefix"] == {"from": None, "to": token_a[:14]}


@pytest.mark.asyncio
async def test_collector_health_stale_offline_and_completeness_statuses() -> None:
    pool = _InMemoryCollectorPool()
    repo = AnalyticsRepository(pool)  # type: ignore[arg-type]
    org_id = uuid4()

    # 0 collectors -> direct_only
    empty = await repo.get_collector_health(org_id, offline_threshold_minutes=10)
    assert empty["summary"] == {
        "registered": 0,
        "reported_drops": 0,
        "last_successful_delivery_at": None,
        "healthy": 0,
        "degraded": 0,
        "offline": 0,
        "pending_events": 0,
        "pending_bytes": 0,
        "dropped_events": 0,
        "rejected_events": 0,
        "oldest_pending_age_sec": None,
        "completeness_status": "direct_only",
    }
    assert empty["collectors"] == []
    assert empty["offline_threshold_minutes"] == 10

    now = datetime.now(UTC)

    def _put(cid: str, **overrides) -> None:
        base = {
            "org_id": org_id,
            "collector_id": cid,
            "hostname": f"{cid}.local",
            "developer_identifier": "dev@acme.dev",
            "collector_version": __version__,
            "os_platform": "darwin/arm64",
            "deployment_mode": "local",
            "status": "healthy",
            "pending_events": 0,
            "pending_bytes": 0,
            "max_buffer_bytes": 1000,
            "dropped_events": 0,
            "rejected_events": 0,
            "oldest_pending_event_at": None,
            "last_successful_delivery_at": now - timedelta(seconds=10),
            "last_heartbeat_at": now - timedelta(seconds=30),
            "first_seen_at": now - timedelta(days=1),
            "key_prefix": "mt_live_test01",
        }
        base.update(overrides)
        pool.collectors[(org_id, cid)] = base

    # 1 healthy -> complete
    _put("c1")
    res_complete = await repo.get_collector_health(org_id, offline_threshold_minutes=10)
    assert res_complete["summary"]["completeness_status"] == "complete"
    assert res_complete["summary"]["healthy"] == 1

    # Add recovering with pending events -> backfilling
    _put(
        "c2",
        status="recovering",
        pending_events=25,
        pending_bytes=250,
        oldest_pending_event_at=now - timedelta(minutes=5),
    )
    res_backfill = await repo.get_collector_health(org_id, offline_threshold_minutes=10)
    assert res_backfill["summary"]["completeness_status"] == "backfilling"
    assert res_backfill["summary"]["degraded"] == 1
    assert res_backfill["summary"]["pending_events"] == 25
    c2_entry = next(c for c in res_backfill["collectors"] if c["collector_id"] == "c2")
    assert c2_entry["buffer_utilization_pct"] == 25.0
    assert c2_entry["oldest_pending_age_sec"] is not None
    assert c2_entry["oldest_pending_age_sec"] >= 295

    # Stale heartbeat on healthy collector -> effective_status="offline" & degraded completeness
    _put("c3", status="healthy", last_heartbeat_at=now - timedelta(minutes=15))
    res_stale = await repo.get_collector_health(org_id, offline_threshold_minutes=10)
    c3_entry = next(c for c in res_stale["collectors"] if c["collector_id"] == "c3")
    assert c3_entry["status"] == "healthy"
    assert c3_entry["heartbeat_stale"] is True
    assert c3_entry["effective_status"] == "offline"
    assert res_stale["summary"]["offline"] == 1
    assert res_stale["summary"]["completeness_status"] == "degraded"

    # auth_error without offline -> degraded
    pool.collectors.pop((org_id, "c3"))
    _put("c4", status="auth_error")
    res_auth = await repo.get_collector_health(org_id, offline_threshold_minutes=10)
    assert res_auth["summary"]["completeness_status"] == "degraded"

    # dropped_events > 0 -> data_loss (takes priority over degraded/backfilling)
    _put("c5", status="degraded", dropped_events=3)
    res_loss = await repo.get_collector_health(org_id, offline_threshold_minutes=10)
    assert res_loss["summary"]["dropped_events"] == 3
    assert res_loss["summary"]["completeness_status"] == "data_loss"


@pytest.mark.asyncio
async def test_delete_collector_endpoint_and_provider_overview(monkeypatch) -> None:
    pool = _InMemoryCollectorPool()
    org_id, demo_id, other_org = uuid4(), uuid4(), uuid4()
    now = datetime.now(UTC)
    pool.collectors[(org_id, "col-1")] = {
        "org_id": org_id,
        "collector_id": "col-1",
        "hostname": "mbp-01.local",
        "developer_identifier": "dev@acme.dev",
        "collector_version": __version__,
        "os_platform": "darwin/arm64",
        "deployment_mode": "local",
        "status": "healthy",
        "pending_events": 0,
        "pending_bytes": 0,
        "max_buffer_bytes": 536_870_912,
        "dropped_events": 0,
        "rejected_events": 0,
        "oldest_pending_event_at": None,
        "last_successful_delivery_at": now,
        "last_heartbeat_at": now,
        "first_seen_at": now,
        "key_prefix": "mt_live_demo01",
    }
    pool.collectors[(other_org, "col-other")] = {
        **pool.collectors[(org_id, "col-1")],
        "org_id": other_org,
        "collector_id": "col-other",
    }

    app = _build_test_app(pool, default_org_id=org_id, demo_org_id=demo_id)
    monkeypatch.setattr(settings, "auth_mode", "none")

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        # Provider overview embeds collector_health
        overview = await client.get("/api/v1/providers/overview")
        assert overview.status_code == 200
        overview_data = overview.json()
        assert overview_data["collector_health"]["summary"]["registered"] == 1
        assert overview_data["collector_health"]["summary"]["completeness_status"] == "complete"
        assert [c["collector_id"] for c in overview_data["collector_health"]["collectors"]] == ["col-1"]

        # Cannot delete another org's collector
        missing = await client.delete("/api/v1/collectors/col-other")
        assert missing.status_code == 404

        # Demo workspace is read-only
        demo_del = await client.delete(
            "/api/v1/collectors/col-1",
            headers={"X-Metis-Workspace": "demo"},
        )
        assert demo_del.status_code == 403

        # Delete existing collector records audit log
        ok = await client.delete("/api/v1/collectors/col-1")
        assert ok.status_code == 200
        assert ok.json() == {"deleted": True, "collector_id": "col-1"}
        assert (org_id, "col-1") not in pool.collectors
        assert (other_org, "col-other") in pool.collectors

        # Second delete returns 404
        gone = await client.delete("/api/v1/collectors/col-1")
        assert gone.status_code == 404

    removed_logs = [e for e in pool.audit_logs if e["action"] == "collector.removed"]
    assert len(removed_logs) == 1
    assert removed_logs[0]["category"] == "collector"
    assert removed_logs[0]["entity_id"] == "col-1"
    assert removed_logs[0]["changes"] == {
        "hostname": {"from": "mbp-01.local", "to": None},
        "deployment_mode": {"from": "local", "to": None},
    }


@pytest.mark.asyncio
async def test_ingest_org_rate_limit_and_replay_priority_throttling(monkeypatch) -> None:
    pool = _InMemoryCollectorPool()
    org_id = uuid4()
    key_1 = "mt_live_" + "one" * 6
    key_2 = "mt_live_" + "two" * 6
    tokens = {
        key_1: ResolvedKey(uuid4(), org_id, "Core", 0.0),
        key_2: ResolvedKey(uuid4(), org_id, "Core", 0.0),
    }

    # 1. Per-org replay rate limit throttles replay while live telemetry continues
    monkeypatch.setattr(settings, "ingest_org_rate_limit_per_min", 10)
    monkeypatch.setattr(settings, "ingest_org_replay_rate_limit_per_min", 2)
    monkeypatch.setattr(settings, "ingest_max_concurrent_requests", 8)
    monkeypatch.setattr(settings, "ingest_replay_concurrency_reserve", 2)

    app = _build_test_app(pool, tokens=tokens, default_org_id=org_id)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        replay_headers = {
            "Authorization": f"Bearer {key_1}",
            "Content-Type": "application/json",
            "X-Metis-Traffic-Class": "replay",
        }
        live_headers = {
            "Authorization": f"Bearer {key_2}",
            "Content-Type": "application/json",
            "X-Metis-Traffic-Class": "live",
        }
        assert (await client.post("/v1/logs", content=b"{}", headers=replay_headers)).status_code == 200
        assert (await client.post("/v1/logs", content=b"{}", headers=replay_headers)).status_code == 200

        throttled = await client.post("/v1/logs", content=b"{}", headers=replay_headers)
        assert throttled.status_code == 429
        assert throttled.headers.get("retry-after") == "15"
        assert "live telemetry prioritized" in throttled.json()["detail"]

        # Live traffic for the same workspace still succeeds
        assert (await client.post("/v1/logs", content=b"{}", headers=live_headers)).status_code == 200

    # Even an exhausted shared key must retain capacity for live exports.
    monkeypatch.setattr(settings, "ingest_key_rate_limit_per_min", 4)
    monkeypatch.setattr(settings, "ingest_org_replay_rate_limit_per_min", 100)
    limited = _build_test_app(pool, tokens=tokens, default_org_id=org_id)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=limited), base_url="http://localhost") as client:
        for expected in (200, 200, 200, 429, 429):
            assert (await client.post("/v1/logs", content=b"{}", headers=replay_headers)).status_code == expected
        assert (await client.post("/v1/logs", content=b"{}", headers=live_headers)).status_code == 200

    # 2. Per-org overall rate limit enforces across different keys in the same org
    monkeypatch.setattr(settings, "ingest_org_rate_limit_per_min", 2)
    app_org = _build_test_app(pool, tokens=tokens, default_org_id=org_id)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_org), base_url="http://localhost") as client:
        assert (await client.post("/v1/logs", content=b"{}", headers={"Authorization": f"Bearer {key_1}", "Content-Type": "application/json"})).status_code == 200
        assert (await client.post("/v1/logs", content=b"{}", headers={"Authorization": f"Bearer {key_2}", "Content-Type": "application/json"})).status_code == 200
        org_limited = await client.post("/v1/logs", content=b"{}", headers={"Authorization": f"Bearer {key_1}", "Content-Type": "application/json"})
        assert org_limited.status_code == 429

    # 3. Replay concurrency reserve rejects replay when in_flight leaves <= reserve slots,
    # while live requests can still enter the reserved slots.
    monkeypatch.setattr(settings, "ingest_org_rate_limit_per_min", 100)
    monkeypatch.setattr(settings, "ingest_org_replay_rate_limit_per_min", 100)
    monkeypatch.setattr(settings, "ingest_max_concurrent_requests", 4)
    monkeypatch.setattr(settings, "ingest_replay_concurrency_reserve", 2)

    entered = asyncio.Event()
    release = asyncio.Event()

    class _BlockingCache:
        def __init__(self) -> None:
            self.calls = 0

        async def resolve(self, raw_token: str) -> ResolvedKey | None:
            return tokens.get(raw_token)

    class _SlowWorker(_FakeWorker):
        def enqueue_many(self, _items) -> bool:
            return True

    app_conc = _build_test_app(pool, tokens=tokens, default_org_id=org_id)
    app_conc.state.key_cache = _BlockingCache()
    app_conc.state.ingest_worker = _SlowWorker()

    @app_conc.post("/v1/slow-test")
    async def _slow_test():
        return {"ok": True}

    # Use ingest_router's /v1/agent-config with a patched control_connection or hold /v1/logs via admission.in_flight
    # Hold 2 slots in-flight to reach available_slots == 2 <= reserve (2)
    from metis.ingest.router import _IngestAdmission

    admission = _IngestAdmission()
    app_conc.state.ingest_admission = admission
    await admission.concurrent.acquire()
    await admission.concurrent.acquire()
    admission.in_flight = 2
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_conc), base_url="http://localhost") as client:
            replay_res = await client.post(
                "/v1/logs",
                content=b"{}",
                headers={
                    "Authorization": f"Bearer {key_1}",
                    "Content-Type": "application/json",
                    "X-Metis-Traffic-Class": "replay",
                },
            )
            assert replay_res.status_code == 429
            assert replay_res.headers.get("retry-after") == "5"
            assert "Replay throttled" in replay_res.json()["detail"]

            live_res = await client.post(
                "/v1/logs",
                content=b"{}",
                headers={
                    "Authorization": f"Bearer {key_2}",
                    "Content-Type": "application/json",
                    "X-Metis-Traffic-Class": "live",
                },
            )
            assert live_res.status_code == 200
            assert admission.in_flight == 2
    finally:
        admission.in_flight = 0
        admission.concurrent.release()
        admission.concurrent.release()
        entered.set()
        release.set()


def test_platform_telemetry_route_groups_and_ps1_cache_control() -> None:
    assert classify_route_group("/v1/collectors/heartbeat") == "collector_heartbeat"
    assert classify_route_group("/setup/install-collector.ps1") == "installer"


@pytest.mark.asyncio
async def test_ps1_installer_security_headers_include_no_store(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deployment_mode", "local")
    monkeypatch.setattr(settings, "public_url", "http://localhost:8000")
    app = FastAPI()
    app.add_middleware(DashboardSecurityMiddleware)
    app.include_router(installer_router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000") as client:
        resp = await client.get("/setup/install-collector.ps1")
        assert resp.status_code == 200
        assert resp.headers["Cache-Control"] == "no-store"
        assert resp.headers["X-Metis-Installer-Version"] == __version__


@pytest.mark.asyncio
async def test_demo_collector_seeding_is_idempotent_and_healthy_breakdown() -> None:
    pool = _InMemoryCollectorPool()
    demo_org = uuid4()
    await _seed_demo_collectors(pool, demo_org)
    await _seed_demo_collectors(pool, demo_org)  # idempotent
    await _seed_demo_audit_logs(pool, demo_org)

    repo = AnalyticsRepository(pool)  # type: ignore[arg-type]
    health = await repo.get_collector_health(demo_org)
    assert health["summary"]["registered"] == 12
    assert health["summary"]["healthy"] == 9
    assert health["summary"]["degraded"] == 2  # 1 recovering + 1 degraded
    assert health["summary"]["offline"] == 1
    assert health["summary"]["dropped_events"] == 0
    assert health["summary"]["completeness_status"] == "degraded"

    collector_audits = [e for e in pool.audit_logs if e["category"] == "collector"]
    assert len(collector_audits) == 1
    assert collector_audits[0]["action"] == "collector.registered"


@pytest.mark.skipif(not os.getenv("METIS_TEST_DATABASE_URL"), reason="Requires disposable PostgreSQL")
async def test_collectors_table_migration_and_rls_isolation(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deployment_mode", "shared")
    server_url = os.environ["METIS_TEST_DATABASE_URL"]
    suffix = uuid4().hex
    database = f"metis_collectors_{suffix}"
    edge_login = f"edge_{suffix}"
    database_url = urlsplit(server_url)._replace(path=f"/{database}").geturl()

    with psycopg.connect(server_url, autocommit=True) as catalog:
        catalog.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        try:
            run_alembic_migrations(database_url)
            password = secrets.token_hex(24)
            catalog.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(edge_login), sql.Literal(password)
                )
            )
            catalog.execute(
                sql.SQL("GRANT {} TO {}").format(
                    sql.Identifier(EDGE_RUNTIME_ROLE), sql.Identifier(edge_login)
                )
            )
            parsed = urlsplit(database_url)
            host = parsed.netloc.rsplit("@", 1)[-1]
            edge_url = parsed._replace(netloc=f"{edge_login}:{password}@{host}").geturl()

            async with asyncpg.create_pool(edge_url, min_size=1, max_size=2) as pool:
                async with control_connection(pool, transaction=True) as conn:
                    org_a = await conn.fetchval(
                        "INSERT INTO organizations (name, slug) VALUES ('Org A', 'org-a') RETURNING id"
                    )
                    org_b = await conn.fetchval(
                        "INSERT INTO organizations (name, slug) VALUES ('Org B', 'org-b') RETURNING id"
                    )

                # Fail-closed without tenant_id
                async with pool.acquire() as conn:
                    assert await conn.fetchval("SELECT COUNT(*) FROM collectors") == 0

                async with tenant_connection(pool, org_a, transaction=True) as conn:
                    await conn.execute(
                        "INSERT INTO collectors (org_id, collector_id, hostname) VALUES ($1, 'c-a', 'host-a')",
                        org_a,
                    )
                async with tenant_connection(pool, org_b, transaction=True) as conn:
                    await conn.execute(
                        "INSERT INTO collectors (org_id, collector_id, hostname) VALUES ($1, 'c-b', 'host-b')",
                        org_b,
                    )

                async with tenant_connection(pool, org_a, transaction=True) as conn:
                    for count in (2, 2, 5):
                        await conn.execute(
                            "UPDATE collectors SET dropped_events=$1 WHERE org_id=$2", count, org_a
                        )
                async with tenant_connection(pool, org_b, transaction=True) as conn:
                    assert await conn.fetchval("SELECT COUNT(*) FROM collector_losses") == 0
                repo = AnalyticsRepository(pool)
                now = datetime.now(UTC)
                earlier = await repo.get_collector_health(
                    org_a, window=(now - timedelta(days=3), now - timedelta(days=2))
                )
                assert earlier["summary"]["reported_drops"] == 0
                assert earlier["summary"]["dropped_events"] == 5
                assert earlier["summary"]["completeness_status"] == "complete"
                health_a = await repo.get_collector_health(org_a)
                assert health_a["summary"]["reported_drops"] == 5
                assert health_a["summary"]["completeness_status"] == "data_loss"
                assert [c["collector_id"] for c in health_a["collectors"]] == ["c-a"]
                assert await repo.delete_collector(org_a, "c-b") is None
                assert await repo.delete_collector(org_a, "c-a") is not None
        finally:
            catalog.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(database)))
            catalog.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(edge_login)))
