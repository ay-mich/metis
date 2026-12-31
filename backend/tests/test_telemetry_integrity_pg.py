from __future__ import annotations

import asyncio
import csv
import hashlib
import hmac
import io
import json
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
from fastapi import FastAPI
from psycopg import sql
from starlette.requests import Request

from metis.analytics.repository import AnalyticsRepository
from metis.analytics.router import purge_content_captures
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
from metis.ingest.allowlist import REDACTED_CREDENTIAL_MARKER
from metis.ingest.otlp import parse_otlp_logs
from metis.ingest.stream import deserialize_batch, serialize_batch
from metis.ingest.worker import IngestWorker
from metis.main import app
from metis.models import (
    ActivityMetric,
    ApiEvent,
    ContentCapture,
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


async def test_capture_consent_locks_opt_out_and_rejects_previous_generations(pg):
    pool, org = pg
    generation = await pool.fetchval(
        "UPDATE organizations SET privacy_mode = 'full_capture' WHERE id = $1 RETURNING capture_generation", org,
    )
    assert generation == 1
    capture = ContentCapture(
        org_id=org, occurred_at=datetime.now(UTC), session_id="capture", user_identifier="test",
        team_name="Core", agent_type="claude_code", model="test", capture_type="prompt",
        prompt_text="ordinary\x00 text", capture_generation=generation,
    )

    async with pool.acquire() as writer, writer.transaction():
        await writer.execute("SET LOCAL ROLE metis_worker_runtime")
        policies = await writer.fetch("SELECT * FROM lock_capture_policies($1::uuid[])", [org])
        assert [(row["org_id"], row["capture_generation"]) for row in policies] == [(org, generation)]
        async with pool.acquire() as edge, edge.transaction():
            await edge.execute("SET LOCAL ROLE metis_edge_runtime")
            await edge.execute("SELECT set_config('metis.tenant_id', $1, true)", str(org))
            await edge.execute("SET LOCAL lock_timeout = '100ms'")
            with pytest.raises(asyncpg.LockNotAvailableError):
                await edge.execute("UPDATE organizations SET privacy_mode = 'privacy_first' WHERE id = $1", org)

    await pool.execute("UPDATE organizations SET privacy_mode = 'privacy_first' WHERE id = $1", org)
    current_generation = await pool.fetchval(
        "UPDATE organizations SET privacy_mode = 'full_capture' WHERE id = $1 RETURNING capture_generation", org,
    )
    assert current_generation == 3

    class WorkerPool:
        @asynccontextmanager
        async def acquire(self):
            async with pool.acquire() as conn, conn.transaction():
                await conn.execute("SET LOCAL ROLE metis_worker_runtime")
                yield conn

    worker = IngestWorker(WorkerPool())  # type: ignore[arg-type]
    await worker.flush_batch([capture])
    capture.capture_generation = None  # An unversioned record cannot enter a later opt-in.
    await worker.flush_batch([capture])
    assert await pool.fetchval("SELECT COUNT(*) FROM content_captures WHERE org_id = $1", org) == 0

    capture.capture_generation = current_generation
    await worker.flush_batch([capture])
    stored = await pool.fetchval("SELECT prompt_text FROM content_captures WHERE org_id = $1", org)
    assert stored == "ordinary text"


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

    def point(at, total, bucket_counts, identifier, org_id=org, team="Core", *, cumulative=True):
        is_latency = bool(bucket_counts)
        return GenAiMetricPoint(
            org_id, at, start - timedelta(days=1), b"h" * 32 if is_latency else b"u" * 32,
            "gemini_cli", team, "test", "latency_inference" if is_latency else "input_tokens",
            "gen_ai.client.inference.duration" if is_latency else "gen_ai.client.inference.usage.input_tokens",
            cumulative, total, (100.0, 300.0) if is_latency else (), bucket_counts, identifier,
        )

    points = [
        point(baseline, 1000, (10, 0, 0), b"a" * 32),
        point(start + timedelta(hours=1), 1900, (13, 3, 0), b"b" * 32),
        point(start + timedelta(hours=2), 2300, (14, 4, 0), b"c" * 32),
        point(baseline, 1_000_000, (), b"d" * 32),
        point(start + timedelta(hours=1), 1_000_300, (), b"e" * 32),
        point(start + timedelta(hours=2), 1_000_450, (), b"f" * 32),
        point(start + timedelta(hours=2), 900, (0, 0, 3), b"g" * 32, org_id=other),
        point(start + timedelta(hours=3), 30, (0, 2, 0), b"i" * 32, cumulative=False),
        point(start + timedelta(hours=4), 30, (0, 2, 0), b"j" * 32, cumulative=False),
        point(start + timedelta(hours=3), 15, (), b"k" * 32, cumulative=False),
        point(start + timedelta(hours=4), 15, (), b"l" * 32, cumulative=False),
    ]
    await worker.flush_batch(points)
    await worker.flush_batch(points)
    flt = {"start_date": start.date(), "end_date": start.date(), "team": "Core", "agent": "gemini_cli"}
    reliability = await repo.get_deep_insights(org, section="reliability", **flt)
    assert reliability["exporter_latency"][0]["samples"] == 12
    assert reliability["exporter_latency"][0]["total"] == 1360
    assert reliability["exporter_latency"][0]["p50_upper_ms"] == 300
    assert reliability["exporter_latency"][0]["p95_upper_ms"] == 300
    assert reliability["latency_reliability"]["summary"]["timed_requests"] == 0
    assert reliability["telemetry_coverage"][0]["exporter_metrics"] == 2
    assert reliability["telemetry_coverage"][0]["last_seen_at"] == start + timedelta(hours=4)

    overview = await repo.get_deep_insights(org, section="reliability_overview", **flt)
    exporter = await repo.get_deep_insights(org, section="reliability_exporter", **flt)
    assert set(overview) == {"days", "latency_reliability", "client_versions", "telemetry_coverage", "reliability_insights"}
    assert set(exporter) == {"days", "exporter_latency", "exporter_reliability_activity"}
    assert {**overview, **exporter} == reliability

    spend = await repo.get_deep_insights(org, section="spend", **flt)
    assert spend["exporter_tokens"][0]["total"] == 480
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


async def test_provider_coverage_separates_date_range_activity_from_retained_history(pg, monkeypatch):
    pool, org = pg
    other_org = await pool.fetchval("INSERT INTO organizations (name, slug) VALUES ('Other', 'other') RETURNING id")
    await pool.execute(
        """UPDATE organizations SET enabled_agents = '{}', app_settings = '{"timezone":"Australia/Sydney"}'
           WHERE id = $1""",
        org,
    )
    # Midnight Sydney time on 28 November is 13:00 UTC on the 27th.
    at = datetime(2026, 11, 27, 13, tzinfo=UTC)
    worker = IngestWorker(pool)
    await worker.flush_batch([
        ToolEvent(event_org, when, "test-session", "test-developer", None, "Core", "cli",
                  "ExampleTool", None, True, 30, agent)
        for event_org, when, agent in (
            (org, at - timedelta(seconds=1), "claude_code"),
            (org, at, "codex"),
            (org, at + timedelta(days=1), "codex"),
            (other_org, at, "opencode"),
        )
    ])
    monkeypatch.setattr(settings, "deployment_mode", "local")
    monkeypatch.setattr(settings, "auth_mode", "none")
    monkeypatch.setattr(app.state, "analytics_repo", AnalyticsRepository(pool), raising=False)
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    monkeypatch.setattr(app.state, "default_org_id", org, raising=False)

    bounds = dict.fromkeys(("start_date", "end_date"), "2026-11-28")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        overview = await client.get("/api/v1/providers/overview", params=bounds)
        assert overview.status_code == 200, overview.text
        by_id = {row["id"]: row for row in overview.json()["providers"]}
        assert by_id["claude_code"]["enabled"] is False
        assert datetime.fromisoformat(by_id["claude_code"]["last_seen_at"]) == at - timedelta(seconds=1)
        assert by_id["claude_code"]["last_seen_in_range_at"] is None
        assert by_id["opencode"]["last_seen_at"] is None

        codex = await client.get("/api/v1/providers/codex", params=bounds)
        assert codex.status_code == 200, codex.text
        assert codex.json()["stats"]["tool_calls"] == 1
        for payload in (codex.json(), by_id["codex"]):
            assert datetime.fromisoformat(payload["last_seen_in_range_at"]) == at
            assert datetime.fromisoformat(payload["last_seen_at"]) == at + timedelta(days=1)
        assert codex.json()["signals"] == by_id["codex"]["signals"]

        legacy = await client.get("/api/v1/providers/codex")
        assert legacy.status_code == 200, legacy.text
        assert legacy.json()["stats"]["tool_calls"] == 2

        invalid = await client.get("/api/v1/providers/overview", params={"end_date": "2026-11-28"})
        assert invalid.status_code == 422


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
    monkeypatch.setattr(settings, "metis_demo_mode", True)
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
        deleted = await client.delete(
            f"/api/v1/workspaces/{org}", headers={**headers, "X-Metis-Workspace": "demo"},
        )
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
        malformed_body = malformed.json()
        assert malformed_body["errors"][0]["row"] == 0
        assert malformed_body["errors"][0]["field"] == "prompt"
        demo = await client.post("/api/v1/report-import/billing", json=billing, headers={"X-Metis-Workspace": "demo"})
        assert demo.status_code == 403
        demo_delete = await client.delete("/api/v1/report-import/billing", headers={"X-Metis-Workspace": "demo"})
        assert demo_delete.status_code == 403
        summary = await client.get("/api/v1/report-import/billing")
        assert summary.status_code == 200
        assert summary.json()["total_rows"] == 2
        assert {b["source"]: b["agent_type"] for b in summary.json()["batches"]} == {
            "openrouter": "openrouter",
            "copilot_billing": "github_copilot",
        }

    flt = {"start_date": date(2026, 10, 5), "end_date": date(2026, 10, 5)}
    result = await repo.get_deep_insights(org, **flt)
    assert {row["unit"]: row["amount"] for row in result["imported_billing"]} == {"USD": 0.123456, "credits": 3}
    assert {row["source"]: row["agent_type"] for row in result["imported_billing"]} == {
        "openrouter": "openrouter",
        "copilot_billing": "github_copilot",
    }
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

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        deleted = await client.delete(
            "/api/v1/report-import/billing",
            params={"day": "2026-10-05", "source": "openrouter", "team_name": ""},
        )
        assert deleted.status_code == 200 and deleted.json() == {"deleted": 1}
        after = await client.get("/api/v1/report-import/billing")
        assert after.json()["total_rows"] == 1
    del_audits = await pool.fetchval("SELECT COUNT(*) FROM audit_logs WHERE org_id=$1 AND action='report.deleted'", org)
    assert del_audits == 1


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

    assert await repo.update_developer_seats(org, identifiers, is_licensed=False, actor="test") == 2
    assert await repo.update_developer_seats(org, identifiers, is_licensed=False, actor="test") == 0
    assert await pool.fetchval("SELECT COUNT(*) FROM seats WHERE org_id = $1 AND is_licensed = TRUE", org) == 0
    assert await pool.fetchval("SELECT is_licensed FROM seats WHERE org_id = $1", org2) is True
    assert await repo.update_developer_seats(org, identifiers, is_licensed=True, actor="test") == 2
    assert await pool.fetchval("SELECT COUNT(*) FROM seats WHERE org_id = $1 AND is_licensed = TRUE", org) == 2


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


async def test_worker_retains_indistinguishable_records_and_deduplicates_export_retries(pg):
    import json

    from metis.ingest.otlp import parse_otlp_logs, parse_otlp_metrics

    pool, org = pg
    timestamp = str(int(datetime.now(UTC).timestamp()) * 1_000_000_000)
    resource = {"attributes": [{"key": "service.name", "value": {"stringValue": "claude-code"}}]}
    user = {"key": "user.email", "value": {"stringValue": "duplicate-check@acme.test"}}
    record = {
        "timeUnixNano": timestamp,
        "attributes": [
            {"key": "event.name", "value": {"stringValue": "claude_code.api_request"}},
            {"key": "model", "value": {"stringValue": "claude-sonnet-4"}}, user,
        ],
    }
    point = {"timeUnixNano": timestamp, "asInt": "3", "attributes": [user]}
    logs = json.dumps({"resourceLogs": [
        {"resource": resource, "scopeLogs": [{"logRecords": [record, record]}]},
    ]}).encode()
    metrics = json.dumps({"resourceMetrics": [{"resource": resource, "scopeMetrics": [{"metrics": [{
        "name": "claude_code.session.count",
        "sum": {"aggregationTemporality": 1, "isMonotonic": True, "dataPoints": [point, point]},
    }]}]}]}).encode()
    worker = IngestWorker(pool)
    for _ in range(2):
        items = parse_otlp_logs(logs, "application/json", org)
        items.extend(parse_otlp_metrics(metrics, "application/json", org))
        assert len(items) == 4
        await worker.flush_batch(items)

    assert await pool.fetchval("""
        SELECT count(*) FROM api_events WHERE org_id = $1 AND user_identifier = 'duplicate-check@acme.test'
    """, org) == 2
    assert await pool.fetchval("""
        SELECT count(*) FROM activity_metrics WHERE org_id = $1 AND user_identifier = 'duplicate-check@acme.test'
    """, org) == 2
    stats = await pool.fetchrow("""
        SELECT SUM(request_count) AS requests, SUM(session_count) AS sessions
        FROM daily_user_stats WHERE org_id = $1 AND user_identifier = 'duplicate-check@acme.test'
    """, org)
    assert (stats["requests"], stats["sessions"]) == (2, 6)


async def test_capture_hygiene_counts_all_fields_and_remains_workspace_scoped(pg):
    from metis.ingest.allowlist import REDACTED_CREDENTIAL_MARKER

    pool, org = pg
    other_org = await pool.fetchval(
        "INSERT INTO organizations (name, slug) VALUES ('Other test', 'other-captures') RETURNING id"
    )
    await pool.execute(
        "UPDATE organizations SET privacy_mode = 'full_capture' WHERE id = ANY($1::uuid[])", [org, other_org],
    )
    stamp = datetime.now(UTC)
    synthetic = "AKIA" + "A" * 16

    def capture(org_id, session, **fields):
        return ContentCapture(
            org_id=org_id, occurred_at=stamp, session_id=session, user_identifier="capture-check",
            team_name="Core", agent_type="claude_code", model="test", capture_type="prompt",
            capture_generation=1, **fields,
        )

    await IngestWorker(pool).flush_batch([
        capture(org, "late-prompt", prompt_text="x" * 17000 + " " + synthetic),
        capture(org, "response", response_text=synthetic),
        capture(org, "tool", tool_arguments='{"password":"small synthetic credential"}'),
        capture(org, "clean", prompt_text="ordinary text"),
        capture(other_org, "other", response_text=synthetic),
    ])
    await pool.execute("""
        UPDATE content_captures SET has_sensitive_pattern = NULL
        WHERE org_id = $1 AND session_id = 'response'
    """, org)
    late = await pool.fetchrow("""
        SELECT prompt_text, has_sensitive_pattern FROM content_captures
        WHERE org_id = $1 AND session_id = 'late-prompt'
    """, org)
    assert late["has_sensitive_pattern"] is True
    assert synthetic not in late["prompt_text"] and REDACTED_CREDENTIAL_MARKER not in late["prompt_text"]
    report = await AnalyticsRepository(pool).get_content_captures(org)
    assert report["summary"]["total_captures"] == 4
    assert report["summary"]["sensitive_pattern_count"] == 3
    assert synthetic not in repr(report)
    assert "small synthetic credential" not in repr(report)


async def test_concurrent_worker_seat_enrollment_enforces_cap_and_audits_once(pg, monkeypatch):
    from metis.models import SeatPing

    pool, org = pg
    monkeypatch.setattr(settings, "billing_enabled", True)
    await pool.execute("""
        INSERT INTO org_subscriptions (org_id, plan, status, seat_limit)
        VALUES ($1, 'team', 'active', 1)
    """, org)
    early = datetime.now(UTC)
    late = early + timedelta(seconds=1)

    def ping(user, seen):
        return SeatPing(
            org_id=org, occurred_at=seen, user_identifier=user, account_uuid=None, team_name="Core",
        )

    await asyncio.gather(
        IngestWorker(pool).flush_batch([ping("shared-seat", late), ping("one-more", early)]),
        IngestWorker(pool).flush_batch([ping("shared-seat", early), ping("also-new", early)]),
    )
    assert await pool.fetchval("SELECT count(*) FROM seats WHERE org_id = $1 AND is_licensed", org) == 1
    shared = await pool.fetchrow("""
        SELECT first_seen_at, last_seen_at FROM seats WHERE org_id = $1 AND user_identifier = 'shared-seat'
    """, org)
    assert (shared["first_seen_at"], shared["last_seen_at"]) == (early, late)
    audits = await pool.fetch("""
        SELECT entity_id FROM audit_logs WHERE org_id = $1 AND action = 'account.discovered' ORDER BY entity_id
    """, org)
    assert [row["entity_id"] for row in audits] == ["also-new", "one-more", "shared-seat"]


async def test_ingest_pricing_locks_share_reads_and_exclude_changes(pg):
    from metis.pricing import lock_pricing_workspaces

    pool, org = pg
    async with pool.acquire() as first, first.transaction(), pool.acquire() as second, second.transaction():
        await lock_pricing_workspaces(first, [org], shared=True)
        await second.execute("SET LOCAL lock_timeout = '250ms'")
        await lock_pricing_workspaces(second, [org], shared=True)
        async with pool.acquire() as writer:
            can_write = await writer.fetchval("""
                SELECT pg_try_advisory_xact_lock(hashtextextended('metis.model_pricing:' || $1, 0))
            """, str(org))
            assert can_write is False
    async with pool.acquire() as writer, writer.transaction():
        await lock_pricing_workspaces(writer, [org])


async def test_structured_credentials_are_cleaned_before_broker_encoding_and_pg(pg):
    pool, org = pg
    generation = await pool.fetchval(
        "UPDATE organizations SET privacy_mode = 'full_capture' WHERE id = $1 RETURNING capture_generation", org,
    )
    fixture = "synthetic-placeholder-value"
    tool_args = {
        "arguments": json.dumps({"password": fixture, "query": "hello"}),
        "config": {"apiKey": fixture, "clientSecret": fixture},
        "headers": [["X-API-Key", fixture]],
    }
    attributes = [
        {"key": key, "value": {"stringValue": value}}
        for key, value in {"event.name": "claude_code.user_prompt", "tool_parameters": json.dumps(tool_args)}.items()
    ]
    record = {"timeUnixNano": str(int(datetime.now(UTC).timestamp()) * 10**9), "attributes": attributes}
    payload = json.dumps({"resourceLogs": [{"scopeLogs": [{"logRecords": [record]}]}]}).encode()
    [capture] = [x for x in parse_otlp_logs(payload, "application/json", org, capture_content=True)
                 if isinstance(x, ContentCapture)]
    capture.capture_generation = generation
    envelope = serialize_batch([capture], org_id=org)
    assert fixture.encode() not in envelope
    await IngestWorker(pool).flush_batch(deserialize_batch(envelope))
    stored = await pool.fetchrow(
        "SELECT tool_arguments, has_sensitive_pattern FROM content_captures WHERE org_id = $1", org,
    )
    fields = json.loads(stored["tool_arguments"])
    assert json.loads(fields["arguments"]) == {"password": REDACTED_CREDENTIAL_MARKER, "query": "hello"}
    assert fields["config"] == dict.fromkeys(("apiKey", "clientSecret"), REDACTED_CREDENTIAL_MARKER)
    assert fields["headers"] == [["X-API-Key", REDACTED_CREDENTIAL_MARKER]]
    assert stored["has_sensitive_pattern"] is True
    report = await AnalyticsRepository(pool).get_content_captures(org)
    assert fixture not in repr(report)
    assert report["summary"]["sensitive_pattern_count"] == 1


async def test_purge_invalidates_queued_captures_even_when_no_rows_exist(pg, monkeypatch):
    pool, org = pg
    monkeypatch.setattr(settings, "deployment_mode", "shared")
    other_org = await pool.fetchval(
        "INSERT INTO organizations (name, slug) VALUES ('Other captures', 'purge-other') RETURNING id"
    )
    await pool.execute(
        "UPDATE organizations SET privacy_mode = 'full_capture' WHERE id = ANY($1::uuid[])", [org, other_org],
    )
    stamp = datetime.now(UTC)

    def capture(org_id, session, generation):
        return ContentCapture(
            org_id=org_id, occurred_at=stamp, session_id=session, user_identifier="audit",
            team_name="Core", agent_type="claude_code", model="audit", capture_type="prompt",
            capture_generation=generation, prompt_text="Synthetic example",
        )

    class EdgePool:
        @asynccontextmanager
        async def acquire(self):
            async with pool.acquire() as connection, connection.transaction():
                await connection.execute("SET LOCAL ROLE metis_edge_runtime")
                yield connection

    edge = FastAPI()
    edge.state.pool = EdgePool()
    edge.state.default_org_id = org
    edge.state.analytics_repo = AnalyticsRepository(pool)
    request = Request({"type": "http", "app": edge, "headers": [], "query_string": b""})
    worker = IngestWorker(pool)

    await worker.flush_batch([capture(other_org, "other", 1)])
    assert await purge_content_captures(request) == {"deleted": 0}
    await worker.flush_batch([capture(org, "older", 1), capture(org, "fresh", 2)])
    assert await purge_content_captures(request) == {"deleted": 1}
    await worker.flush_batch([capture(org, "older-still", 2), capture(org, "newest", 3)])
    rows = await pool.fetch(
        "SELECT session_id FROM content_captures WHERE org_id = ANY($1::uuid[]) ORDER BY session_id",
        [org, other_org],
    )
    assert [row["session_id"] for row in rows] == ["newest", "other"]
    assert await pool.fetchval(
        "SELECT count(*) FROM audit_logs WHERE org_id = $1 AND action = 'content_captures.purged'", org,
    ) == 2


async def test_workspace_http_rollups_isolate_verified_attribution_and_ignore_499_errors(pg, monkeypatch):
    from fastapi import Response

    from metis.main import record_platform_http_metrics
    from metis.platform_telemetry import PlatformTelemetryCollector

    pool, default_org = pg
    other_org = await pool.fetchval(
        "INSERT INTO organizations (name, slug) VALUES ('HTTP test', 'http-test') RETURNING id"
    )
    deleted_org = await pool.fetchval(
        "INSERT INTO organizations (name, slug) VALUES ('Deleted HTTP test', 'http-deleted') RETURNING id"
    )
    monkeypatch.setattr(settings, "deployment_mode", "shared")

    class EdgePool:
        @asynccontextmanager
        async def acquire(self):
            async with pool.acquire() as conn, conn.transaction():
                await conn.execute("SET LOCAL ROLE metis_edge_runtime")
                yield conn

    class WorkerPool:
        @asynccontextmanager
        async def acquire(self):
            async with pool.acquire() as conn, conn.transaction():
                await conn.execute("SET LOCAL ROLE metis_worker_runtime")
                yield conn

    edge = FastAPI()
    edge_pool = EdgePool()
    collector = PlatformTelemetryCollector(edge_pool, default_org)
    edge.state.platform_telemetry = collector

    async def sample(status_code, *, org_id=None, ingest=False):
        request = Request({
            "type": "http", "app": edge, "headers": [],
            "path": "/v1/logs" if ingest else "/api/v1/content-captures",
        })
        if ingest:
            request.state.resolved_ingest_key = SimpleNamespace(org_id=org_id)
        elif org_id is not None:
            request.state.resolved_org_id = org_id

        async def handler(_request):
            return Response(content=b"fixture", status_code=status_code)

        await record_platform_http_metrics(request, handler)

    await sample(499, org_id=other_org)
    await sample(200, org_id=other_org, ingest=True)
    await sample(400, org_id=default_org)
    await sample(200, org_id=deleted_org)
    await sample(401)  # Unauthenticated traffic is instance-only.
    worker_collector = PlatformTelemetryCollector(WorkerPool(), default_org)
    for org_id, count in [(default_org, 3), (other_org, 4), (deleted_org, 8)]:
        worker_collector.record_pipeline(org_id=org_id, ingest_backend="redpanda", captures_policy_discarded=count)
        worker_collector.record_dlq_event(org_id=org_id, error_type="Fixture", signal="logs", payload_bytes=0)

    await pool.execute("DELETE FROM organizations WHERE id = $1", deleted_org)
    await collector.flush_all()
    await worker_collector.flush_all()
    repo = AnalyticsRepository(edge_pool)

    async def report(org_id, scope):
        return await repo.get_platform_health(
            org_id, runtime={"scope": scope}, include_snapshots=False, include_dlq_internals=False,
            instance_org_id=default_org if scope == "instance" else None,
        )

    default = (await report(default_org, "workspace"))["summary"]
    other = (await report(other_org, "workspace"))["summary"]
    instance = await report(default_org, "instance")
    other_instance = await report(other_org, "instance")
    assert (default["total_requests"], default["error_4xx"], default["captures_policy_discarded"]) == (1, 1, 3)
    assert (other["total_requests"], other["bytes_out"], other["captures_policy_discarded"]) == (2, 14, 4)
    assert instance["summary"]["total_requests"] == 5
    assert instance["summary"]["error_4xx"] == 2
    assert instance["summary"]["captures_policy_discarded"] == 7
    assert instance["summary"] == other_instance["summary"]
    assert instance["daily"] == other_instance["daily"]
    assert sum(day["captures_policy_discarded"] for day in instance["daily"]) == 7
    assert instance["by_route"] == other_instance["by_route"]
    assert instance["dlq_summary"]["total"] == other_instance["dlq_summary"]["total"] == 2
    assert len(instance["dlq_events"]) == len(other_instance["dlq_events"]) == 1
    assert instance["dlq_events"][0]["id"] != other_instance["dlq_events"][0]["id"]
    assert not await pool.fetchval(
        "SELECT EXISTS (SELECT 1 FROM platform_workspace_http_hourly WHERE org_id = $1)", deleted_org,
    )


async def test_legacy_topic_identity_adoption_requires_confirmation_and_cannot_rebind(pg, monkeypatch):
    from metis.ingest.stream import StreamTopicIdentityError

    pool, _ = pg

    class WorkerPool:
        @asynccontextmanager
        async def acquire(self):
            async with pool.acquire() as conn, conn.transaction():
                await conn.execute("SET LOCAL ROLE metis_worker_runtime")
                yield conn

    worker = IngestWorker(WorkerPool())
    await pool.execute(
        "INSERT INTO ingest_stream_offsets (stream_id, topic, partition_id, record_offset) "
        "VALUES ('legacy', 'topic', 0, 0)"
    )
    topic_id = uuid4()
    monkeypatch.setattr(settings, "kafka_adopt_existing_stream_topics", False)
    with pytest.raises(StreamTopicIdentityError, match="Existing checkpoints"):
        await worker._bind_stream_topics("legacy", {"topic": ("cluster", topic_id)})
    monkeypatch.setattr(settings, "kafka_adopt_existing_stream_topics", True)
    await worker._bind_stream_topics("legacy", {"topic": ("cluster", topic_id)})
    with pytest.raises(StreamTopicIdentityError, match="identity changed"):
        await worker._bind_stream_topics("legacy", {"topic": ("cluster", uuid4())})
    assert await pool.fetchval("SELECT topic_id FROM ingest_stream_topics WHERE stream_id = 'legacy'") == topic_id


async def test_recreated_topic_cannot_reuse_postgres_replay_ledger(pg, monkeypatch):
    from aiokafka.admin import AIOKafkaAdminClient, NewTopic
    from aiokafka.structs import TopicPartition

    from metis.ingest.stream import RedpandaProducer, StreamTopicIdentityError
    from metis.models import SeatPing

    bootstrap = os.environ.get("METIS_TEST_KAFKA_BOOTSTRAP")
    if not bootstrap:
        pytest.skip("Set METIS_TEST_KAFKA_BOOTSTRAP for Redpanda tests")
    pool, org = pg
    suffix = uuid4().hex
    group = f"metis-topic-test-{suffix}"
    for option, value in {
        "kafka_bootstrap_servers": bootstrap,
        "kafka_usage_topic": f"metis-identity-usage-{suffix}",
        "kafka_metrics_topic": f"metis-identity-metrics-{suffix}",
        "kafka_content_topic": f"metis-identity-content-{suffix}",
        "kafka_dlq_topic": f"metis-identity-dlq-{suffix}",
        "kafka_usage_partitions": 1,
        "kafka_consumer_group": group,
        "kafka_stream_id": group,
        "kafka_auto_create_topics": True,
        "ingest_backend": "redpanda",
        "metis_run_mode": "worker",
    }.items():
        monkeypatch.setattr(settings, option, value)
    topic = settings.kafka_usage_topic
    partition = TopicPartition(topic, 0)

    def ping(name):
        return SeatPing(
            org_id=org, occurred_at=datetime.now(UTC), user_identifier=name,
            account_uuid=None, team_name="Core",
        )

    async def wait_for_commit(worker, target):
        consumer = worker._consumer._consumer
        async with asyncio.timeout(15):
            while (await consumer.committed_offsets([partition])).get(partition) != target:
                await asyncio.sleep(0.1)

    original = IngestWorker(pool)
    await original.start()
    try:
        assert await original.publish_many([ping("original-one")])
        assert await original.publish_many([ping("original-two")])
        await wait_for_commit(original, 2)
    finally:
        await original.stop()
    assert await original._last_stream_offset(group, topic, 0) == 1

    admin = AIOKafkaAdminClient(bootstrap_servers=bootstrap)
    await admin.start()
    try:
        await admin.delete_topics([topic])
        await admin.create_topics([NewTopic(name=topic, num_partitions=1, replication_factor=1)])
    finally:
        await admin.close()
    replacement = RedpandaProducer()
    await replacement.start()
    try:
        for i in range(3):
            assert await replacement.publish_many([ping(f"replacement-{i}")])
    finally:
        await replacement.stop()

    with pytest.raises(StreamTopicIdentityError, match="identity changed"):
        await IngestWorker(pool).start()
    assert await pool.fetchval(
        "SELECT count(*) FROM seats WHERE org_id = $1 AND user_identifier LIKE 'replacement-%'", org,
    ) == 0

    monkeypatch.setattr(settings, "kafka_stream_id", f"{group}-replacement")
    monkeypatch.setattr(settings, "kafka_consumer_group", f"{group}-replacement")
    rotated = IngestWorker(pool)
    await rotated.start()
    try:
        await wait_for_commit(rotated, 3)
    finally:
        await rotated.stop()
    assert await pool.fetchval(
        "SELECT count(*) FROM seats WHERE org_id = $1 AND user_identifier LIKE 'replacement-%'", org,
    ) == 3


async def test_capture_correlation_and_legacy_hygiene_are_scoped_by_developer_and_agent(pg):
    pool, org = pg
    await pool.execute("UPDATE organizations SET privacy_mode = 'full_capture' WHERE id = $1", org)
    stamp = datetime.now(UTC)
    request_a = _request(org, stamp)
    request_b = _request(org, stamp)
    request_b.agent_type = "codex"
    request_b.input_tokens = 400
    request_c = _request(org, stamp)
    request_c.user_identifier = "other-developer"
    request_c.input_tokens = 8000
    await IngestWorker(pool).flush_batch([request_a, request_b, request_c])
    for agent, field in (("claude_code", "response_text"), ("codex", "tool_arguments")):
        payload = json.dumps({"notes": "x" * 9000, "password": "synthetic-fixture-value"})
        await pool.execute(
            f"""
            INSERT INTO content_captures (
                org_id, occurred_at, session_id, user_identifier, team_name, agent_type, capture_type, {field}
            ) VALUES ($1, $2, $3, $4, 'Core', $5, 'prompt', $6)
            """,
            org, stamp, request_a.session_id, request_a.user_identifier, agent, payload,
        )
    report = await AnalyticsRepository(pool).get_content_captures(org)
    assert report["summary"]["unique_sessions"] == 2
    assert report["summary"]["sensitive_pattern_count"] == 2
    assert report["summary"]["correlated_tokens"] == 1400
    assert {row["agent_type"]: row["session_tokens"] for row in report["captures"]} == {
        "claude_code": 1000, "codex": 400,
    }
    assert report["top_users"][0]["total_tokens"] == 1400
    assert "synthetic-fixture-value" not in repr(report)
    filtered = await AnalyticsRepository(pool).get_content_captures(org, provider="codex")
    assert filtered["summary"]["correlated_tokens"] == 400


async def test_agent_filtered_seat_sightings_include_tool_activity(pg):
    pool, org = pg
    stamp = datetime.now(UTC)
    api_event = _request(org, stamp - timedelta(days=45))
    tool_event = ToolEvent(
        org, stamp, "tool-session", api_event.user_identifier, None, "Core", "ide", "Read",
        None, True, 30, agent_type="cursor",
    )
    await IngestWorker(pool).flush_batch([api_event, tool_event])
    repo = AnalyticsRepository(pool)
    details = await repo.get_user_detail(org, api_event.user_identifier, agent="cursor")
    roster = await repo.get_seat_utilization(org, agent="cursor")
    assert details["profile"]["last_seen_at"] == stamp.isoformat()
    assert roster["seats"][0]["first_seen_at"] == details["profile"]["first_seen_at"]
    assert details["profile"]["status"] == "active"
    older = await repo.get_user_detail(org, api_event.user_identifier, agent="claude_code")
    assert older["profile"]["status"] == "dormant"


async def test_unrostered_adoption_and_profile_follow_the_recorded_team(pg):
    pool, org = pg
    repo = AnalyticsRepository(pool)
    await pool.executemany(
        """
        INSERT INTO daily_user_stats (org_id, day, user_identifier, team_name, agent_type, model, request_count)
        VALUES ($1, $2, 'unrostered', $3, 'codex', 'fixture', 1)
        """,
        [(org, date(2026, 10, 5), "Previous"), (org, date(2026, 10, 6), "Current")],
    )
    report = await repo.get_deep_insights(
        org, section="adoption", team="Current", start_date=date(2026, 10, 5), end_date=date(2026, 10, 7),
    )
    assert report["adoption_mix"]["active_developers"] == 1
    details = await repo.get_user_detail(org, "unrostered", agent="codex")
    assert details["profile"]["team_name"] == "Current"
    assert details["profile"]["first_seen_at"].startswith("2026-10-05")


async def test_automatic_seat_pricing_discards_old_overrides(pg):
    pool, org = pg
    repo = AnalyticsRepository(pool)
    await pool.executemany(
        """
        INSERT INTO seats (org_id, user_identifier, monthly_seat_cost, custom_seat_cost_override)
        VALUES ($1, $2, 65, TRUE)
        """,
        [(org, "individual"), (org, "bulk")],
    )
    await repo.update_user_profile(org, "individual", use_provider_pricing=True)
    assert await repo.update_developer_seats(
        org, ["bulk"], team_name=None, monthly_seat_cost=None, use_provider_pricing=True, actor="test",
    ) == 1
    values = await pool.fetch(
        "SELECT monthly_seat_cost, custom_seat_cost_override FROM seats WHERE org_id = $1", org,
    )
    assert [tuple(row) for row in values] == [(0, False), (0, False)]


async def test_named_auth_profile_and_demo_export_use_selected_workspace_role(pg, monkeypatch):
    pool, org = pg
    demo = await bootstrap_demo_org(pool)
    viewer = await pool.fetchval("INSERT INTO users (email) VALUES ('viewer@example.test') RETURNING id")
    outsider = await pool.fetchval("INSERT INTO users (email) VALUES ('new@example.test') RETURNING id")
    await pool.execute(
        "INSERT INTO org_memberships (org_id, user_id, role) VALUES ($1, $2, 'viewer')", org, viewer,
    )

    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "auth_mode", "oidc")
    monkeypatch.setattr(settings, "public_url", "https://metis.example.test")
    monkeypatch.setattr(settings, "session_secret", "disposable-test-session-secret")
    monkeypatch.setattr(settings, "metis_demo_mode", True)
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    monkeypatch.setattr(app.state, "analytics_repo", AnalyticsRepository(pool), raising=False)
    monkeypatch.setattr(app.state, "default_org_id", org, raising=False)
    monkeypatch.setattr(app.state, "demo_org_id", demo, raising=False)
    request = Request({"type": "http", "headers": [], "app": app})
    viewer_cookie = await create_user_dashboard_session(request, viewer)
    outsider_cookie = await create_user_dashboard_session(request, outsider)
    csrf = {"X-Metis-CSRF": "1"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=settings.public_url) as client:
        client.cookies.set("metis_session", viewer_cookie)
        for path in ("status", "me"):
            response = await client.get(f"/api/v1/auth/{path}")
            assert response.status_code == 200
            assert response.json()["role"] == "viewer"
        updated = await client.patch("/api/v1/auth/me", headers=csrf, json={"display_name": "Updated Viewer"})
        assert updated.status_code == 200
        assert updated.json()["role"] == "viewer"
        assert updated.json()["user"]["display_name"] == "Updated Viewer"

        live_export = await client.post("/api/v1/exports", headers=csrf, json={"sections": ["changes"]})
        assert live_export.status_code == 403
        demo_export = await client.post(
            "/api/v1/exports?workspace=demo", headers=csrf, json={"sections": ["changes"]},
        )
        assert demo_export.status_code == 200
        with ZipFile(io.BytesIO(demo_export.content)) as archive:
            assert len(archive.read("changes.csv").splitlines()) == 1

        client.cookies.set("metis_session", outsider_cookie)
        for path in ("status", "me"):
            response = await client.get(f"/api/v1/auth/{path}")
            assert response.status_code == 200
            assert response.json()["authenticated"] is True
            assert response.json()["role"] is None
        assert (await client.get("/api/v1/teams")).status_code == 403

        monkeypatch.setattr(settings, "auth_mode", "hybrid")
        client.cookies.set("metis_session", await create_dashboard_session(request, "admin"))
        assert (await client.get("/api/v1/workspaces/members?workspace=demo")).status_code == 403


@pytest.mark.parametrize("previous_edge_won", [False, True])
async def test_stripe_checkout_expiry_releases_only_its_own_reservation(pg, monkeypatch, previous_edge_won):
    from metis.cloud import billing

    pool, default_org = pg
    workspace = await pool.fetchval(
        "INSERT INTO organizations (slug, name) VALUES ('checkout', 'Checkout fixture') RETURNING id"
    )
    owner = await pool.fetchval("INSERT INTO users (email) VALUES ('owner@example.test') RETURNING id")
    await pool.execute(
        "INSERT INTO org_memberships (org_id, user_id, role) VALUES ($1, $2, 'owner')", workspace, owner,
    )
    secret = "signed_fixture_value"
    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "auth_mode", "oidc")
    monkeypatch.setattr(settings, "public_url", "https://metis.example.test")
    monkeypatch.setattr(settings, "session_secret", "disposable-test-session-secret")
    monkeypatch.setattr(settings, "billing_enabled", True)
    monkeypatch.setattr(settings, "stripe_secret_key", "api_key_fixture")
    monkeypatch.setattr(settings, "stripe_webhook_secret", secret)
    monkeypatch.setattr(settings, "stripe_price_id_pro", "price_pro_fixture")
    monkeypatch.setattr(settings, "stripe_price_id_team", "price_team_fixture")
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    monkeypatch.setattr(app.state, "default_org_id", default_org, raising=False)
    monkeypatch.setattr(app.state, "analytics_repo", AnalyticsRepository(pool), raising=False)
    session_request = Request({"type": "http", "headers": [], "app": app})
    token = await create_user_dashboard_session(session_request, owner)
    customer = "cus_checkout_fixture"
    session_status = "open"
    has_subscription = False
    stripe_requests = []
    legacy_key = None
    list_sessions = []

    async def stripe(method, path, data, *, idempotency_key=None):
        if path == "/customers":
            return {"id": customer}
        if path == "/subscriptions":
            return {"data": [{"id": "sub_fixture", "status": "active"}] if has_subscription else []}
        if method == "GET" and path == "/checkout/sessions":
            assert data["customer"] == customer
            return {"data": list_sessions}
        if method == "POST" and path == "/checkout/sessions/cs_fixture/expire":
            return {"status": "expired"}
        if method == "GET" and path == "/checkout/sessions/cs_fixture":
            return {
                "status": session_status,
                "url": "https://checkout.example.test/fixture" if session_status == "open" else None,
            }
        assert path == "/checkout/sessions" and method == "POST"
        stripe_requests.append((dict(data), idempotency_key))
        if idempotency_key == legacy_key and "metadata[metis_checkout_attempt]" in data:
            raise billing._CheckoutIdempotencyMismatch(status_code=502)
        return {"id": "cs_fixture", "status": "open", "url": "https://checkout.example.test/fixture"}

    async def reservation():
        return await pool.fetchrow(
            """
            SELECT checkout_attempt, checkout_plan, checkout_expires_at, checkout_correlated_attempt
            FROM org_subscriptions WHERE org_id = $1
            """,
            workspace,
        )

    async def expire(client, *, attempt=None, expires=None, session_id=None):
        obj = {
            "id": session_id, "customer": customer, "mode": "subscription", "status": "expired",
            "client_reference_id": str(workspace), "expires_at": expires,
            "metadata": {"metis_checkout_attempt": str(attempt)} if attempt else {},
        }
        raw = json.dumps({"type": "checkout.session.expired", "data": {"object": obj}}).encode()
        stamp = int(datetime.now(UTC).timestamp())
        signature = hmac.new(secret.encode(), f"{stamp}.".encode() + raw, hashlib.sha256).hexdigest()
        response = await client.post(
            "/api/v1/billing/webhook", content=raw, headers={"Stripe-Signature": f"t={stamp},v1={signature}"},
        )
        assert response.status_code == 200

    monkeypatch.setattr(billing, "_stripe_request", stripe)
    headers = {"X-Metis-Workspace": "checkout", "X-Metis-CSRF": "1"}
    checkout = "/api/v1/billing/checkout"
    delete = f"/api/v1/workspaces/{workspace}"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=settings.public_url, cookies={"metis_session": token},
    ) as client:
        first = await client.post(checkout, headers=headers, json={"plan": "pro"})
        assert first.status_code == 200
        attempt = (await reservation())["checkout_attempt"]
        assert stripe_requests[-1][0]["metadata[metis_checkout_attempt]"] == str(attempt)
        assert stripe_requests[-1][0]["cancel_url"] == (
            f"https://metis.example.test/settings/workspace?billing=canceled&billing_workspace={workspace}"
        )
        assert (await client.delete(delete, headers=headers)).status_code == 409

        first_price = settings.stripe_price_id_pro
        for price in ("price_replacement_fixture", ""):
            monkeypatch.setattr(settings, "stripe_price_id_pro", price)
            resumed = await client.post(checkout, headers=headers, json={"plan": "pro"})
            assert resumed.status_code == 200
            assert resumed.json() == first.json()
            assert len(stripe_requests) == 1
            assert (await reservation())["checkout_attempt"] == attempt
        monkeypatch.setattr(settings, "stripe_price_id_pro", first_price)

        await pool.execute(
            "UPDATE org_subscriptions SET checkout_expires_at = NOW() - INTERVAL '1 hour' WHERE org_id = $1", workspace,
        )
        has_subscription = True
        assert (await client.delete(delete, headers=headers)).status_code == 409
        assert (await client.get("/api/v1/billing/status", headers=headers)).json()["checkout_attempt"] == str(attempt)
        await expire(client, attempt=attempt)
        assert (await reservation())["checkout_attempt"] == attempt

        has_subscription = False
        await expire(client, attempt=attempt)
        assert tuple(await reservation()) == (None, None, None, None)
        assert (await client.post(checkout, headers=headers, json={"plan": "team"})).status_code == 200
        newer = await reservation()
        assert newer["checkout_attempt"] != attempt
        await expire(client, attempt=attempt)
        await expire(client, expires=int(newer["checkout_expires_at"].timestamp()))
        assert await reservation() == newer

        session_status = "expired"
        expired = await client.post(checkout, headers=headers, json={"plan": "team"})
        assert expired.status_code == 409
        assert tuple(await reservation()) == (None, None, None, None)

        # Simulate a reservation created by the previous edge deployment.
        legacy_attempt = uuid4()
        legacy_expires = datetime.now(UTC) + timedelta(hours=20)
        legacy_key = f"metis-checkout-{legacy_attempt}"
        await pool.execute(
            """
            UPDATE org_subscriptions SET checkout_attempt = $2, checkout_plan = 'pro',
                checkout_expires_at = $3, checkout_correlated_attempt = $4
            WHERE org_id = $1
            """,
            workspace, legacy_attempt, legacy_expires, legacy_attempt if previous_edge_won else None,
        )
        session_status = "open"
        await expire(client, expires=int(legacy_expires.timestamp()), session_id="cs_other")
        assert (await reservation())["checkout_attempt"] == legacy_attempt
        assert (await client.post(checkout, headers=headers, json={"plan": "pro"})).status_code == 200
        # The retry uses the original key and parameter format.
        assert stripe_requests[-1][1] == legacy_key
        assert "metadata[metis_checkout_attempt]" not in stripe_requests[-1][0]
        if previous_edge_won:
            assert stripe_requests[-2][1] == legacy_key
            assert stripe_requests[-2][0]["metadata[metis_checkout_attempt]"] == str(legacy_attempt)
        assert (await reservation())["checkout_correlated_attempt"] is None
        await expire(client, expires=int(legacy_expires.timestamp()), session_id="cs_other")
        assert (await reservation())["checkout_attempt"] == legacy_attempt
        await expire(client, expires=int(legacy_expires.timestamp()), session_id="cs_fixture")
        assert tuple(await reservation()) == (None, None, None, None)
        assert (await client.post(checkout, headers=headers, json={"plan": "pro"})).status_code == 200
        pending = await reservation()
        assert (await client.get("/api/v1/billing/status", headers=headers)).json()["checkout_pending"] is True
        assert (await client.delete(checkout, headers=headers)).status_code == 409
        assert await reservation() == pending

        list_sessions.extend([
            {"id": "cs_unrelated", "status": "open", "mode": "subscription",
             "client_reference_id": str(workspace), "metadata": {"metis_checkout_attempt": str(attempt)}},
            {"id": "cs_fixture", "status": "open", "mode": "subscription",
             "client_reference_id": str(workspace), "metadata": {"metis_checkout_attempt": str(pending["checkout_attempt"])}},
        ])
        stale = await client.delete(checkout, params={"attempt": str(attempt)}, headers=headers)
        assert stale.status_code == 409 and await reservation() == pending
        canceled = await client.delete(checkout, params={"attempt": str(pending["checkout_attempt"])}, headers=headers)
        assert canceled.status_code == 200 and canceled.json() == {"canceled": True}
        assert tuple(await reservation()) == (None, None, None, None)
        assert await pool.fetchval(
            "SELECT COUNT(*) FROM audit_logs WHERE org_id = $1 AND action = 'billing.checkout_canceled'", workspace,
        ) == 1
        if not previous_edge_won:
            async def wait_for_lock(query_fragment):
                async with asyncio.timeout(2):
                    while not await pool.fetchval(
                        """
                        SELECT EXISTS (
                            SELECT 1 FROM pg_stat_activity
                            WHERE wait_event_type = 'Lock' AND query LIKE $1 AND pid != pg_backend_pid()
                        )
                        """, query_fragment,
                    ):
                        await asyncio.sleep(0.01)

            async with pool.acquire() as blocker, blocker.transaction():
                await blocker.fetchval(
                    "SELECT org_id FROM org_subscriptions WHERE org_id = $1 FOR UPDATE", workspace,
                )
                reservation_request = asyncio.create_task(client.post(checkout, headers=headers, json={"plan": "pro"}))
                await wait_for_lock("%SET stripe_customer_id = COALESCE%")
                delete_request = asyncio.create_task(client.delete(delete, headers=headers))
                await wait_for_lock("SELECT slug FROM organizations%")
            assert (await reservation_request).status_code == 200
            assert (await delete_request).status_code == 409
            await expire(client, attempt=(await reservation())["checkout_attempt"])
        # An unbound attempt remains protected through its deadline, and can
        # then be released once Stripe reports no payable session or subscription.
        list_sessions.clear()
        await pool.execute(
            """
            UPDATE org_subscriptions
            SET checkout_attempt = $2, checkout_plan = 'pro', checkout_expires_at = NOW() - INTERVAL '1 hour'
            WHERE org_id = $1
            """,
            workspace, uuid4(),
        )
        assert (await client.delete(delete, headers=headers)).status_code == 409
        assert (await client.post(checkout, headers=headers, json={"plan": "pro"})).status_code == 409
        assert (await client.delete(checkout, headers=headers)).json() == {"canceled": True}
        assert (await client.delete(delete, headers=headers)).status_code == 200


async def test_capture_retention_hides_legacy_rows_and_rejects_late_deliveries(pg):
    from metis.platform_telemetry import PlatformTelemetryCollector

    pool, org = pg
    generation = await pool.fetchval(
        """
        UPDATE organizations SET privacy_mode = 'full_capture', content_retention_days = 1
        WHERE id = $1 RETURNING capture_generation
        """, org,
    )
    old = datetime.now(UTC) - timedelta(hours=48)
    await pool.execute(
        """
        INSERT INTO content_captures (org_id, occurred_at, capture_type, prompt_text)
        VALUES ($1, $2, 'prompt', 'historical fixture')
        """, org, old,
    )
    telemetry = PlatformTelemetryCollector(pool, org)
    worker = IngestWorker(pool, telemetry=telemetry)
    captures = [
        ContentCapture(
            org_id=org, occurred_at=stamp, session_id=session, user_identifier="fixture",
            team_name="Core", agent_type="codex", model="fixture", capture_type="prompt",
            prompt_text="synthetic retention fixture", capture_generation=generation,
        )
        for stamp, session in ((old, "expired"), (datetime.now(UTC), "recent"))
    ]
    await worker.flush_batch(captures)
    assert await pool.fetchval("SELECT COUNT(*) FROM content_captures WHERE org_id = $1", org) == 2
    report = await AnalyticsRepository(pool).get_content_captures(org, days=14)
    assert report["total_count"] == 1
    assert {row["session_id"] for row in report["captures"]} == {"recent"}

    await telemetry.flush_all()
    health = await AnalyticsRepository(pool).get_platform_health(org, days=2)
    assert health["summary"]["messages_consumed"] == 1
    assert health["summary"]["messages_deduplicated"] == 0
    assert health["summary"]["captures_policy_discarded"] == 1
    assert sum(day["captures_policy_discarded"] for day in health["daily"]) == 1


async def test_capture_export_uses_current_retention_and_workspace_filters(pg):
    pool, org = pg
    other = await pool.fetchval("INSERT INTO organizations (name, slug) VALUES ('Other', 'other') RETURNING id")
    await pool.execute("UPDATE organizations SET content_retention_days = 1 WHERE id = $1", org)
    await pool.execute(
        "INSERT INTO seats (org_id, user_identifier, team_name) VALUES ($1, 'fixture', 'Core')", org,
    )
    recent = datetime.now(UTC) - timedelta(minutes=1)
    await pool.executemany(
        """
        INSERT INTO content_captures (
            org_id, occurred_at, session_id, user_identifier, team_name, agent_type,
            capture_type, prompt_text, response_text, tool_arguments, content_bytes
        )
        VALUES ($1, $2, $3, $4, $5, $6, 'exchange', 'fixture prompt', 'fixture answer', 'fixture tool args', 42)
        """,
        [
            (org, recent, "matching", "fixture", "Old team", "codex"),
            (org, recent, "other-provider", "fixture", "Core", "claude_code"),
            (org, recent, "other-team", "different developer", "Other team", "codex"),
            (org, recent - timedelta(days=2), "expired", "fixture", "Core", "codex"),
            (other, recent, "other-workspace", "fixture", "Core", "codex"),
        ],
    )
    rows = await AnalyticsRepository(pool).get_capture_export_rows(
        org, days=14, start_date=None, end_date=None, timezone="Australia/Sydney", team="Core", agent="codex", limit=100,
    )
    assert len(rows) == 1
    assert rows[0]["session_id"] == "matching" and rows[0]["team_name"] == "Core"
    assert rows[0]["content_bytes"] == 42
    assert {"prompt_text", "response_text", "tool_arguments"}.isdisjoint(rows[0])


async def test_tool_event_breakdown_matches_aggregate_and_paginates(pg):
    pool, org = pg
    other_org = await pool.fetchval("INSERT INTO organizations (name, slug) VALUES ('Other', 'other') RETURNING id")
    await pool.execute(
        "INSERT INTO seats (org_id, user_identifier, team_name) VALUES ($1, 'dev', 'Core, Australia')", org,
    )
    event_time = datetime(2026, 12, 4, 13, 30, tzinfo=UTC)
    await pool.executemany(
        """
        INSERT INTO tool_events (
            org_id, occurred_at, session_id, user_identifier, team_name, agent_type,
            tool_name, success, decision, duration_ms
        )
        VALUES ($1, $2, 'fixture-session', $3, $4, $5, $6, $7, $8, $9)
        """,
        [
            (org, event_time, "dev", "Old team", "codex", "exec_command", False, "accept", 100),
            (org, event_time, "dev", "Old team", "codex", "exec_command", False, "reject", 101),
            (org, event_time, "dev", "Old team", "codex", "exec_command", True, "accept", 102),
            (org, event_time, "dev", "Old team", "codex", "exec_command", None, None, 103),
            (org, event_time, "dev", "Old team", "claude_code", "exec_command", False, "accept", 104),
            (org, event_time, "dev", "Old team", "codex", "Read", False, "accept", 105),
            (org, event_time, "another dev", "Different", "codex", "exec_command", False, "accept", 106),
            (other_org, event_time, "dev", "Core, Australia", "codex", "exec_command", False, "accept", 107),
            (org, event_time - timedelta(hours=1), "dev", "Old team", "codex", "exec_command", False, "accept", 108),
        ],
    )
    repo = AnalyticsRepository(pool)
    date_scope = {"start_date": date(2026, 12, 5), "end_date": date(2026, 12, 5), "timezone": "Australia/Sydney"}
    report = await repo.get_tool_detail(org, "exec_command", agent="codex", **date_scope)
    dev_row = next(row for row in report["by_user"] if row["user_identifier"] == "dev")
    assert dev_row["failed"] == 2 and dev_row["team_name"] == "Core, Australia"
    filters = {**date_scope, "user_identifier": "dev", "team_name": dev_row["team_name"], "agent_type": "codex"}
    first = await repo.get_tool_events(org, "exec_command", outcome="failed", limit=1, **filters)
    second = await repo.get_tool_events(org, "exec_command", outcome="failed", limit=1, offset=1, **filters)
    assert first["has_more"] is True and second["has_more"] is False
    events = first["events"] + second["events"]
    assert {event["duration_ms"] for event in events} == {100, 101}
    assert all(event["success"] is False and "session_id" not in event for event in events)
    accepted = await repo.get_tool_events(org, "exec_command", outcome="accepted", **filters)
    assert {event["duration_ms"] for event in accepted["events"]} == {100, 102}


async def test_setup_uses_daily_user_stats_and_pricing_uses_unpriced_partial_index(pg, monkeypatch):
    pool, _ = pg
    org = await pool.fetchval("INSERT INTO organizations (name, slug) VALUES ('Pricing', 'pricing') RETURNING id")
    other_org = await pool.fetchval("INSERT INTO organizations (name, slug) VALUES ('Other', 'other') RETURNING id")
    worker = IngestWorker(pool)
    repo = AnalyticsRepository(pool)
    t = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)

    priced_ev = _request(org, t, model="claude-sonnet-4-5", cost=Decimal("0.05"))
    unpriced_ev = _request(org, t + timedelta(minutes=1), model="unpriced-custom-model", cost=None)
    unpriced_ev.agent_type = "opencode"
    other_ev = _request(other_org, t + timedelta(minutes=2), model="other-org-model", cost=None)
    other_ev.agent_type = "codex"
    await worker.flush_batch([priced_ev, unpriced_ev, other_ev])

    # EXPLAIN names the physical partition indexes, not the partitioned parent.
    child_indexes = await pool.fetch(
        """
        SELECT inhrelid::regclass::text AS name
        FROM pg_inherits
        WHERE inhparent = 'idx_api_events_org_unpriced'::regclass
        """
    )
    assert child_indexes

    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL enable_seqscan = off")
        plan_lines = await conn.fetch(
            """
            EXPLAIN
            SELECT model, agent_type, COUNT(*)::int AS requests,
                   COUNT(*) FILTER (WHERE input_tokens::bigint + output_tokens
                       + cache_read_tokens + cache_creation_tokens > 0)::int AS requests_with_usage,
                   MAX(occurred_at) AS last_seen_at
            FROM api_events
            WHERE org_id = $1 AND event_type = 'api_request'
              AND (cost_source = 'unavailable' OR (cost_source IS NULL AND cost_usd = 0))
            GROUP BY model, agent_type ORDER BY requests DESC LIMIT 50
            """,
            org,
        )
    plan_text = "\n".join(r[0] for r in plan_lines)
    assert any(f"using {row['name']} on " in plan_text for row in child_indexes), plan_text

    overview = await repo.get_model_pricing_overview(org)
    assert [(r["agent_type"], r["model"], r["requests"]) for r in overview["unpriced_models"]] == [
        ("opencode", "unpriced-custom-model", 1),
    ]

    # /api/v1/setup reads observed_agents from daily_user_stats with org isolation
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    monkeypatch.setattr(app.state, "analytics_repo", repo, raising=False)
    monkeypatch.setattr(app.state, "default_org_id", org, raising=False)
    monkeypatch.setattr(app.state, "demo_org_id", other_org, raising=False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        live_setup = await client.get("/api/v1/setup")
        demo_setup = await client.get("/api/v1/setup", headers={"X-Metis-Workspace": "demo"})
    assert live_setup.status_code == 200
    assert live_setup.json()["observed_agents"] == ["claude_code", "opencode"]
    assert demo_setup.status_code == 200
    assert demo_setup.json()["observed_agents"] == ["codex"]


async def test_workspace_wildcard_pricing_catalog_overview_and_rightsizing_fallback(pg):
    pool, org = pg
    repo, worker = AnalyticsRepository(pool), IngestWorker(pool)
    t = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)

    # Seed events:
    # 1) claude-sonnet-4-20250514 matches wildcard claude-sonnet-4%
    # 2) claude-sonnet-4-exact matches exact rule over wildcard claude-sonnet-4%
    # 3) custom-model-1 must NOT match workspace rule custom_model% (_ escaped)
    # 4) claude-opus-4-6 has NO workspace rule, so right-sizing falls back to model_pricing (claude-sonnet-4)
    ev_wildcard = _request(org, t, model="claude-sonnet-4-20250514", cost=None)
    ev_wildcard.session_id = "s-wild"
    ev_exact = _request(org, t + timedelta(minutes=1), model="claude-sonnet-4-exact", cost=None)
    ev_exact.session_id = "s-exact"
    ev_underscore = _request(org, t + timedelta(minutes=2), model="custom-model-1", cost=None)
    ev_underscore.session_id = "s-under"
    ev_opus = _request(org, t + timedelta(minutes=3), model="claude-opus-4-6", cost=None)
    ev_opus.session_id = "s-opus"

    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL ROLE metis_edge_runtime")
        await conn.execute("SELECT set_config('metis.tenant_id', $1, true)", str(org))
        await repo.upsert_model_pricing(
            org, "claude_code", "claude-sonnet-4%", connection=conn,
            input_per_1m=Decimal(4), output_per_1m=Decimal(16),
            cache_write_per_1m=Decimal(0), cache_read_per_1m=Decimal(0),
            billing_mode="per_token", replacement_model=None,
        )
        await repo.upsert_model_pricing(
            org, "claude_code", "claude-sonnet-4-exact", connection=conn,
            input_per_1m=Decimal(2), output_per_1m=Decimal(8),
            cache_write_per_1m=Decimal(0), cache_read_per_1m=Decimal(0),
            billing_mode="per_token", replacement_model=None,
        )
        await repo.upsert_model_pricing(
            org, "claude_code", "custom_model%", connection=conn,
            input_per_1m=Decimal(9), output_per_1m=Decimal(9),
            cache_write_per_1m=Decimal(0), cache_read_per_1m=Decimal(0),
            billing_mode="per_token", replacement_model=None,
        )

    await worker.flush_batch([ev_wildcard, ev_exact, ev_underscore, ev_opus])

    overview = await repo.get_model_pricing_overview(org)
    assert any(r["model_pattern"] == "claude-opus-4%" for r in overview["catalog_rules"])
    # The migration fixture also seeds a zero-cost legacy request.
    assert {r["model"] for r in overview["unpriced_models"]} == {"custom-model-1", "legacy-model"}

    span = {"start_date": t.date(), "end_date": t.date()}
    insights = await repo.get_deep_insights(org, section="spend", **span)
    rs = insights["right_sizing"]
    assert rs["summary"]["comparable_short_sessions"] == 1
    assert rs["summary"]["estimated_monthly_savings_usd"] is not None
    assert rs["summary"]["estimated_monthly_savings_usd"] > 0
    assert rs["candidates"][0]["model"] == "claude-opus-4-6"
    assert rs["candidates"][0]["replacement_model"] == "claude-sonnet-4"

