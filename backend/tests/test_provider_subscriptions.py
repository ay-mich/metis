from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import asyncpg
import httpx
import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql

from metis.analytics.repository import AnalyticsRepository
from metis.main import app
from metis.pricing import matching_rate
from metis.tenant import tenant_connection

DATABASE_URL = os.environ.get("METIS_TEST_DATABASE_URL")


class _FakeConn:
    def __init__(
        self,
        fetchrow_results: list | None = None,
        fetch_results: list | None = None,
        execute_results: list[str] | None = None,
    ) -> None:
        self._fetchrow_iter = iter(fetchrow_results or [])
        self._fetch_iter = iter(fetch_results or [])
        self._execute_iter = iter(execute_results or [])
        self.executed: list[tuple[str, tuple]] = []
        self.fetchrow_calls: list[tuple[str, tuple]] = []
        self.fetch_calls: list[tuple[str, tuple]] = []

    async def fetchrow(self, query: str, *args):
        self.fetchrow_calls.append((query, args))
        return next(self._fetchrow_iter)

    async def fetch(self, query: str, *args):
        self.fetch_calls.append((query, args))
        return next(self._fetch_iter)

    async def fetchval(self, query: str, *args):
        return None

    async def execute(self, query: str, *args):
        self.executed.append((query, args))
        try:
            return next(self._execute_iter)
        except StopIteration:
            return "UPDATE 0"

    @asynccontextmanager
    async def transaction(self):
        yield


class _FakePool:
    def __init__(self, conn: _FakeConn) -> None:
        self.conn = conn

    @asynccontextmanager
    async def acquire(self, timeout: float | None = None):
        yield self.conn


def test_matching_rate_sql_prioritizes_workspace_over_provider_subscription_and_catalog() -> None:
    sql_fragment = matching_rate("d.org_id", "d.agent_type", "d.model")
    assert "FROM workspace_model_pricing" in sql_fragment
    assert "FROM workspace_provider_subscriptions" in sql_fragment
    assert "included_all_models = TRUE" in sql_fragment
    assert "'subscription' AS billing_mode, 1 AS priority" in sql_fragment
    assert sql_fragment.index("workspace_model_pricing") < sql_fragment.index(
        "workspace_provider_subscriptions"
    )
    assert sql_fragment.index("workspace_provider_subscriptions") < sql_fragment.index(
        "FROM model_pricing"
    )


@pytest.mark.asyncio
async def test_provider_subscription_put_handles_annual_conversion_and_audit_diffs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org, demo = uuid4(), uuid4()
    annual_row = {
        "agent_type": "gemini_cli",
        "plan_name": "Google Pro",
        "seat_cost_usd": 300.0,
        "billing_cycle": "annual",
        "monthly_seat_cost_usd": 25.0,
        "included_all_models": True,
        "updated_at": datetime(2026, 12, 1, tzinfo=UTC),
        "licensed_developers": 3,
        "observed_developers": 4,
    }
    conn = _FakeConn(
        fetchrow_results=[
            None,
            annual_row,
            {k: annual_row[k] for k in ("plan_name", "seat_cost_usd", "billing_cycle", "monthly_seat_cost_usd", "included_all_models")},
            annual_row,
        ]
    )
    pool = _FakePool(conn)
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    monkeypatch.setattr(app.state, "analytics_repo", AnalyticsRepository(pool), raising=False)  # type: ignore[arg-type]
    monkeypatch.setattr(app.state, "default_org_id", org, raising=False)
    monkeypatch.setattr(app.state, "demo_org_id", demo, raising=False)

    payload = {
        "agent_type": "gemini_cli",
        "plan_name": "Google Pro",
        "seat_cost_usd": 300.0,
        "billing_cycle": "annual",
        "included_all_models": True,
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as client:
        first = await client.put("/api/v1/pricing/subscriptions", json=payload)
        repeated = await client.put("/api/v1/pricing/subscriptions", json=payload)
        forbidden = await client.put(
            "/api/v1/pricing/subscriptions",
            json=payload,
            headers={"X-Metis-Workspace": "demo"},
        )
        invalid = await client.put(
            "/api/v1/pricing/subscriptions",
            json={**payload, "agent_type": "unknown_tool"},
        )

    assert first.status_code == 200
    assert first.json()["monthly_seat_cost_usd"] == 25.0
    assert first.json()["licensed_developers"] == 3
    assert repeated.status_code == 200
    assert forbidden.status_code == 403
    assert invalid.status_code == 422

    # Check monthly division Decimal("300") / 12 == Decimal("25.00") passed to SQL.
    upsert_calls = [
        call for call in conn.fetchrow_calls if "INSERT INTO workspace_provider_subscriptions" in call[0]
    ]
    assert len(upsert_calls) == 2
    assert upsert_calls[0][1][5] == Decimal("25.00")

    audits = [args for q, args in conn.executed if "INSERT INTO audit_logs" in q]
    assert len(audits) == 1
    assert audits[0][2] == "budget"
    assert audits[0][3] == "subscription.created"
    assert audits[0][5] == "gemini_cli"
    diff = json.loads(audits[0][-1])
    assert diff["monthly_seat_cost_usd"] == {"from": None, "to": 25.0}


@pytest.mark.asyncio
async def test_provider_subscription_delete_routes_before_wildcard_model_delete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org = uuid4()
    conn = _FakeConn(
        execute_results=[
            "SELECT 1",  # lock_pricing_workspaces
            "DELETE 1",  # first delete succeeds
            "INSERT 0 1",  # audit log
            "SELECT 1",  # lock_pricing_workspaces
            "DELETE 0",  # second delete not found
        ]
    )
    pool = _FakePool(conn)
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    monkeypatch.setattr(app.state, "analytics_repo", AnalyticsRepository(pool), raising=False)  # type: ignore[arg-type]
    monkeypatch.setattr(app.state, "default_org_id", org, raising=False)
    monkeypatch.setattr(app.state, "demo_org_id", None, raising=False)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as client:
        res_ok = await client.delete("/api/v1/pricing/subscriptions/gemini_cli")
        res_missing = await client.delete("/api/v1/pricing/subscriptions/gemini_cli")
        res_invalid = await client.delete("/api/v1/pricing/subscriptions/not_a_provider")

    assert res_ok.status_code == 200
    assert res_ok.json() == {"deleted": True, "agent_type": "gemini_cli"}
    assert res_missing.status_code == 404
    assert res_invalid.status_code == 404
    delete_queries = [q for q, _ in conn.executed if "DELETE FROM workspace_provider_subscriptions" in q]
    assert len(delete_queries) == 2
    audits = [args for q, args in conn.executed if "INSERT INTO audit_logs" in q]
    assert len(audits) == 1
    assert audits[0][3] == "subscription.deleted"


@pytest.mark.asyncio
async def test_user_and_bulk_endpoints_handle_use_provider_pricing_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org = uuid4()
    captured_calls: list[tuple[str, dict]] = []

    class _StubRepo:
        async def get_app_settings(self, org_id):
            return {"settings": {"default_dormant_days": 7}}

        async def update_user_profile(self, org_id, *, user_identifier, **kwargs):
            captured_calls.append(("user", {"user_identifier": user_identifier, **kwargs}))
            return {
                "user_identifier": user_identifier,
                "display_name": user_identifier,
                "team_name": "Core",
                "is_licensed": True,
                "monthly_seat_cost": 25.0,
                "seat_cost_source": "provider_subscription",
                "custom_seat_cost_override": False,
                "provider_subscriptions": [],
                "first_seen_at": None,
                "last_seen_at": None,
                "status": "active",
            }

        async def update_developer_seats(self, org_id, identifiers, **kwargs):
            captured_calls.append(("bulk", {"identifiers": identifiers, **kwargs}))
            return len(identifiers)

    monkeypatch.setattr(app.state, "analytics_repo", _StubRepo(), raising=False)
    monkeypatch.setattr(app.state, "default_org_id", org, raising=False)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as client:
        conflict_user = await client.patch(
            "/api/v1/users/dev@acme.dev",
            json={"monthly_seat_cost": 50.0, "use_provider_pricing": True},
        )
        ok_user = await client.patch(
            "/api/v1/users/dev@acme.dev",
            json={"use_provider_pricing": True},
        )
        conflict_bulk = await client.patch(
            "/api/v1/seats/bulk",
            json={"identifiers": ["dev@acme.dev"], "monthly_seat_cost": 50.0, "use_provider_pricing": True},
        )
        ok_bulk = await client.patch(
            "/api/v1/seats/bulk",
            json={"identifiers": ["dev@acme.dev"], "use_provider_pricing": True},
        )

    assert conflict_user.status_code == 422
    assert ok_user.status_code == 200
    assert ok_user.json()["profile"]["custom_seat_cost_override"] is False
    assert conflict_bulk.status_code == 422
    assert ok_bulk.status_code == 200
    assert ok_bulk.json() == {"updated": 1, "selected": 1}
    assert captured_calls[0][1]["use_provider_pricing"] is True
    assert captured_calls[0][1]["dormant_days"] == 7
    assert captured_calls[1][1]["use_provider_pricing"] is True


@pytest.mark.asyncio
async def test_seat_utilization_empty_dataset_returns_zero_totals() -> None:
    conn = _FakeConn(fetch_results=[[]])
    repo = AnalyticsRepository(_FakePool(conn))  # type: ignore[arg-type]
    result = await repo.get_seat_utilization(uuid4(), days=30, dormant_days=14)
    assert result["summary"]["licensed_seats"] == 0
    assert result["summary"]["reclaimable_monthly_usd"] == 0.0
    assert result["summary"]["total_monthly_seat_spend_usd"] == 0.0
    assert result["seats"] == []


@pytest.fixture
async def pg_subs(monkeypatch: pytest.MonkeyPatch):
    if not DATABASE_URL:
        pytest.skip("Set METIS_TEST_DATABASE_URL for PostgreSQL tests")
    schema = f"test_{uuid4().hex}"
    with psycopg.connect(DATABASE_URL, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        monkeypatch.setenv("DATABASE_URL", DATABASE_URL)
        monkeypatch.setenv("PGOPTIONS", f"-c search_path={schema} -c timezone=UTC")
        config = Config("alembic.ini")
        try:
            command.upgrade(config, "head")
            async with asyncpg.create_pool(
                DATABASE_URL,
                min_size=1,
                max_size=4,
                server_settings={"search_path": schema, "timezone": "UTC"},
            ) as pool:
                async with pool.acquire() as conn:
                    org_a = await conn.fetchval(
                        "INSERT INTO organizations (name, slug) VALUES ('Sub Org A', 'sub-org-a') RETURNING id"
                    )
                    org_b = await conn.fetchval(
                        "INSERT INTO organizations (name, slug) VALUES ('Sub Org B', 'sub-org-b') RETURNING id"
                    )
                yield pool, org_a, org_b
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


@pytest.mark.skipif(not DATABASE_URL, reason="Set METIS_TEST_DATABASE_URL for PostgreSQL tests")
@pytest.mark.asyncio
async def test_pg_provider_subscriptions_rls_seat_fees_and_model_matching(pg_subs) -> None:
    pool, org_a, org_b = pg_subs
    repo = AnalyticsRepository(pool)

    # Configure Google Pro ($300/yr = $25/mo, all models included) & Claude Code ($20/mo) in org_a
    async with tenant_connection(pool, org_a, transaction=True) as conn:
        saved_gem, prev_gem = await repo.upsert_provider_subscription(
            org_a,
            "gemini_cli",
            plan_name="Google Pro",
            seat_cost_usd=Decimal("300.00"),
            billing_cycle="annual",
            included_all_models=True,
            connection=conn,
        )
        assert prev_gem is None
        assert saved_gem["monthly_seat_cost_usd"] == 25.0

        await repo.upsert_provider_subscription(
            org_a,
            "claude_code",
            plan_name="Claude Team",
            seat_cost_usd=Decimal("20.00"),
            billing_cycle="monthly",
            included_all_models=True,
            connection=conn,
        )
        # Explicit per-model metered override must win over included_all_models=TRUE
        await repo.upsert_model_pricing(
            org_a,
            "gemini_cli",
            "gemini-2.5-pro-api",
            input_per_1m=Decimal("1.25"),
            output_per_1m=Decimal("10.00"),
            cache_write_per_1m=Decimal(0),
            cache_read_per_1m=Decimal("0.31"),
            billing_mode="per_token",
            replacement_model=None,
            connection=conn,
        )

    # Verify RLS isolation with metis_edge_runtime role across org_a and org_b
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL ROLE metis_edge_runtime")
        await conn.execute("SELECT set_config('metis.tenant_id', $1, true)", str(org_b))
        visible_to_b = await conn.fetchval(
            "SELECT COUNT(*) FROM workspace_provider_subscriptions"
        )
        assert visible_to_b == 0
        await conn.execute("SELECT set_config('metis.tenant_id', $1, true)", str(org_a))
        visible_to_a = await conn.fetchval(
            "SELECT COUNT(*) FROM workspace_provider_subscriptions"
        )
        assert visible_to_a == 2

    # Seed licensed developers and provider usage in org_a
    now = datetime.now(UTC)
    today = now.date()
    async with pool.acquire() as conn:
        await conn.executemany(
            """
            INSERT INTO seats (org_id, user_identifier, display_name, team_name, is_licensed, monthly_seat_cost, first_seen_at, last_seen_at)
            VALUES ($1, $2, $3, 'Core', TRUE, 20.00, $4, $4)
            """,
            [
                (org_a, "multi@acme.dev", "Multi User", now),
                (org_a, "metered@acme.dev", "Metered User", now),
                (org_a, "override@acme.dev", "Override User", now),
            ],
        )
        await conn.executemany(
            """
            INSERT INTO daily_user_stats (
                org_id, day, user_identifier, team_name, agent_type, model,
                request_count, input_tokens, output_tokens, cost_usd
            )
            VALUES ($1, $2, $3, 'Core', $4, $5, 5, 1000, 500, 0)
            """,
            [
                (org_a, today, "multi@acme.dev", "gemini_cli", "gemini-2.5-flash"),
                (org_a, today, "multi@acme.dev", "claude_code", "claude-sonnet-4"),
                (org_a, today, "metered@acme.dev", "opencode", "qwen-coder"),
                (org_a, today, "override@acme.dev", "claude_code", "claude-sonnet-4"),
            ],
        )
        # Seed unpriced retained api_events to verify historical recalculation with included_all_models + override
        await conn.execute(
            """
            INSERT INTO api_events (
                org_id, occurred_at, session_id, user_identifier, agent_type, model,
                event_type, input_tokens, output_tokens, cost_usd, cost_source
            )
            VALUES
                ($1, $2, 's1', 'multi@acme.dev', 'gemini_cli', 'gemini-2.5-flash', 'api_request', 1000, 500, 0, 'unavailable'),
                ($1, $2, 's2', 'multi@acme.dev', 'gemini_cli', 'gemini-2.5-pro-api', 'api_request', 1000000, 0, 0, 'unavailable')
            """,
            org_a,
            now,
        )

    # Override override@acme.dev to $75/mo
    updated = await repo.update_user_profile(
        org_a, user_identifier="override@acme.dev", monthly_seat_cost=75.0, monthly_seat_cost_set=True, actor="admin"
    )
    assert updated is not None
    assert updated["custom_seat_cost_override"] is True
    assert updated["monthly_seat_cost"] == 75.0

    # All Providers view: multi=$45 ($25+$20), metered=$0, override=$75 => total=$120
    seats_all = await repo.get_seat_utilization(org_a, days=30, dormant_days=14)
    by_user = {row["user_identifier"]: row for row in seats_all["seats"]}
    assert by_user["multi@acme.dev"]["monthly_seat_cost"] == 45.0
    assert by_user["multi@acme.dev"]["seat_cost_source"] == "provider_subscription"
    assert [p["agent_type"] for p in by_user["multi@acme.dev"]["provider_subscriptions"]] == [
        "claude_code",
        "gemini_cli",
    ]
    assert by_user["metered@acme.dev"]["monthly_seat_cost"] == 0.0
    assert by_user["override@acme.dev"]["monthly_seat_cost"] == 75.0
    assert by_user["override@acme.dev"]["seat_cost_source"] == "custom_override"
    assert seats_all["summary"]["total_monthly_seat_spend_usd"] == 120.0

    # Filtered by gemini_cli: multi=$25.00
    seats_gemini = await repo.get_seat_utilization(
        org_a, days=30, dormant_days=14, agent="gemini_cli"
    )
    gemini_multi = next(r for r in seats_gemini["seats"] if r["user_identifier"] == "multi@acme.dev")
    assert gemini_multi["monthly_seat_cost"] == 25.0
    assert [p["agent_type"] for p in gemini_multi["provider_subscriptions"]] == ["gemini_cli"]

    # Reset override back to automatic provider pricing -> drops to $20.00 (claude_code)
    reverted = await repo.update_user_profile(
        org_a, user_identifier="override@acme.dev", use_provider_pricing=True, actor="admin"
    )
    assert reverted is not None
    assert reverted["custom_seat_cost_override"] is False
    assert reverted["monthly_seat_cost"] == 20.0

    # User detail breakdown
    detail = await repo.get_user_detail(org_a, "multi@acme.dev", days=30, dormant_days=14)
    assert detail is not None
    assert detail["profile"]["monthly_seat_cost"] == 45.0
    assert len(detail["profile"]["provider_subscriptions"]) == 2

    # Pricing overview counts
    overview = await repo.get_model_pricing_overview(org_a)
    gem_overview = next(s for s in overview["provider_subscriptions"] if s["agent_type"] == "gemini_cli")
    assert gem_overview["licensed_developers"] == 1
    assert gem_overview["observed_developers"] == 1

    # Recalculate historical costs respects included_all_models + per-model per_token priority
    async with tenant_connection(pool, org_a, transaction=True) as conn:
        # Match request counts in daily_user_stats for complete_groups check
        await conn.execute(
            """
            UPDATE daily_user_stats SET request_count = 1
            WHERE org_id = $1 AND user_identifier = 'multi@acme.dev' AND agent_type = 'gemini_cli' AND model = 'gemini-2.5-flash'
            """,
            org_a,
        )
        await conn.execute(
            """
            INSERT INTO daily_user_stats (
                org_id, day, user_identifier, team_name, agent_type, model,
                request_count, input_tokens, output_tokens, cost_usd
            )
            VALUES ($1, $2, 'multi@acme.dev', 'Core', 'gemini_cli', 'gemini-2.5-pro-api', 1, 1000000, 0, 0)
            """,
            org_a,
            today,
        )
        recalc = await repo.recalculate_historical_costs(org_a, connection=conn)
        assert recalc["events_updated"] == 2

    async with pool.acquire() as conn:
        event_sources = {
            row["model"]: (row["cost_source"], float(row["cost_usd"]))
            for row in await conn.fetch(
                "SELECT model, cost_source, cost_usd FROM api_events WHERE org_id = $1", org_a
            )
        }
    assert event_sources["gemini-2.5-flash"] == ("subscription", 0.0)
    assert event_sources["gemini-2.5-pro-api"] == ("estimated", 1.25)

    # Un-materialized user (no row in seats) computes provider subscriptions & cost from telemetry
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO daily_user_stats (
                org_id, day, user_identifier, team_name, agent_type, model,
                request_count, input_tokens, output_tokens, cost_usd
            )
            VALUES ($1, $2, 'unmaterialized@acme.dev', 'Data', 'gemini_cli', 'gemini-2.5-flash', 2, 100, 50, 0)
            """,
            org_a,
            today,
        )
        await conn.execute(
            """
            INSERT INTO activity_metrics (
                org_id, occurred_at, session_id, user_identifier, team_name,
                agent_type, metric_name, value
            )
            VALUES ($1, $2, 's-unmat', 'unmaterialized@acme.dev', 'Data', 'claude_code', 'loc_added', 42)
            """,
            org_a,
            now,
        )

    unmat_detail = await repo.get_user_detail(org_a, "unmaterialized@acme.dev", days=30, dormant_days=14)
    assert unmat_detail is not None
    assert unmat_detail["profile"]["is_licensed"] is False
    assert unmat_detail["profile"]["monthly_seat_cost"] == 45.0
    assert unmat_detail["profile"]["seat_cost_source"] == "provider_subscription"
    assert [p["agent_type"] for p in unmat_detail["profile"]["provider_subscriptions"]] == [
        "claude_code",
        "gemini_cli",
    ]

    # import_roster sets custom_seat_cost_override = (monthly_seat_cost > 0)
    imported_count = await repo.import_roster(
        org_a,
        [
            {"email": "csv_override@acme.dev", "team_name": "Core", "monthly_seat_cost": 60.0},
            {"email": "csv_auto@acme.dev", "team_name": "Core", "monthly_seat_cost": 0.0},
        ],
        actor="admin",
    )
    assert imported_count == 2
    async with pool.acquire() as conn:
        override_flags = {
            r["user_identifier"]: r["custom_seat_cost_override"]
            for r in await conn.fetch(
                "SELECT user_identifier, custom_seat_cost_override FROM seats WHERE org_id = $1 AND user_identifier = ANY($2::text[])",
                org_a,
                ["csv_override@acme.dev", "csv_auto@acme.dev"],
            )
        }
    assert override_flags == {"csv_override@acme.dev": True, "csv_auto@acme.dev": False}


def test_seat_summary_csv_includes_total_monthly_seat_spend_usd() -> None:
    import csv
    import io

    from metis.analytics import exports

    data = exports._encode_csv(
        "seat-summary",
        [
            {
                "licensed_seats": 3,
                "active_7d": 2,
                "active_30d": 3,
                "dormant_seats": 1,
                "dormant_threshold_days": 14,
                "utilization_pct": 100.0,
                "reclaimable_monthly_usd": 25.0,
                "total_monthly_seat_spend_usd": 120.0,
            }
        ],
        budget=4096,
    )
    row = next(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    assert row["total_monthly_seat_spend_usd"] == "120.0"


@pytest.mark.skipif(not DATABASE_URL, reason="Set METIS_TEST_DATABASE_URL for PostgreSQL tests")
@pytest.mark.asyncio
async def test_pg_workspace_default_seat_cost_and_dormant_days(
    pg_subs, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import timedelta

    from metis.ingest.worker import IngestWorker

    pool, org_a, _ = pg_subs
    repo = AnalyticsRepository(pool)

    # Configure custom workspace defaults with no provider subscriptions
    async with tenant_connection(pool, org_a, transaction=True) as conn:
        await repo.update_app_settings(
            org_a,
            updates={"default_seat_cost_usd": 35.0, "default_dormant_days": 7},
            connection=conn,
        )

    now = datetime.now(UTC)
    ten_days_ago = now - timedelta(days=10)
    today = now.date()

    # Telemetry seat auto-discovery via IngestWorker writes default_seat_cost_usd
    worker = IngestWorker(pool)
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL ROLE metis_worker_runtime")
        assert not await conn.fetchval(
            "SELECT has_column_privilege(current_user, 'organizations', 'app_settings', 'SELECT')"
        )
        assert await conn.fetchval(
            "SELECT default_seat_cost_usd FROM metis_worker_seat_defaults WHERE id = $1", org_a
        ) == 35
        await worker._write_seats(
            conn,
            {(org_a, "discovered@acme.dev"): [None, "Platform", ten_days_ago, ten_days_ago]},
        )

    # Roster import with unset/0 cost uses default_seat_cost_usd; positive cost sets custom override
    await repo.import_roster(
        org_a,
        [
            {"email": "imported_default@acme.dev", "team_name": "Core"},
            {"email": "imported_override@acme.dev", "team_name": "Core", "monthly_seat_cost": 60.0},
        ],
        actor="admin",
    )

    # Un-materialized user with telemetry in daily_user_stats
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO daily_user_stats (
                org_id, day, user_identifier, team_name, agent_type, model,
                request_count, input_tokens, output_tokens, cost_usd
            )
            VALUES ($1, $2, 'unmat_default@acme.dev', 'Data', 'claude_code', 'claude-sonnet-4', 1, 100, 50, 0)
            """,
            org_a,
            today,
        )

    await repo.import_roster(
        org_a, [{"email": "imported_default@acme.dev", "monthly_seat_cost": 0.001}], actor="admin"
    )
    seats_report = await repo.get_seat_utilization(org_a, days=30, dormant_days=7)
    by_user = {row["user_identifier"]: row for row in seats_report["seats"]}
    assert by_user["discovered@acme.dev"]["monthly_seat_cost"] == 35.0
    assert by_user["discovered@acme.dev"]["seat_cost_source"] == "workspace_default"
    assert by_user["discovered@acme.dev"]["status"] == "dormant"
    assert by_user["imported_default@acme.dev"]["monthly_seat_cost"] == 35.0
    assert by_user["imported_default@acme.dev"]["custom_seat_cost_override"] is False
    assert by_user["imported_override@acme.dev"]["monthly_seat_cost"] == 60.0
    assert by_user["imported_override@acme.dev"]["custom_seat_cost_override"] is True

    unmat_detail = await repo.get_user_detail(org_a, "unmat_default@acme.dev", days=30, dormant_days=7)
    assert unmat_detail is not None
    assert unmat_detail["profile"]["monthly_seat_cost"] == 35.0
    assert unmat_detail["profile"]["seat_cost_source"] == "workspace_default"

    # Updating workspace default_seat_cost_usd updates un-overridden seats immediately
    async with tenant_connection(pool, org_a, transaction=True) as conn:
        await repo.update_app_settings(org_a, updates={"default_seat_cost_usd": 45.005}, connection=conn)

    seats_after = await repo.get_seat_utilization(org_a, days=30, dormant_days=7)
    assert seats_after["summary"]["total_monthly_seat_spend_usd"] == 150.02
    after_by_user = {row["user_identifier"]: row for row in seats_after["seats"]}
    assert after_by_user["discovered@acme.dev"]["monthly_seat_cost"] == 45.01
    assert after_by_user["imported_default@acme.dev"]["monthly_seat_cost"] == 45.01
    assert after_by_user["imported_override@acme.dev"]["monthly_seat_cost"] == 60.0

    # Router defaults dormant_days to workspace default_dormant_days (7) when omitted
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    monkeypatch.setattr(app.state, "analytics_repo", repo, raising=False)
    monkeypatch.setattr(app.state, "default_org_id", org_a, raising=False)
    monkeypatch.setattr(app.state, "demo_org_id", None, raising=False)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as client:
        seats_res = await client.get("/api/v1/seats")
        user_res = await client.get("/api/v1/users/discovered@acme.dev")
        edited = await client.patch("/api/v1/users/discovered@acme.dev", json={"display_name": "Example"})

    assert edited.status_code == 200
    assert edited.json()["profile"]["status"] == "dormant"

    assert seats_res.status_code == 200
    assert seats_res.json()["summary"]["dormant_threshold_days"] == 7
    assert user_res.status_code == 200
    assert user_res.json()["profile"]["monthly_seat_cost"] == 45.01
    assert user_res.json()["profile"]["status"] == "dormant"
