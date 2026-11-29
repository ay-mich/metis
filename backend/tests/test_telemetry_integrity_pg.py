from __future__ import annotations

import asyncio
import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import asyncpg
import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql
from starlette.requests import Request

from metis.analytics.repository import AnalyticsRepository
from metis.auth import (
    create_dashboard_session,
    resolve_dashboard_role,
    revoke_dashboard_session,
)
from metis.config import settings
from metis.db import PartitionManager, bootstrap_default_org
from metis.ingest.worker import IngestWorker
from metis.models import ApiEvent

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
    await worker._refresh_pricing_cache()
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
        "reported": 1, "estimated": 1, "historical": 1, "unavailable": 2,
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
