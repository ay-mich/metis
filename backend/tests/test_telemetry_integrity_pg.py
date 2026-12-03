from __future__ import annotations

import asyncio
import csv
import io
import os
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4
from zipfile import ZipFile

import asyncpg
import httpx
import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql
from starlette.requests import Request

from metis.analytics.repository import AnalyticsRepository
from metis.auth import (
    IngestKeyCache,
    create_dashboard_session,
    create_user_dashboard_session,
    resolve_dashboard_role,
    revoke_dashboard_session,
)
from metis.config import settings
from metis.db import (
    PartitionManager,
    bootstrap_default_org,
    bootstrap_demo_org,
    hash_api_key,
)
from metis.demo import seed_demo_data
from metis.ingest.worker import IngestWorker
from metis.main import app
from metis.models import (
    ActivityMetric,
    ApiEvent,
    GenAiMetricPoint,
    SchemaObservation,
    ToolEvent,
)

DATABASE_URL = os.environ.get("METIS_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="Set METIS_TEST_DATABASE_URL for PostgreSQL tests")


@pytest.fixture
async def pg(monkeypatch):
    schema = f"test_{uuid4().hex}"
    with psycopg.connect(DATABASE_URL, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        monkeypatch.setenv("DATABASE_URL", DATABASE_URL)
        monkeypatch.setenv("PGOPTIONS", f"-c search_path={schema} -c timezone=America/Los_Angeles")
        config = Config("alembic.ini")
        try:
            command.upgrade(config, "0007_app_settings")
            with psycopg.connect(DATABASE_URL) as legacy:
                org = legacy.execute("""
                    INSERT INTO organizations (name, slug, app_settings)
                    VALUES ('Reporting test', 'reporting-test', '{"week_starts_on":"sunday"}')
                    RETURNING id
                """).fetchone()[0]
                legacy.execute("""
                    INSERT INTO api_events
                        (org_id, occurred_at, session_id, user_identifier, model, event_type, cost_usd)
                    VALUES (%s, '2026-10-04 00:01:00+00', 'old-1', 'legacy', 'legacy-model', 'api_request', 1.5),
                           (%s, '2026-10-04 00:02:00+00', 'old-2', 'legacy', 'legacy-model', 'api_request', 0)
                """, (org, org))
                legacy.execute("""
                    INSERT INTO daily_user_stats (org_id, day, user_identifier, model, request_count, cost_usd)
                    VALUES (%s, '2026-10-04', 'legacy', 'legacy-model', 2, 1.5)
                """, (org,))
            command.upgrade(config, "head")
            async with asyncpg.create_pool(
                DATABASE_URL, min_size=1, max_size=4,
                server_settings={"search_path": schema, "timezone": "America/Los_Angeles"},
            ) as pool:
                yield pool, org
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def _request(org, timestamp, *, event_id=None, model="unmatched-model", cost=None):
    return ApiEvent(
        org_id=org, occurred_at=timestamp, session_id="test-session",
        user_identifier="test-developer", account_uuid=None, team_name="Core",
        agent_type="claude_code", client_surface="cli", client_version=None, model=model,
        event_type="api_request", input_tokens=1_000, output_tokens=0, cache_read_tokens=0,
        cache_creation_tokens=0, cost_usd=cost, duration_ms=150, event_id=event_id,
    )


async def test_partition_retention_skips_tables_from_other_schemas(pg):
    pool, org = pg
    other_schema = f"test_other_{uuid4().hex}"
    async with pool.acquire() as conn:
        await conn.execute("CREATE TABLE api_events_2000_01 (marker int)")
        await conn.execute(f"CREATE SCHEMA {other_schema}")
        try:
            await conn.execute(f"""
                CREATE TABLE {other_schema}.api_events (day date) PARTITION BY RANGE (day);
                CREATE TABLE {other_schema}.api_events_2000_01 PARTITION OF {other_schema}.api_events
                    FOR VALUES FROM ('2000-01-01') TO ('2000-02-01');
            """)
            await conn.execute(
                """
                INSERT INTO dashboard_sessions (org_id, token_hash, role, credential_generation, expires_at)
                VALUES ($1, repeat('0', 64), 'admin', repeat('1', 64), NOW() - INTERVAL '1 hour')
                """,
                org,
            )
            await PartitionManager(pool).drop_expired_partitions()
            assert await conn.fetchval("SELECT to_regclass('api_events_2000_01') IS NOT NULL")
            assert await conn.fetchval("SELECT count(*) FROM dashboard_sessions") == 0
        finally:
            await conn.execute(f"DROP SCHEMA {other_schema} CASCADE")


async def test_upgrade_rollups_and_utc_windows(pg):
    pool, org = pg
    repo = AnalyticsRepository(pool)
    worker = IngestWorker(pool)
    report_day = date(2026, 10, 4)
    start = datetime(2026, 10, 4, tzinfo=UTC)

    # Today in UTC is still Saturday in the PostgreSQL session timezone.
    replay = _request(org, start, event_id=b"a" * 32, cost=Decimal(0))
    estimated = _request(org, start + timedelta(minutes=1), model="claude-sonnet-4")
    unavailable = _request(org, start + timedelta(minutes=2))
    outside = _request(org, start + timedelta(days=1), cost=Decimal(3))
    await asyncio.gather(worker.flush_batch([replay, replay]), worker.flush_batch([replay]))
    await worker.flush_batch([estimated, unavailable, outside])

    spend = await repo.get_spend_and_tokens(org, start_date=report_day, end_date=report_day)
    assert spend["summary"]["cost_coverage"] == {
        "reported": 1, "estimated": 1, "historical": 1, "subscription": 0, "unavailable": 2,
    }
    assert spend["summary"]["total_requests"] == 5
    assert spend["summary"]["total_cost_usd"] > 1.5
    assert spend["insights"]["forecast"] == []
    assert spend["daily"][0]["day"] == "2026-10-04"

    adoption = await repo.get_weekly_adoption(org, start_date=report_day, end_date=report_day)
    assert adoption["weekly"][0]["week_start"] == "2026-10-04"
    assert adoption["weekly"][0]["requests"] == 5
    await pool.execute("UPDATE organizations SET app_settings = '{}' WHERE id = $1", org)
    adoption = await repo.get_weekly_adoption(org, start_date=report_day, end_date=report_day)
    assert adoption["weekly"][0]["week_start"] == "2026-09-28"

    seats = await repo.get_seat_utilization(org, start_date=report_day, end_date=report_day)
    assert seats["seats"][0]["requests"] == 3
    detail = await repo.get_user_detail(org, "test-developer", start_date=report_day, end_date=report_day)
    assert detail["summary"]["total_requests"] == detail["daily"][0]["requests"] == 3
    assert detail["summary"]["cost_coverage"]["unavailable"] == 1
    events = await repo.get_user_events(org, "test-developer", start_date=report_day, end_date=report_day)
    assert sorted(event["cost_source"] for event in events["events"]) == [
        "estimated", "reported", "unavailable",
    ]


async def test_workspace_pricing_is_scoped_and_backfill_keeps_provenance(pg):
    pool, org = pg
    other = await pool.fetchval("INSERT INTO organizations (name, slug) VALUES ('Other', 'other') RETURNING id")
    repo, worker = AnalyticsRepository(pool), IngestWorker(pool)
    t = datetime(2026, 10, 5, tzinfo=UTC)
    model = "gpt-6.2-example"
    reported = _request(org, t + timedelta(minutes=1), model=model, cost=Decimal("0.004"))
    reported.session_id = "reported"
    await worker.flush_batch([_request(org, t, model=model), reported, _request(other, t, model=model)])
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL ROLE metis_edge_runtime")
        await conn.execute("SELECT set_config('metis.tenant_id', $1, true)", str(org))
        for name, mode, rate in ((model, "per_token", "3"), ("test-small", "per_token", "1")):
            await repo.upsert_model_pricing(
                org, "claude_code", name, connection=conn,
                input_per_1m=Decimal(rate), output_per_1m=Decimal(rate),
                cache_write_per_1m=Decimal(0), cache_read_per_1m=Decimal(0),
                billing_mode=mode, replacement_model="test-small" if name == model else None,
            )
        assert await conn.fetchval("SELECT COUNT(*) FROM workspace_model_pricing WHERE org_id = $1", other) == 0
        changes = await repo.recalculate_historical_costs(org, connection=conn)
        assert changes == {"events_updated": 1, "daily_rows_updated": 1}
        assert await repo.recalculate_historical_costs(org, connection=conn) == {
            "events_updated": 0, "daily_rows_updated": 0,
        }
    # Live estimation sees the new rule immediately and still keeps the other workspace isolated.
    future = _request(org, t + timedelta(minutes=2), model=model)
    future.session_id = "future"
    await worker.flush_batch([future])
    span = {"start_date": t.date(), "end_date": t.date()}
    spend = (await repo.get_spend_and_tokens(org, **span))["summary"]
    assert spend["cost_coverage"]["reported"] == 1
    assert spend["cost_coverage"]["estimated"] == 2
    assert spend["total_cost_usd"] == 0.010
    assert (await repo.get_spend_and_tokens(other, **span))["summary"]["cost_coverage"]["unavailable"] == 1
    opportunity = (await repo.get_deep_insights(org, section="spend", **span))["right_sizing"]["summary"]
    assert opportunity["comparable_short_sessions"] == 3
    assert opportunity["estimated_monthly_savings_usd"] == 0.21

    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL ROLE metis_edge_runtime")
        await conn.execute("SELECT set_config('metis.tenant_id', $1, true)", str(org))
        await repo.upsert_model_pricing(
            org, "claude_code", model, connection=conn, billing_mode="subscription",
            input_per_1m=Decimal(0), output_per_1m=Decimal(0),
            cache_write_per_1m=Decimal(0), cache_read_per_1m=Decimal(0), replacement_model=None,
        )
        assert await repo.recalculate_historical_costs(org, connection=conn) == {
            "events_updated": 2, "daily_rows_updated": 1,
        }
    spend = (await repo.get_spend_and_tokens(org, **span))["summary"]
    assert spend["cost_coverage"]["subscription"] == 2
    assert spend["cost_coverage"]["reported"] == 1
    assert spend["total_cost_usd"] == 0.004
    async with pool.acquire() as conn, conn.transaction():
        await repo.delete_model_pricing(org, "claude_code", model, connection=conn)
        await repo.recalculate_historical_costs(org, connection=conn)
    assert (await repo.get_spend_and_tokens(org, **span))["summary"]["cost_coverage"]["unavailable"] == 2
    assert await pool.fetchval("SELECT cost_usd FROM api_events WHERE org_id = $1 AND user_identifier = 'legacy' AND cost_usd > 0", org) == Decimal("1.5")


async def test_exporter_histograms_and_counters_use_deltas_and_existing_filters(pg):
    pool, org = pg
    other = await pool.fetchval("INSERT INTO organizations (name, slug) VALUES ('Other', 'other') RETURNING id")
    worker = IngestWorker(pool)
    repo = AnalyticsRepository(pool)
    start = datetime(2026, 10, 6, tzinfo=UTC)
    baseline = start - timedelta(hours=2)

    def point(at, total, bucket_counts, identifier, org_id=org, team="Core"):
        is_latency = bool(bucket_counts)
        return GenAiMetricPoint(
            org_id, at, start - timedelta(days=1), b"h" * 32 if is_latency else b"u" * 32,
            "gemini_cli", team, "test", "latency_inference" if is_latency else "input_tokens",
            "gen_ai.client.inference.duration" if is_latency else "gen_ai.client.inference.usage.input_tokens",
            True, total, (100.0, 300.0) if is_latency else (), bucket_counts, identifier,
        )

    points = [
        point(baseline, 1000, (10, 0, 0), b"a" * 32),
        point(start + timedelta(hours=1), 1900, (13, 3, 0), b"b" * 32),
        point(start + timedelta(hours=2), 2300, (14, 4, 0), b"c" * 32),
        point(baseline, 1_000_000, (), b"d" * 32),
        point(start + timedelta(hours=1), 1_000_300, (), b"e" * 32),
        point(start + timedelta(hours=2), 1_000_450, (), b"f" * 32),
        point(start + timedelta(hours=2), 900, (0, 0, 3), b"g" * 32, org_id=other),
    ]
    await worker.flush_batch(points)
    await worker.flush_batch(points)
    flt = {"start_date": start.date(), "end_date": start.date(), "team": "Core", "agent": "gemini_cli"}
    reliability = await repo.get_deep_insights(org, section="reliability", **flt)
    assert reliability["exporter_latency"][0]["samples"] == 8
    assert reliability["exporter_latency"][0]["p50_upper_ms"] == 100
    assert reliability["exporter_latency"][0]["p95_upper_ms"] == 300
    assert reliability["latency_reliability"]["summary"]["timed_requests"] == 0
    spend = await repo.get_deep_insights(org, section="spend", **flt)
    assert spend["exporter_tokens"][0]["total"] == 450
    assert (await repo.get_spend_and_tokens(org, **flt))["summary"]["total_tokens"] == 0
    assert (await repo.get_deep_insights(org, section="spend", **{**flt, "team": "Other"}))["exporter_tokens"] == []


async def test_new_exporter_reports_keep_overlap_and_tenant_scope(pg):
    pool, org = pg
    other = await pool.fetchval("INSERT INTO organizations (name, slug) VALUES ('Other', 'other') RETURNING id")
    worker, repo = IngestWorker(pool), AnalyticsRepository(pool)
    start = datetime(2026, 10, 6, tzinfo=UTC)
    before = start - timedelta(hours=1)
    during = start + timedelta(hours=1)

    def point(at, n, agent, metric, source, total, buckets=(), *, org_id=org, cumulative=False):
        return GenAiMetricPoint(
            org_id, at, start - timedelta(days=1), metric.encode().ljust(32, b"\0"), agent, "Core", "unknown",
            metric, source, cumulative, total, (2.0, 6.0) if buckets else (), buckets, bytes([n]) * 32,
        )

    pr = ("github_copilot", "opened_prs", "copilot_chat.pull_request.count")
    calls = ("github_copilot", "agent_tool_calls", "gen_ai.invoke_agent.tool_calls")
    points = [
        point(before, 1, *pr, 9, cumulative=True),
        point(during, 2, *pr, 12, cumulative=True),
        point(before, 3, *calls, 50, (5, 9, 1), cumulative=True),
        point(during, 4, *calls, 58, (6, 10, 1), cumulative=True),
        point(during, 5, "codex", "estimated_turn_cost_usd", "codex.turn.cost_microusd", 0.125),
        point(during, 6, "codex", "tool_calls", "codex.tool.call", 5),
        point(during, 7, "github_copilot", "mcp_connections", "github.copilot.mcp.server.connection.count", 2),
        point(during, 8, "opencode", "latency_session", "opencode.session.duration", 12, (0, 0, 1)),
        point(during, 9, *pr, 99, org_id=other),
    ]
    await worker.flush_batch(points)
    await worker.flush_batch(points)
    flt = {"start_date": start.date(), "end_date": start.date(), "team": "Core"}
    spend = await repo.get_deep_insights(org, section="spend", **flt)
    assert [(r["metric_name"], r["total"]) for r in spend["exporter_cost"]] == [("estimated_turn_cost_usd", 0.125)]
    assert spend["exporter_tokens"] == []
    assert (await repo.get_spend_and_tokens(org, **flt))["summary"]["total_cost_usd"] == 0
    reliability = await repo.get_deep_insights(org, section="reliability", **flt)
    row = reliability["exporter_reliability_activity"][0]
    assert (row["samples"], row["total"], row["p50_upper_ms"]) == (2, 8, None)
    productivity = await repo.get_deep_insights(org, section="productivity", **flt)
    assert {r["metric_name"]: r["total"] for r in productivity["exporter_productivity"]} == {
        "opened_prs": 3, "latency_session": 12,
    }
    assert productivity["productivity"]["summary"]["prs"] == 0
    mcp = await repo.get_deep_insights(org, section="mcp", **flt, agent="github_copilot")
    assert {r["metric_name"]: r["total"] for r in mcp["exporter_mcp"]} == {"mcp_connections": 2}
    assert mcp["mcp"]["summary"]["total_tool_calls"] == 0
    assert (await repo.get_deep_insights(org, section="mcp", **{**flt, "team": "Other"}))["exporter_mcp"] == []


async def test_retained_otlp_metrics_reach_provider_views_and_exports(pg, monkeypatch):
    pool, org = pg
    other_org = await pool.fetchval("INSERT INTO organizations (name, slug) VALUES ('Other', 'other') RETURNING id")
    repo, worker = AnalyticsRepository(pool), IngestWorker(pool)
    at = datetime(2026, 11, 27, 12, tzinfo=UTC)
    rows = (
        ("spend-exporter-tokens", "codex", "input_tokens", "codex.turn.token_usage", 450, (), ()),
        ("spend-exporter-cost", "codex", "estimated_turn_cost_usd", "codex.turn.cost_microusd", 0.125, (), ()),
        ("reliability-exporter-latency", "codex", "latency_first_token", "codex.turn.ttft.duration_ms", 10, (20,), (1, 0)),
        ("reliability-exporter-activity", "gemini_cli", "gauge_tool_queue", "gemini_cli.tool.queue.depth", 0, (), (1,)),
        ("mcp-exporter-counts", "codex", "mcp_calls", "codex.mcp.call", 8, (), ()),
        ("mcp-exporter-timing", "codex", "latency_mcp_call", "codex.mcp.call.duration_ms", 10, (20,), (1, 0)),
        ("productivity-exporter-metrics", "github_copilot", "copilot_actions_apply", "copilot_chat.user.action.count", 4, (), ()),
    )
    await worker.flush_batch([
        GenAiMetricPoint(org, at, at - timedelta(hours=1), bytes([i]) * 32, agent, "Core", "unknown", metric,
                         source, False, total, bounds, buckets, bytes([i]) * 32)
        for i, (_, agent, metric, source, total, bounds, buckets) in enumerate(rows, 1)
    ] + [
        ToolEvent(org, at, "test-session", "test-developer", None, "Core", "cli", f"ExampleTool{i}",
                  None, True, 30, "codex")
        for i in range(31)
    ])
    await worker.flush_schema_observations([
        SchemaObservation(org, "metrics", "codex.mcp.call", status="captured", agent_type="codex"),
        SchemaObservation(other_org, "metrics", "codex.turn.token_usage", status="captured", agent_type="codex"),
        SchemaObservation(org, "metrics", "historical-unsafe-name", agent_type="unknown"),
    ])
    monkeypatch.setattr(settings, "deployment_mode", "local")
    monkeypatch.setattr(settings, "auth_mode", "none")
    monkeypatch.setattr(app.state, "analytics_repo", repo, raising=False)
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    monkeypatch.setattr(app.state, "default_org_id", org, raising=False)
    bounds = dict.fromkeys(("start_date", "end_date"), at.date().isoformat())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        provider = await client.get("/api/v1/providers/codex")
        assert provider.status_code == 200, provider.text
        assert provider.json()["exporter"]["instruments"] == 5
        assert [(r["item_name"], r["observations"]) for r in provider.json()["schema_observations"]] == [
            ("codex.mcp.call", 1),
        ]
        overview = await client.get("/api/v1/providers/overview")
        assert overview.status_code == 200, overview.text
        payload = overview.json()
        codex = next(row for row in payload["providers"] if row["id"] == "codex")
        for field in ("schema_observations", "signals", "exporter"):
            assert codex[field] == provider.json()[field]
        assert payload["unattributed_observations"][0]["item_name"] == "other"
        assert {"name": "gemini_cli.tool.queue.depth", "provider": "gemini_cli"} in payload["metrics"]
        assert "historical-unsafe-name" not in overview.text
        response = await client.post("/api/v1/exports", json={
            **bounds, "team": "Core", "sections": ["spend", "reliability", "mcp", "productivity"],
        })
        assert response.status_code == 200, response.text
        with ZipFile(io.BytesIO(response.content)) as bundle:
            for name, _, metric, source, total, _, _ in rows:
                exported = list(csv.DictReader(io.StringIO(bundle.read(f"{name}.csv").decode("utf-8-sig"))))
                assert [(r["metric_name"], r["source_metric"], float(r["total"])) for r in exported] == [
                    (metric, source, total),
                ]
            hotspots = list(csv.DictReader(io.StringIO(bundle.read("tool-hotspots.csv").decode("utf-8-sig"))))
            assert len(hotspots) == 31


async def test_demo_seed_and_removal_are_scoped_to_reserved_workspace(pg):
    pool, live = pg
    worker, repo = IngestWorker(pool), AnalyticsRepository(pool)
    with pytest.raises(ValueError, match="reserved demo workspace"):
        await seed_demo_data(pool, worker, repo, live, num_seats=1, days=1)
    demo = await bootstrap_demo_org(pool)
    assert demo != live and demo == await bootstrap_demo_org(pool)
    await seed_demo_data(pool, worker, repo, demo, num_seats=1, days=1, dormant_ratio=0)
    async with pool.acquire() as conn:
        prefix = await conn.fetchval("SELECT key_prefix FROM ingest_keys WHERE org_id=$1 AND revoked_at IS NULL LIMIT 1", demo)
        assert prefix is not None
        assert await conn.fetchval("SELECT count(*) FROM genai_metric_points WHERE org_id=$1", demo) > 0
        assert await conn.fetchval("SELECT count(*) FROM ingest_key_daily_stats WHERE org_id=$1", demo) > 0
        assert await IngestKeyCache(pool).resolve(f"{prefix}_synthetic_demo_token_{demo}") is None
        await conn.execute("DELETE FROM organizations WHERE id=$1 AND slug='demo' AND plan_tier='demo'", demo)
        for table in ("seats", "api_events", "genai_metric_points", "ingest_keys", "ingest_key_daily_stats"):
            assert await conn.fetchval(f"SELECT count(*) FROM {table} WHERE org_id=$1", demo) == 0
        assert await conn.fetchval("SELECT count(*) FROM api_events WHERE org_id=$1", live) == 2


async def test_workspace_owner_can_delete_only_their_workspace_and_leave_an_audit_record(pg, monkeypatch):
    pool, default = pg
    org = await pool.fetchval("INSERT INTO organizations (name, slug) VALUES ('Delete me', 'delete-me') RETURNING id")
    other = await pool.fetchval("INSERT INTO organizations (name, slug) VALUES ('Other', 'other') RETURNING id")
    demo = await bootstrap_demo_org(pool)
    owner = await pool.fetchval("INSERT INTO users (email) VALUES ('owner@example.test') RETURNING id")
    admin = await pool.fetchval("INSERT INTO users (email) VALUES ('admin@example.test') RETURNING id")
    await pool.executemany("INSERT INTO org_memberships (org_id, user_id, role) VALUES ($1, $2, $3)", [
        (org, owner, "owner"), (default, owner, "owner"), (org, admin, "admin"),
    ])
    await IngestWorker(pool).flush_batch([_request(org, datetime.now(UTC))])
    raw_key = "mt_live_disposable_workspace_key"
    await pool.execute("INSERT INTO ingest_keys (org_id, name, key_prefix, key_hash) VALUES ($1, $2, $3, $4)",
                       org, "Delete test", "mt_live_disposable", hash_api_key(raw_key))
    await pool.execute("""
        INSERT INTO org_subscriptions (org_id, plan, status, stripe_subscription_id)
        VALUES ($1, 'pro', 'trialing', 'sub_disposable')
    """, org)

    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "auth_mode", "oidc")
    monkeypatch.setattr(settings, "public_url", "https://metis.example.test")
    monkeypatch.setattr(settings, "session_secret", "disposable-test-session-secret")
    session_app = SimpleNamespace(state=SimpleNamespace(pool=pool, default_org_id=default))
    session_request = Request({"type": "http", "headers": [], "app": session_app})
    owner_session = await create_user_dashboard_session(session_request, owner)
    admin_session = await create_user_dashboard_session(session_request, admin)

    schema = await pool.fetchval("SELECT current_schema()")
    async with pool.acquire() as conn:
        await conn.execute(f'GRANT USAGE ON SCHEMA "{schema}" TO metis_edge_runtime')

    class EdgePool:
        @asynccontextmanager
        async def acquire(self):
            async with pool.acquire() as conn:
                await conn.execute("SET ROLE metis_edge_runtime")
                try:
                    yield conn
                finally:
                    await conn.execute("RESET ROLE")

    edge_pool = EdgePool()
    key_cache = IngestKeyCache(edge_pool)
    monkeypatch.setattr(app.state, "pool", edge_pool, raising=False)
    monkeypatch.setattr(app.state, "key_cache", key_cache, raising=False)
    monkeypatch.setattr(app.state, "default_org_id", default, raising=False)
    monkeypatch.setattr(app.state, "demo_org_id", demo, raising=False)
    assert await key_cache.resolve(raw_key) is not None
    headers = {"X-Metis-Workspace": "delete-me", "X-Metis-CSRF": "1"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=settings.public_url) as client:
        client.cookies.set("metis_session", admin_session)
        listed = await client.get("/api/v1/workspaces")
        assert [(row["id"], row["can_delete"]) for row in listed.json()["workspaces"]] == [(str(org), False)]
        assert (await client.delete(f"/api/v1/workspaces/{org}", headers=headers)).status_code == 403
        client.cookies.set("metis_session", owner_session)
        listed = await client.get("/api/v1/workspaces")
        assert {row["id"]: row["can_delete"] for row in listed.json()["workspaces"]} == {str(org): True, str(default): False}
        assert (await client.delete(f"/api/v1/workspaces/{other}", headers=headers)).status_code == 403
        assert (await client.delete(f"/api/v1/workspaces/{default}", headers=headers)).status_code == 400
        assert (await client.delete(f"/api/v1/workspaces/{demo}", headers=headers)).status_code == 400
        assert (await client.delete(f"/api/v1/workspaces/{org}", headers=headers)).status_code == 409
        await pool.execute("UPDATE org_subscriptions SET status='canceled' WHERE org_id=$1", org)
        deleted = await client.delete(f"/api/v1/workspaces/{org}", headers=headers)
        assert deleted.status_code == 200, deleted.text
        assert deleted.json() == {"deleted": True, "id": str(org), "slug": "delete-me"}
        remaining = await client.get("/api/v1/workspaces", headers=headers)
        assert [row["id"] for row in remaining.json()["workspaces"]] == [str(default)]

    assert await key_cache.resolve(raw_key) is None
    assert await pool.fetchval("SELECT count(*) FROM api_events WHERE org_id=$1", org) == 0
    assert await pool.fetchval("SELECT count(*) FROM api_events WHERE org_id=$1", default) == 2
    assert await pool.fetchval("SELECT actor_user_id FROM workspace_deletion_audit WHERE org_id=$1", org) == owner


async def test_session_coverage_retention_and_recovery_use_observed_denominators(pg):
    pool, org = pg
    repo, worker = AnalyticsRepository(pool), IngestWorker(pool)
    at = datetime(2026, 10, 5, 12, tzinfo=UTC)
    first = _request(org, at, model="sample-a")
    first.duration_ms = 0
    first.client_version = "test-v1"
    first.cache_creation_tokens = 1000
    second = _request(org, at + timedelta(minutes=1), model="sample-b")
    second.client_version = "test-v1"
    second.cache_read_tokens = 2000
    other = _request(org, at + timedelta(days=20))
    other.user_identifier = "new-developer"
    await worker.flush_batch([
        first, second, other, _request(org, at + timedelta(days=8)), _request(org, at + timedelta(days=22)),
        ToolEvent(org, at, "session-a", "test-developer", None, "Core", "cli", "Read", None, False, 40),
        ToolEvent(org, at + timedelta(seconds=30), "session-a", "test-developer", None, "Core", "cli",
                  "Read", "accept", None, 0),
        ToolEvent(org, at + timedelta(seconds=40), "session-a", "test-developer", None, "Core", "cli",
                  "Read", None, True, 20),
        ToolEvent(org, at + timedelta(minutes=1), "session-b", "test-developer", None, "Core", "cli",
                  "Read", None, False, 45),
        ToolEvent(org, at + timedelta(minutes=2), "session-b", "test-developer", None, "Core", "cli",
                  "Read", None, True, 25, "codex"),
    ])
    flt = {"start_date": at.date(), "end_date": (at + timedelta(days=27)).date(), "team": "Core", "agent": "claude_code"}
    report = await repo.get_deep_insights(org, **flt)
    assert report["session_depth"]["summary"]["multi_model_sessions"] == 1
    assert report["session_depth"]["summary"]["model_observed_sessions"] == 2
    assert sum(row["retained_week_two"] for row in report["adoption_retention"]) == 1
    assert sum(row["eligible_week_four"] for row in report["adoption_retention"]) == 1
    assert sum(row["retained_week_four"] for row in report["adoption_retention"]) == 1
    coverage = report["telemetry_coverage"][0]
    assert (coverage["requests"], coverage["with_usage"], coverage["with_duration"], coverage["with_version"]) == (5, 5, 4, 2)
    assert (coverage["tool_events"], coverage["with_outcome"]) == (4, 3)
    assert next(r for r in report["client_versions"] if r["client_version"] == "test-v1")["p95_ms"] == 150
    read = report["tool_hotspots"][0]
    assert (read["eligible_failures"], read["followups"], read["followed_by_success"]) == (2, 1, 1)
    assert read["median_recovery_seconds"] == 40
    cache = await repo.get_cache_efficiency(org, **flt)
    assert cache["summary"]["net_cache_savings_usd"] is None
    phases = {row["phase"]: row for row in cache["session_phases"]}
    assert phases["first"]["cache_reads"] == 0 and phases["later"]["cache_reads"] == 2000
    async with pool.acquire() as conn, conn.transaction():
        for model in (first.model, second.model):
            await repo.upsert_model_pricing(
                org, "claude_code", model, connection=conn, billing_mode="per_token",
                input_per_1m=Decimal(5), output_per_1m=Decimal(1), cache_write_per_1m=Decimal(8),
                cache_read_per_1m=Decimal(1), replacement_model=None,
            )
    assert (await repo.get_cache_efficiency(org, **flt))["summary"]["net_cache_savings_usd"] == 0.005


async def test_daily_reliability_tracks_scoped_utc_requests_and_errors(pg):
    pool, org = pg
    repo, worker = AnalyticsRepository(pool), IngestWorker(pool)
    at = datetime(2026, 10, 5, 23, 58, tzinfo=UTC)
    no_timing = _request(org, at + timedelta(minutes=1))
    no_timing.duration_ms = 0
    error = _request(org, at + timedelta(minutes=3))
    error.event_type = "api_error"
    error.status_code = 429
    other_agent = _request(org, at)
    other_agent.agent_type = "codex"
    other_team = _request(org, at)
    other_team.user_identifier = "other-team-user"
    other_team.team_name = "Platform"
    other_org = await pool.fetchval("INSERT INTO organizations (name, slug) VALUES ('Other', 'other') RETURNING id")
    await worker.flush_batch([
        _request(org, at), no_timing, error, other_agent, other_team, _request(other_org, at),
        _request(org, at + timedelta(days=2)),
    ])
    filters = {"start_date": at.date(), "end_date": error.occurred_at.date(), "agent": "claude_code"}
    result = await repo.get_deep_insights(org, section="reliability", team="Core", **filters)
    reliability = result["latency_reliability"]
    assert (reliability["summary"]["total_requests"], reliability["summary"]["total_errors"]) == (2, 1)
    assert reliability["daily"] == [
        {"day": "2026-10-05", "requests": 2, "timed_requests": 1, "errors": 0,
         "rate_limit_errors": 0, "p50_ms": 150, "p95_ms": 150},
        {"day": "2026-10-06", "requests": 0, "timed_requests": 0, "errors": 1,
         "rate_limit_errors": 1, "p50_ms": None, "p95_ms": None},
    ]
    empty = await repo.get_deep_insights(org, section="reliability", team="Missing", **filters)
    assert empty["latency_reliability"]["daily"] == []


async def test_workspace_calendar_keeps_midnight_events_in_charts_tables_and_exports(pg, monkeypatch):
    pool, org = pg
    repo, worker = AnalyticsRepository(pool), IngestWorker(pool)
    report_day = date(2026, 12, 1)
    midnight = datetime(2026, 11, 30, 13, tzinfo=UTC)
    previous = _request(org, midnight - timedelta(seconds=1), cost=Decimal(10))
    current = _request(org, midnight, cost=Decimal(2))
    current.cache_read_tokens = 500
    current.client_version = "test-v1"
    future = _request(org, midnight + timedelta(days=1), cost=Decimal(100))
    error = _request(org, midnight + timedelta(seconds=1))
    error.event_type = "api_error"
    error.client_version = "test-v1"
    await worker.flush_batch([
        previous, current, future, error,
        ToolEvent(org, midnight, "test-session", "test-developer", None, "Core", "cli", "Read", None, True, 30),
        ActivityMetric(org, midnight, "test-session", "test-developer", None, "Core", "cli", "loc_added", 12),
        ActivityMetric(org, midnight, "test-session", "test-developer", None, "Core", "cli", "active_time_sec", 300),
    ])
    await pool.execute("""UPDATE organizations SET app_settings = '{"timezone":"Australia/Sydney"}' WHERE id = $1""", org)
    monkeypatch.setattr(settings, "deployment_mode", "local")
    monkeypatch.setattr(settings, "auth_mode", "none")
    monkeypatch.setattr(app.state, "analytics_repo", repo, raising=False)
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    monkeypatch.setattr(app.state, "default_org_id", org, raising=False)
    iso = report_day.isoformat()
    bounds = {"start_date": iso, "end_date": iso}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        async def get(path, **extra):
            response = await client.get(f"/api/v1/{path}", params={**bounds, **extra})
            assert response.status_code == 200, response.text
            return response.json()

        spend = await get("spend", team="Core", agent="claude_code")
        assert spend["summary"]["total_requests"] == 1
        assert [(r["day"], r["cost_usd"]) for r in spend["daily"]] == [(iso, 2)]
        assert (await get("spend", team="Missing"))["summary"]["total_requests"] == 0
        cache = await get("cache")
        assert [(r["day"], r["cache_read_tokens"]) for r in cache["daily"]] == [(iso, 500)]
        adoption = await get("adoption", interval="day")
        assert [(r["period_start"], r["requests"], r["errors"]) for r in adoption["periods"]] == [(iso, 1, 1)]
        seats = await get("seats")
        assert seats["seats"][0]["requests"] == 1
        detail = await get("users/test-developer")
        assert [(r["day"], r["requests"], r["active_hours"]) for r in detail["daily"]] == [(iso, 1, 0.08)]
        assert (await get("users/test-developer/events"))["total"] == 3
        reliability = await get("deep-insights", section="reliability")
        assert [(r["day"], r["requests"], r["errors"]) for r in reliability["latency_reliability"]["daily"]] == [(iso, 1, 1)]
        productivity = await get("deep-insights", section="productivity")
        assert productivity["productivity"]["daily"][0]["day"] == iso
        assert productivity["productivity"]["tool_activity"][0]["day"] == iso
        assert (await get("deep-insights", section="adoption"))["heatmap"]["cells"][0]["hour"] == 0
        for path in ("tools/Read", "models/unmatched-model", "clients/claude_code/test-v1"):
            assert (await get(path))["daily"][0]["day"] == iso
        response = await client.post("/api/v1/exports", json={"sections": ["spend", "reliability", "adoption"], **bounds})
        assert response.status_code == 200, response.text
        with ZipFile(io.BytesIO(response.content)) as bundle:
            for name in ("spend-daily.csv", "reliability-daily.csv"):
                rows = list(csv.DictReader(io.StringIO(bundle.read(name).decode("utf-8-sig"))))
                assert [r["day"] for r in rows] == [iso]
            version = next(csv.DictReader(io.StringIO(bundle.read("client-versions.csv").decode("utf-8-sig"))))
            assert version["last_seen_at"] == "2026-12-01T00:00:00+11:00"

    platform = await repo.get_platform_health(org, start_date=report_day, end_date=report_day, timezone="Australia/Sydney")
    assert [r["day"] for r in platform["daily"]] == [iso]

    # A partially retained UTC rollup keeps the missing event on its stored day.
    await pool.execute("DELETE FROM api_events WHERE org_id = $1 AND occurred_at = $2", org, previous.occurred_at)
    partial = await repo.get_spend_and_tokens(
        org, start_date=report_day - timedelta(days=1), end_date=report_day, timezone="Australia/Sydney",
    )
    assert [(r["day"], r["cost_usd"]) for r in partial["daily"]] == [("2026-11-30", 10), (iso, 2)]
    assert partial["summary"]["total_requests"] == 2
    utc = await repo.get_spend_and_tokens(org, start_date=report_day, end_date=report_day)
    assert [(r["day"], r["cost_usd"]) for r in utc["daily"]] == [(iso, 100)]


async def test_provider_report_imports_are_idempotent_audited_and_tenant_scoped(pg, monkeypatch):
    pool, org = pg
    repo = AnalyticsRepository(pool)
    other = await pool.fetchval("INSERT INTO organizations (name, slug) VALUES ('Other', 'other') RETURNING id")
    monkeypatch.setattr(settings, "deployment_mode", "local")
    monkeypatch.setattr(settings, "auth_mode", "none")
    monkeypatch.setattr(app.state, "analytics_repo", repo, raising=False)
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    monkeypatch.setattr(app.state, "default_org_id", org, raising=False)
    monkeypatch.setattr(app.state, "demo_org_id", other, raising=False)
    billing = [{"day": "2026-10-05", "source": "openrouter", "unit": "USD", "amount": "0.123456"},
               {"day": "2026-10-05", "source": "copilot_billing", "unit": "credits", "measure": "consumed", "amount": 3}]
    adoption = [{"day": "2026-10-05", "source": "copilot_usage", "measure": "active_users", "amount": 4}]
    delivery = [
        {"kind": "pull_request", "reference": "private-org/repo#1", "agent_type": "github_copilot",
         "occurred_at": "2026-10-05T02:00:00Z", "reviewed_at": "2026-10-05T04:00:00Z",
         "merged_at": "2026-10-05T05:00:00Z", "first_ci_passed": True},
        {"kind": "deployment", "reference": "private-org/deploy#2", "occurred_at": "2026-10-05T06:00:00Z",
         "failed": True, "recovered_at": "2026-10-05T07:00:00Z", "rework": False},
    ]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        for name, rows in (("billing", billing), ("adoption", adoption), ("delivery", delivery)):
            response = await client.post(f"/api/v1/report-import/{name}", json=rows)
            assert response.status_code == 200, response.text
            assert response.json() == {"processed": len(rows), "changed": len(rows)}
            duplicate = await client.post(f"/api/v1/report-import/{name}", json=rows)
            assert duplicate.json()["changed"] == 0
        malformed = await client.post("/api/v1/report-import/billing", json=[{**billing[0], "prompt": "private"}])
        assert malformed.status_code == 422 and "private" not in malformed.text
        demo = await client.post("/api/v1/report-import/billing", json=billing, headers={"X-Metis-Workspace": "demo"})
        assert demo.status_code == 403

    flt = {"start_date": date(2026, 10, 5), "end_date": date(2026, 10, 5)}
    result = await repo.get_deep_insights(org, **flt)
    assert {row["unit"]: row["amount"] for row in result["imported_billing"]} == {"USD": 0.123456, "credits": 3}
    assert result["imported_adoption"][0]["amount"] == 4
    delivery_by_agent = {row["agent_type"]: row for row in result["delivery_outcomes"]}
    assert delivery_by_agent["github_copilot"]["merged"] == 1
    assert delivery_by_agent["github_copilot"]["median_review_seconds"] == 7200
    assert delivery_by_agent[""]["median_recovery_seconds"] == 3600
    assert "private-org" not in repr(result)
    assert (await repo.get_deep_insights(org, section="spend", team="Core", **flt))["imported_billing"] == []
    assert (await repo.get_deep_insights(other, section="productivity", **flt))["delivery_outcomes"] == []
    audits = await pool.fetchval("SELECT COUNT(*) FROM audit_logs WHERE org_id=$1 AND action='report.imported'", org)
    assert audits == 3


async def test_reprice_leaves_partially_retained_day_consistent(pg):
    pool, org = pg
    repo, worker = AnalyticsRepository(pool), IngestWorker(pool)
    t = datetime(2026, 10, 5, tzinfo=UTC)
    model = "test-partial-history"
    missing = _request(org, t, model=model)
    kept = _request(org, t + timedelta(minutes=1), model=model)
    complete = _request(org, t + timedelta(days=1), model=model)
    await worker.flush_batch([missing, kept, complete])
    await pool.execute("DELETE FROM api_events WHERE org_id=$1 AND occurred_at=$2", org, t)
    async with pool.acquire() as conn, conn.transaction():
        await repo.upsert_model_pricing(
            org, "claude_code", model, connection=conn, billing_mode="per_token",
            input_per_1m=Decimal(5), output_per_1m=Decimal(1), cache_write_per_1m=Decimal(0),
            cache_read_per_1m=Decimal(0), replacement_model=None,
        )
        changes = await repo.recalculate_historical_costs(org, connection=conn)
    assert changes == {"events_updated": 1, "daily_rows_updated": 1}
    costs = await pool.fetch(
        "SELECT cost_source, cost_usd FROM api_events WHERE org_id=$1 AND model=$2 ORDER BY occurred_at",
        org, model,
    )
    assert [tuple(r) for r in costs] == [("unavailable", Decimal(0)), ("estimated", Decimal("0.005"))]
    spend = await repo.get_spend_and_tokens(org, start_date=t.date(), end_date=complete.occurred_at.date())
    assert [row["cost_usd"] for row in spend["daily"]] == [0, 0.005]
    assert spend["daily"][0]["cost_coverage"]["unavailable"] == 2


async def test_cache_upside_uses_the_rate_for_each_model_even_with_no_observed_reads(pg):
    pool, org = pg
    repo, worker = AnalyticsRepository(pool), IngestWorker(pool)
    t = datetime(2026, 10, 5, tzinfo=UTC)
    warm = _request(org, t, model="test-warm")
    warm.input_tokens, warm.cache_read_tokens = 100, 900
    cold = _request(org, t + timedelta(minutes=1), model="test-cold")
    cold.input_tokens = 1_000_000
    await worker.flush_batch([warm, cold])
    flt = {"start_date": t.date(), "end_date": t.date(), "team": "Core", "agent": "claude_code"}

    async def rate(model, input_price, cache_read_price):
        async with pool.acquire() as conn, conn.transaction():
            await repo.upsert_model_pricing(
                org, "claude_code", model, connection=conn, billing_mode="per_token",
                input_per_1m=Decimal(input_price), output_per_1m=Decimal(1), cache_write_per_1m=Decimal(0),
                cache_read_per_1m=Decimal(cache_read_price), replacement_model=None,
            )

    await rate(warm.model, 2, 1)
    cache = await repo.get_cache_efficiency(org, **flt)
    assert cache["summary"]["priced_cache_reads"] == 900
    assert cache["by_user"][0]["cache_upside_usd"] is None
    assert not cache["insights"]["metrics"]["potential_extra_savings_available"]

    await rate(cold.model, 10, 1)
    cache = await repo.get_cache_efficiency(org, **flt)
    assert cache["by_user"][0]["cache_upside_usd"] == 6.3
    assert cache["insights"]["metrics"]["potential_extra_savings_usd"] == 6.3
    assert cache["insights"]["metrics"]["potential_extra_savings_available"]

    other = _request(org, t + timedelta(minutes=2), model=cold.model)
    other.user_identifier = "other-developer"
    other.input_tokens = other.cache_read_tokens = 500_000
    await worker.flush_batch([other])
    cache = await repo.get_cache_efficiency(org, user_limit=1, **flt)
    assert [row["cache_upside_usd"] for row in cache["by_user"]] == [6.3]
    assert cache["insights"]["metrics"]["potential_extra_savings_usd"] == 8.1


async def test_adoption_and_developer_share_measured_and_estimated_time(pg):
    pool, org = pg
    worker, repo = IngestWorker(pool), AnalyticsRepository(pool)
    start = datetime(2026, 10, 7, tzinfo=UTC)
    measured = ActivityMetric(
        org, start, "test-session", "test-developer", None, "Core", "cli",
        "active_time_sec", 3600, "claude_code",
    )
    other = _request(org, start)
    other.agent_type = "codex"
    extra = _request(org, start + timedelta(minutes=5))
    extra.agent_type = "codex"
    await worker.flush_batch([_request(org, start), measured, other, extra])
    flt = {"start_date": start.date(), "end_date": start.date()}
    detail = await repo.get_user_detail(org, "test-developer", **flt)
    adoption = await repo.get_weekly_adoption(org, interval="day", **flt)
    assert detail["summary"]["active_time_source"] == adoption["periods"][0]["active_time_source"] == "mixed"
    assert round(detail["summary"]["active_hours"], 1) == adoption["periods"][0]["active_hours"] == 1.1


async def test_constraints_and_duplicate_claim_rollback(pg):
    pool, org = pg
    worker = IngestWorker(pool)
    timestamp = datetime(2026, 10, 4, tzinfo=UTC)
    event = _request(org, timestamp, event_id=b"b" * 32, cost=Decimal(0))
    event.input_tokens = -1
    with pytest.raises(asyncpg.CheckViolationError):
        await worker.flush_batch([event])
    event.input_tokens = 3
    await worker.flush_batch([event])
    assert await pool.fetchval("SELECT COUNT(*) FROM ingest_event_identities WHERE org_id = $1", org) == 1
    org2 = await pool.fetchval(
        "INSERT INTO organizations (name, slug) VALUES ('Other', 'other') RETURNING id"
    )
    await worker.flush_batch([_request(org2, timestamp, event_id=event.event_id, cost=Decimal(0))])
    assert await pool.fetchval("SELECT COUNT(*) FROM ingest_event_identities") == 2
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await worker.flush_batch([_request(uuid4(), timestamp, cost=Decimal(0))])
    assert await pool.fetchval("SELECT COUNT(*) FROM api_events WHERE input_tokens = 3") == 1
    assert await pool.fetchval("SELECT COUNT(*) FROM daily_user_stats WHERE user_identifier = 'test-developer'") == 2


async def test_bootstrap_persists_only_supplied_key_hash(pg, monkeypatch, caplog):
    pool, _ = pg
    monkeypatch.setattr("metis.config.settings.initial_ingest_key", "")
    org = await bootstrap_default_org(pool)
    assert await pool.fetchval("SELECT COUNT(*) FROM ingest_keys WHERE org_id = $1", org) == 0
    key = "mt_" + "live_" + "0123456789abcdefghijklmnopqrstuv"
    monkeypatch.setattr("metis.config.settings.initial_ingest_key", key)
    assert await bootstrap_default_org(pool) == org
    row = await pool.fetchrow("SELECT key_hash, key_prefix, expires_at > now() AS unexpired FROM ingest_keys WHERE org_id = $1", org)
    assert row["key_hash"] != key and row["key_prefix"] == key[:14]
    assert row["unexpired"] is True
    assert key not in caplog.text
    audit = await pool.fetchrow("SELECT summary, changes FROM audit_logs WHERE org_id = $1", org)
    assert key[:14] in audit["summary"] and key not in audit["changes"]
    await PartitionManager(pool).ensure_partitions(reference=date(2026, 11, 1))


async def test_adoption_day_and_month_use_distinct_developers_and_filters(pg):
    pool, org = pg
    repo = AnalyticsRepository(pool)
    worker = IngestWorker(pool)
    start = datetime(2026, 10, 2, tzinfo=UTC)
    org2 = await pool.fetchval("INSERT INTO organizations (name, slug) VALUES ('Other', 'other') RETURNING id")
    await worker.flush_batch([
        _request(org, start),
        _request(org, start + timedelta(days=1)),
        _request(org2, start),
    ])
    filters = {
        "team": "Core", "agent": "claude_code",
        "start_date": date(2026, 10, 1), "end_date": date(2026, 10, 31),
    }
    daily = await repo.get_weekly_adoption(org, interval="day", **filters)
    assert [p["period_start"] for p in daily["periods"]] == ["2026-10-02", "2026-10-03"]
    assert [p["active_users"] for p in daily["periods"]] == [1, 1]

    monthly = await repo.get_weekly_adoption(org, interval="month", **filters)
    month = monthly["periods"][0]
    assert month["period_start"] == "2026-10-01"
    assert month["active_users"] == 1 and month["requests"] == 2 and month["is_complete"]
    empty = await repo.get_weekly_adoption(org, interval="month", **{**filters, "agent": "codex"})
    assert empty["periods"] == []
    partial = await repo.get_weekly_adoption(
        org, interval="month", **{**filters, "end_date": date(2026, 10, 3)}
    )
    assert partial["periods"][0]["is_complete"] is False


async def test_bulk_seat_edits_are_atomic_scoped_and_audited(pg):
    pool, org = pg
    repo = AnalyticsRepository(pool)
    worker = IngestWorker(pool)
    org2 = await pool.fetchval("INSERT INTO organizations (name, slug) VALUES ('Other', 'other') RETURNING id")
    timestamp = datetime(2026, 10, 4, tzinfo=UTC)
    second = _request(org, timestamp)
    second.user_identifier = "second-developer"
    await worker.flush_batch([_request(org, timestamp), second, _request(org2, timestamp)])
    identifiers = ["test-developer", "second-developer"]
    patch = {"team_name": "Platform", "monthly_seat_cost": Decimal("42.50"), "actor": "test"}

    assert await repo.update_developer_seats(org, [*identifiers, "unknown-record"], **patch) is None
    assert await pool.fetchval("SELECT COUNT(*) FROM seats WHERE team_name = 'Platform'") == 0
    assert await repo.update_developer_seats(org, identifiers, **patch) == 2
    assert await repo.update_developer_seats(org, identifiers, **patch) == 0
    rows = await pool.fetch(
        "SELECT team_name, monthly_seat_cost FROM seats WHERE org_id = $1 ORDER BY user_identifier", org
    )
    assert [(row["team_name"], row["monthly_seat_cost"]) for row in rows] == [("Platform", Decimal("42.50"))] * 2
    assert await pool.fetchval("SELECT team_name FROM seats WHERE org_id = $1", org2) == "Core"
    audit = await pool.fetch(
        "SELECT actor, changes FROM audit_logs WHERE org_id = $1 AND action = 'account.bulk_updated'", org
    )
    assert len(audit) == 1 and audit[0]["actor"] == "test"
    assert "second-developer" in audit[0]["changes"] and "monthly_seat_cost" in audit[0]["changes"]


async def test_dashboard_session_sql_is_scoped_revocable_and_expiring(pg, monkeypatch):
    from types import SimpleNamespace

    pool, org = pg
    other_org = await pool.fetchval(
        "INSERT INTO organizations (name, slug) VALUES ('Other', 'other') RETURNING id"
    )
    monkeypatch.setattr(settings, "auth_mode", "password")

    def request(deployment_org, cookie=None):
        headers = [(b"cookie", f"metis_session={cookie}".encode())] if cookie else []
        app = SimpleNamespace(state=SimpleNamespace(pool=pool, default_org_id=deployment_org))
        return Request({"type": "http", "app": app, "headers": headers})

    admin = await create_dashboard_session(request(org), "admin")
    viewer = await create_dashboard_session(request(org), "viewer")
    assert await resolve_dashboard_role(request(org, admin)) == "admin"
    assert await resolve_dashboard_role(request(org, viewer)) == "viewer"
    assert await resolve_dashboard_role(request(other_org, admin)) is None
    await revoke_dashboard_session(request(other_org, admin))
    assert await resolve_dashboard_role(request(org, admin)) == "admin"

    await revoke_dashboard_session(request(org, admin))
    assert await resolve_dashboard_role(request(org, admin)) is None
    assert await resolve_dashboard_role(request(org, viewer)) == "viewer"
    await pool.execute("UPDATE dashboard_sessions SET expires_at = now() WHERE org_id = $1", org)
    assert await resolve_dashboard_role(request(org, viewer)) is None
    await create_dashboard_session(request(org), "admin")
    assert await pool.fetchval("SELECT count(*) FROM dashboard_sessions WHERE org_id = $1", org) == 1


async def test_roster_import_rolls_back_if_audit_fails_and_audits_changes_only(pg, monkeypatch):
    pool, org = pg
    repo = AnalyticsRepository(pool)
    rows = [
        {"email": "member@example.test", "display_name": "Test Member", "team_name": "Example"},
        {"email": "Member@example.test", "team_name": "Changed", "monthly_seat_cost": 42.50},
    ]

    async def audit_fails(**_event):
        raise RuntimeError("audit write failed")

    with monkeypatch.context() as patch:
        patch.setattr(repo, "record_audit_log", audit_fails)
        with pytest.raises(RuntimeError, match="audit write failed"):
            await repo.import_roster(org, rows, actor="admin")
    assert await pool.fetchval("SELECT COUNT(*) FROM seats WHERE org_id = $1", org) == 0

    assert await repo.import_roster(org, rows, actor="admin") == 1
    assert await repo.import_roster(org, rows, actor="admin") == 0
    seat = await pool.fetchrow(
        "SELECT display_name, team_name, monthly_seat_cost FROM seats WHERE org_id = $1", org
    )
    assert tuple(seat) == ("Test Member", "Changed", Decimal("42.50"))
    assert await pool.fetchval(
        "SELECT COUNT(*) FROM audit_logs WHERE org_id = $1 AND action = 'account.imported'", org
    ) == 1
