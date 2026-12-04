from __future__ import annotations

import os
import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import asyncpg
import httpx
import psycopg
import pytest
from fastapi import FastAPI
from psycopg import sql

from metis import oidc
from metis.analytics.repository import AnalyticsRepository
from metis.analytics.router import router
from metis.auth import _user_session_generation
from metis.config import settings
from metis.dashboard_security import DashboardSecurityMiddleware
from metis.db import (
    EDGE_RUNTIME_ROLE,
    WORKER_RUNTIME_ROLE,
    PartitionManager,
    get_default_org_id,
    manage_schema_on_startup,
    run_alembic_migrations,
    validate_runtime_database,
)
from metis.db_admin import migrate_database
from metis.ingest.worker import IngestWorker
from metis.models import ApiEvent, KeyUsageEvent, SchemaObservation, SeatPing
from metis.tenant import control_connection, tenant_connection


def test_shared_mode_runs_database_maintenance_in_separate_jobs(monkeypatch):
    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "metis_manage_schema", None)
    assert not manage_schema_on_startup()
    monkeypatch.setattr(settings, "metis_manage_schema", True)
    with pytest.raises(RuntimeError, match="separate jobs"):
        manage_schema_on_startup()


async def test_validate_runtime_database_rejects_disallowed_runtime_role() -> None:
    class _FakeConn:
        def __init__(self, results: list[bool]) -> None:
            self._results = iter(results)
            self.calls: list[tuple[str, tuple]] = []

        async def fetchval(self, sql_text: str, *args):
            self.calls.append((sql_text, args))
            return next(self._results)

    conn = _FakeConn([False, True, True])
    with pytest.raises(RuntimeError, match="must not inherit metis_edge_runtime"):
        await validate_runtime_database(conn, (WORKER_RUNTIME_ROLE,))
    assert "pg_read_all_data" in conn.calls[0][0]
    assert conn.calls[2][1] == ([EDGE_RUNTIME_ROLE],)


@pytest.mark.skipif(not os.getenv("METIS_TEST_DATABASE_URL"), reason="Requires disposable PostgreSQL")
async def test_database_migrate_initializes_default_workspace_before_worker_start(monkeypatch):
    server_url = os.environ["METIS_TEST_DATABASE_URL"]
    database = f"metis_initialize_{uuid4().hex}"
    database_url = urlsplit(server_url)._replace(path=f"/{database}").geturl()
    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "default_org_slug", "bootstrap-test")
    monkeypatch.setattr(settings, "default_org_name", "Bootstrap test")
    monkeypatch.setattr(settings, "initial_ingest_key", "the migration command must not register this")

    with psycopg.connect(server_url, autocommit=True) as catalog:
        catalog.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        try:
            await migrate_database(database_url)
            async with asyncpg.create_pool(
                database_url, min_size=1, max_size=1, server_settings={"role": WORKER_RUNTIME_ROLE},
            ) as worker_pool:
                org_id = await get_default_org_id(worker_pool)

            async with asyncpg.create_pool(database_url, min_size=1, max_size=1) as owner_pool:
                assert await owner_pool.fetchval("SELECT name FROM organizations WHERE id = $1", org_id) == "Bootstrap test"
                await owner_pool.execute("UPDATE organizations SET name = 'Renamed' WHERE id = $1", org_id)
                await migrate_database(database_url)
                assert await owner_pool.fetchval("SELECT name FROM organizations WHERE id = $1", org_id) == "Renamed"
                assert await owner_pool.fetchval("SELECT count(*) FROM organizations") == 1
                assert await owner_pool.fetchval("SELECT count(*) FROM ingest_keys") == 0
        finally:
            catalog.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(database)))


@pytest.mark.skipif(not os.getenv("METIS_TEST_DATABASE_URL"), reason="Requires disposable PostgreSQL")
async def test_database_roles_separate_dashboard_and_worker_access(monkeypatch):
    server_url = os.environ["METIS_TEST_DATABASE_URL"]
    suffix = uuid4().hex
    database = f"metis_security_{suffix}"
    edge_login = f"edge_{suffix}"
    worker_login = f"worker_{suffix}"
    database_url = urlsplit(server_url)._replace(path=f"/{database}").geturl()
    with psycopg.connect(server_url, autocommit=True) as catalog:
        catalog.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        try:
            run_alembic_migrations(database_url)
            runtime_urls = {}
            for login, role in ((edge_login, EDGE_RUNTIME_ROLE), (worker_login, WORKER_RUNTIME_ROLE)):
                password = secrets.token_hex(24)
                catalog.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(login), sql.Literal(password),
                ))
                catalog.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(role), sql.Identifier(login)))
                url = urlsplit(database_url)
                host = url.netloc.rsplit("@", 1)[-1]
                runtime_urls[role] = url._replace(netloc=f"{login}:{password}@{host}").geturl()

            connection = await asyncpg.connect(database_url)
            try:
                with pytest.raises(RuntimeError, match="unprivileged"):
                    await validate_runtime_database(connection, (EDGE_RUNTIME_ROLE,))
            finally:
                await connection.close()

            connection = await asyncpg.connect(runtime_urls[EDGE_RUNTIME_ROLE])
            try:
                await validate_runtime_database(connection, (EDGE_RUNTIME_ROLE,))
                assert await connection.fetchval("SELECT count(*) FROM dashboard_sessions") == 0
                async with connection.transaction():
                    await connection.execute("SELECT set_config('metis.control_plane', 'on', true)")
                    org_id = await connection.fetchval(
                        "INSERT INTO organizations (name, slug) VALUES ('Synthetic', 'validation') RETURNING id"
                    )
                    org_b = await connection.fetchval(
                        "INSERT INTO organizations (name, slug) VALUES ('Tenant B', 'tenant-b') RETURNING id"
                    )
                    key_id = await connection.fetchval(
                        """
                        INSERT INTO ingest_keys (org_id, name, key_prefix, key_hash)
                        VALUES ($1, 'Synthetic', 'test', repeat('0', 64)) RETURNING id
                        """,
                        org_id,
                    )
                assert await connection.fetchval("SELECT count(*) FROM organizations") == 0
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await connection.execute(
                        "INSERT INTO seats (org_id, user_identifier) VALUES ($1, 'unscoped')", org_id
                    )
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await connection.execute("CREATE TABLE unexpected_table (id int)")
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await connection.fetchval("SELECT count(*) FROM ingest_stream_offsets")

                # Verify PostgreSQL Row-Level Security isolates two tenants under metis_edge_runtime
                for org, user, team in ((org_id, "a@acme.dev", "Core"), (org_b, "b@beta.dev", "Platform")):
                    async with connection.transaction():
                        await connection.execute("SELECT set_config('metis.tenant_id', $1, true)", str(org))
                        await connection.execute(
                            "INSERT INTO seats (org_id, user_identifier, team_name) VALUES ($1, $2, $3)",
                            org, user, team,
                        )
                async with connection.transaction():
                    await connection.execute("SELECT set_config('metis.tenant_id', $1, true)", str(org_id))
                    visible = await connection.fetch("SELECT user_identifier FROM seats")
                    assert [r["user_identifier"] for r in visible] == ["a@acme.dev"]
                    with pytest.raises(asyncpg.InsufficientPrivilegeError):
                        async with connection.transaction():
                            await connection.execute(
                                "INSERT INTO seats (org_id, user_identifier) VALUES ($1, 'other-workspace')",
                                org_b,
                            )
                assert await connection.fetchval("SELECT count(*) FROM seats") == 0
            finally:
                await connection.close()

            now = datetime.now(UTC)
            with monkeypatch.context() as configured:
                configured.setattr(settings, "deployment_mode", "shared")
                configured.setattr(settings, "auth_mode", "oidc")
                configured.setattr(settings, "public_url", "https://metis.example.test")
                configured.setattr(settings, "session_secret", "test-dashboard-session-secret-481753")
                configured.setattr(settings, "oidc_bootstrap_owner_email", "owner@acme.dev")

                async def discovery(issuer):
                    return {"authorization_endpoint": "https://provider.example.test/authorize"}

                async def verified_user(**kwargs):
                    return oidc.OidcUserInfo("fixture-owner", "owner@acme.dev", True, "Owner")

                configured.setattr(oidc, "discover_oidc_config", discovery)
                configured.setattr(oidc, "exchange_code_and_fetch_userinfo", verified_user)
                async with asyncpg.create_pool(runtime_urls[EDGE_RUNTIME_ROLE], min_size=1, max_size=1) as pool:
                    async with control_connection(pool, transaction=True) as conn:
                        user_id = await conn.fetchval(
                            "INSERT INTO users (email) VALUES ('owner@beta.dev') RETURNING id"
                        )
                        await conn.execute(
                            "INSERT INTO org_memberships (org_id, user_id, role) VALUES ($1, $2, 'owner')",
                            org_b, user_id,
                        )
                    app = FastAPI()
                    app.add_middleware(DashboardSecurityMiddleware)
                    app.include_router(router)
                    app.include_router(oidc.router)
                    app.state.pool = pool
                    app.state.analytics_repo = AnalyticsRepository(pool)
                    app.state.default_org_id = org_id
                    async with httpx.AsyncClient(
                        transport=httpx.ASGITransport(app=app), base_url=settings.public_url,
                    ) as client:
                        started = await client.get("/api/v1/auth/oidc/start")
                        state = parse_qs(urlsplit(started.headers["location"]).query)["state"][0]
                        callback = await client.get("/api/v1/auth/oidc/callback", params={
                            "state": state, "code": "fixture",
                        })
                        assert callback.status_code == 302
                        assert (await client.get("/api/v1/teams")).json() == {"teams": ["Core"]}
                        denied = await client.get("/api/v1/teams", headers={"X-Metis-Workspace": "tenant-b"})
                        assert denied.status_code == 403
                    assert await pool.fetchval("SELECT count(*) FROM seats") == 0
                    await IngestWorker(pool).flush_key_usage([
                        KeyUsageEvent(key_id, org_id, now, "logs", 200, 1, 30, 1, False),
                    ])
                    async with tenant_connection(pool, org_id) as conn:
                        assert await conn.fetchval("SELECT request_count FROM ingest_key_daily_stats") == 1

            async with asyncpg.create_pool(runtime_urls[WORKER_RUNTIME_ROLE], min_size=1, max_size=1) as pool:
                worker = IngestWorker(pool)
                await worker.flush_batch([
                    ApiEvent(
                        org_id=org_id, occurred_at=now, session_id="test-session", user_identifier="test-user",
                        account_uuid=None, team_name="Test", agent_type="claude_code", client_surface="cli",
                        client_version=None, model="unpriced", event_type="api_request", input_tokens=1,
                        output_tokens=1, cache_read_tokens=0, cache_creation_tokens=0, cost_usd=None, duration_ms=1,
                        event_id=bytes(32),
                    ),
                ])
                await worker.flush_key_usage([
                    KeyUsageEvent(key_id, org_id, now, "logs", 200, 1, 30, 1, False),
                ])
                assert await pool.fetchval("SELECT request_count FROM daily_user_stats") == 1
                assert await pool.fetchval("SELECT request_count FROM ingest_key_daily_stats") == 2

            connection = await asyncpg.connect(runtime_urls[WORKER_RUNTIME_ROLE])
            try:
                await validate_runtime_database(connection, (WORKER_RUNTIME_ROLE,))
                with pytest.raises(RuntimeError, match="must inherit"):
                    await validate_runtime_database(connection, (EDGE_RUNTIME_ROLE,))
                assert await connection.fetchval("SELECT count(*) FROM ingest_stream_offsets") == 0
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await connection.fetchval("SELECT count(*) FROM dashboard_sessions")
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await connection.fetchval("SELECT key_hash FROM ingest_keys")
            finally:
                await connection.close()
        finally:
            catalog.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(database)))
            for login in (edge_login, worker_login):
                catalog.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(login)))


@pytest.mark.skipif(not os.getenv("METIS_TEST_DATABASE_URL"), reason="Requires disposable PostgreSQL")
async def test_pg_current_rls_maintenance_and_worker_seat_discovery(monkeypatch):
    server_url = os.environ["METIS_TEST_DATABASE_URL"]
    suffix = uuid4().hex
    database = f"metis_rls_{suffix}"
    owner_login = f"owner_{suffix}"
    edge_login = f"edge_{suffix}"
    worker_login = f"worker_{suffix}"
    database_url = urlsplit(server_url)._replace(path=f"/{database}").geturl()

    with psycopg.connect(server_url, autocommit=True) as catalog:
        owner_pw = secrets.token_hex(24)
        catalog.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS").format(
                sql.Identifier(owner_login),
                sql.Literal(owner_pw),
            )
        )
        catalog.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(sql.Identifier(database), sql.Identifier(owner_login)))

        url = urlsplit(database_url)
        host = url.netloc.rsplit("@", 1)[-1]
        owner_url = url._replace(netloc=f"{owner_login}:{owner_pw}@{host}").geturl()

        try:
            # Run the current migration chain as a non-superuser database owner.
            run_alembic_migrations(owner_url)

            runtime_urls = {}
            for login, role in ((edge_login, EDGE_RUNTIME_ROLE), (worker_login, WORKER_RUNTIME_ROLE)):
                password = secrets.token_hex(24)
                catalog.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        sql.Identifier(login),
                        sql.Literal(password),
                    )
                )
                catalog.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(role), sql.Identifier(login)))
                runtime_urls[role] = url._replace(netloc=f"{login}:{password}@{host}").geturl()

            # Verify FORCE ROW LEVEL SECURITY remains active on content_captures.
            async with asyncpg.create_pool(owner_url, min_size=1, max_size=2) as owner_pool:
                async with owner_pool.acquire() as conn:
                    rls_rows = await conn.fetch(
                        """
                        SELECT relname, relrowsecurity, relforcerowsecurity
                        FROM pg_class
                        WHERE relname = ANY($1::text[])
                        """,
                        [
                            "content_captures",
                            "genai_metric_points",
                            "otlp_schema_observations",
                            "platform_auth_events",
                            "platform_http_hourly",
                            "platform_pipeline_hourly",
                            "platform_dlq_events",
                            "platform_instance_snapshots",
                        ],
                    )
                    rls_by_table = {r["relname"]: (r["relrowsecurity"], r["relforcerowsecurity"]) for r in rls_rows}
                    assert rls_by_table["content_captures"] == (True, True)
                    assert rls_by_table["genai_metric_points"] == (True, True)
                    assert rls_by_table["otlp_schema_observations"] == (True, True)
                    for tbl in (
                        "platform_auth_events",
                        "platform_http_hourly",
                        "platform_pipeline_hourly",
                        "platform_dlq_events",
                        "platform_instance_snapshots",
                    ):
                        assert rls_by_table[tbl][0] is True

                    org_a = await conn.fetchval(
                        "INSERT INTO organizations (name, slug, privacy_mode, content_retention_days) "
                        "VALUES ('Org A', 'org-a', 'full_capture', 7) RETURNING id"
                    )
                    org_b = await conn.fetchval(
                        "INSERT INTO organizations (name, slug, privacy_mode, content_retention_days) "
                        "VALUES ('Org B', 'org-b', 'full_capture', 7) RETURNING id"
                    )

                    # Fail-closed check under FORCE ROW LEVEL SECURITY even as non-superuser owner
                    with pytest.raises(asyncpg.InsufficientPrivilegeError):
                        await conn.execute(
                            """
                            INSERT INTO content_captures (
                                org_id, occurred_at, session_id, user_identifier, capture_type, prompt_text
                            )
                            VALUES ($1, NOW(), 's0', 'u@acme.dev', 'prompt', 'unscoped')
                            """,
                            org_a,
                        )

                    old_ts = datetime.now(UTC) - timedelta(days=10)
                    expired_metric_ts = datetime.now(UTC) - timedelta(days=120)
                    recent_ts = datetime.now(UTC) - timedelta(days=1)
                    async with conn.transaction():
                        await conn.execute("SELECT set_config('metis.control_plane', 'on', true)")
                        await conn.execute(
                            """
                            INSERT INTO genai_metric_points (
                                org_id, occurred_at, started_at, series_id, agent_type, team_name,
                                model, metric_name, source_metric, cumulative, total, bounds, bucket_counts
                            )
                            VALUES
                                ($1, $2, $2, '\\x01'::bytea, 'claude_code', 'Core', 'claude-sonnet-4', 'm.old', 'src.old', TRUE, 1.0, '{}', '{}'),
                                ($1, $3, $3, '\\x02'::bytea, 'claude_code', 'Core', 'claude-sonnet-4', 'm.new', 'src.new', TRUE, 2.0, '{}', '{}')
                            """,
                            org_a,
                            expired_metric_ts,
                            recent_ts,
                        )
                        await conn.execute(
                            """
                            INSERT INTO otlp_schema_observations (
                                org_id, agent_type, signal, item_name, attr_key, temporality, status, seen_count, last_seen_at
                            )
                            VALUES
                                ($1, 'claude_code', 'metrics', 'obs.old', 'k', '', 'unmapped', 1, $2),
                                ($1, 'claude_code', 'metrics', 'obs.new', 'k', '', 'unmapped', 1, $3)
                            """,
                            org_a,
                            expired_metric_ts,
                            recent_ts,
                        )
                        await conn.executemany(
                            """
                            INSERT INTO content_captures (
                                org_id, occurred_at, session_id, user_identifier, capture_type, prompt_text
                            )
                            VALUES ($1, $2, $3, 'u@acme.dev', 'prompt', 'hello')
                            """,
                            [
                                (org_a, old_ts, "s-old"),
                                (org_a, recent_ts, "s-new"),
                                (org_b, recent_ts, "s-b"),
                            ],
                        )
                        await conn.execute(
                            """
                            INSERT INTO platform_auth_events (org_id, occurred_at, event_type, actor)
                            VALUES ($1, $2, 'login_success', 'alice'), ($3, $4, 'login_failure', 'bob')
                            """,
                            org_a,
                            datetime.now(UTC) - timedelta(days=45),
                            org_b,
                            recent_ts,
                        )
                        await conn.execute(
                            """
                            INSERT INTO platform_http_hourly (org_id, bucket_hour, route_group, request_count)
                            VALUES ($1, $2, 'analytics_api', 5), ($3, $4, 'analytics_api', 7)
                            """,
                            org_a,
                            recent_ts.replace(minute=0, second=0, microsecond=0),
                            org_b,
                            recent_ts.replace(minute=0, second=0, microsecond=0),
                        )
                        await conn.execute(
                            """
                            INSERT INTO platform_pipeline_hourly (org_id, bucket_hour, ingest_backend, messages_received)
                            VALUES ($1, $2, 'memory', 10)
                            """,
                            org_a,
                            recent_ts.replace(minute=0, second=0, microsecond=0),
                        )
                        await conn.execute(
                            """
                            INSERT INTO platform_dlq_events (
                                org_id, occurred_at, source_topic, source_partition, source_offset, error_type, signal
                            )
                            VALUES ($1, $2, 'metis.ingest.usage', 3, 99, 'InvalidOtlp', 'logs')
                            """,
                            org_a,
                            recent_ts,
                        )
                        await conn.execute(
                            """
                            INSERT INTO platform_instance_snapshots (org_id, captured_at, memory_rss_mb)
                            VALUES ($1, $2, 128.0)
                            """,
                            org_a,
                            recent_ts,
                        )

                # Non-superuser owner runs PartitionManager.drop_expired_partitions (must succeed via set_config)
                await PartitionManager(owner_pool).drop_expired_partitions()
                async with owner_pool.acquire() as conn, conn.transaction():
                    await conn.execute("SELECT set_config('metis.control_plane', 'on', true)")
                    remaining_captures = await conn.fetchval(
                        "SELECT COUNT(*) FROM content_captures WHERE org_id = $1", org_a
                    )
                    assert remaining_captures == 1
                    remaining_auth = await conn.fetchval(
                        "SELECT COUNT(*) FROM platform_auth_events WHERE org_id = $1", org_a
                    )
                    assert remaining_auth == 0
                    remaining_metrics = await conn.fetch(
                        "SELECT metric_name FROM genai_metric_points WHERE org_id = $1", org_a
                    )
                    assert [r["metric_name"] for r in remaining_metrics] == ["m.new"]
                    remaining_obs = await conn.fetch(
                        "SELECT item_name FROM otlp_schema_observations WHERE org_id = $1", org_a
                    )
                    assert [r["item_name"] for r in remaining_obs] == ["obs.new"]

            # Verify metis_edge_runtime RLS isolation across platform_* + content_captures + repository methods
            async with asyncpg.create_pool(runtime_urls[EDGE_RUNTIME_ROLE], min_size=1, max_size=2) as edge_pool:
                async with edge_pool.acquire() as conn:
                    for tbl in (
                        "content_captures",
                        "platform_auth_events",
                        "platform_http_hourly",
                        "platform_pipeline_hourly",
                        "platform_dlq_events",
                        "platform_instance_snapshots",
                    ):
                        assert await conn.fetchval(f"SELECT COUNT(*) FROM {tbl}") == 0

                    async with conn.transaction():
                        await conn.execute("SELECT set_config('metis.tenant_id', $1, true)", str(org_a))
                        assert await conn.fetchval("SELECT COUNT(*) FROM content_captures") == 1
                        assert await conn.fetchval("SELECT COUNT(*) FROM platform_http_hourly") == 1
                        assert await conn.fetchval("SELECT COUNT(*) FROM platform_pipeline_hourly") == 1
                        assert await conn.fetchval("SELECT COUNT(*) FROM platform_dlq_events") == 1
                        assert await conn.fetchval("SELECT COUNT(*) FROM platform_instance_snapshots") == 1

                    async with conn.transaction():
                        await conn.execute("SELECT set_config('metis.tenant_id', $1, true)", str(org_b))
                        assert await conn.fetchval("SELECT COUNT(*) FROM platform_pipeline_hourly") == 0
                        assert await conn.fetchval("SELECT COUNT(*) FROM platform_dlq_events") == 0
                        assert await conn.fetchval("SELECT COUNT(*) FROM platform_auth_events") == 1

                # Verify get_platform_health(include_snapshots=False, include_dlq_internals=False),
                # get_audit_logs sorting, and get_user_events offset >= total > 0 on live PG
                with monkeypatch.context() as configured:
                    configured.setattr(settings, "deployment_mode", "shared")
                    repo = AnalyticsRepository(edge_pool)
                    health_redacted = await repo.get_platform_health(
                        org_a,
                        days=30,
                        include_snapshots=False,
                        include_dlq_internals=False,
                    )
                    assert health_redacted["snapshots"] == []
                    assert len(health_redacted["dlq_events"]) == 1
                    assert health_redacted["dlq_events"][0]["source_topic"] is None
                    assert health_redacted["dlq_events"][0]["source_partition"] is None
                    assert health_redacted["dlq_events"][0]["source_offset"] is None

                    health_full = await repo.get_platform_health(
                        org_a,
                        days=30,
                        include_snapshots=True,
                        include_dlq_internals=True,
                    )
                    assert len(health_full["snapshots"]) == 1
                    assert health_full["dlq_events"][0]["source_topic"] == "metis.ingest.usage"
                    assert health_full["dlq_events"][0]["source_partition"] == 3
                    assert health_full["dlq_events"][0]["source_offset"] == 99

                    async with tenant_connection(edge_pool, org_a, transaction=True) as conn:
                        await repo.record_audit_log(
                            org_id=org_a,
                            actor="zoe@acme.dev",
                            category="provider",
                            action="provider.added",
                            entity_type="provider",
                            entity_id="codex",
                            summary="Added codex",
                            connection=conn,
                        )
                        await repo.record_audit_log(
                            org_id=org_a,
                            actor="alice@acme.dev",
                            category="account",
                            action="account.updated",
                            entity_type="seat",
                            entity_id="dev@acme.dev",
                            summary="Updated dev",
                            connection=conn,
                        )
                    sorted_logs = await repo.get_audit_logs(
                        org_a, days=30, sort_by="actor", sort_dir="asc"
                    )
                    assert [c["actor"] for c in sorted_logs["changes"]] == [
                        "alice@acme.dev",
                        "zoe@acme.dev",
                    ]

            # Verify metis_worker_runtime can read org_subscriptions(org_id, plan, seat_limit, status)
            # and enforces effective seat limits when BILLING_ENABLED=True
            async with (
                asyncpg.create_pool(owner_url, min_size=1, max_size=1) as owner_pool,
                owner_pool.acquire() as conn,
            ):
                await conn.execute(
                    """
                    INSERT INTO org_subscriptions (org_id, plan, status, seat_limit)
                    VALUES ($1, 'enterprise', 'canceled', NULL),
                           ($2, 'enterprise', 'active', NULL)
                    """,
                    org_a,
                    org_b,
                )

            async with asyncpg.create_pool(runtime_urls[WORKER_RUNTIME_ROLE], min_size=1, max_size=2) as worker_pool:
                with monkeypatch.context() as configured:
                    configured.setattr(settings, "billing_enabled", True)
                    worker = IngestWorker(worker_pool)
                    now = datetime.now(UTC)
                    batch = [
                        SeatPing(
                            org_id=org_a,
                            occurred_at=now,
                            user_identifier=f"canceled-{i}@acme.dev",
                            account_uuid=None,
                            team_name="Core",
                        )
                        for i in range(1, 7)
                    ] + [
                        SeatPing(
                            org_id=org_b,
                            occurred_at=now,
                            user_identifier=f"ent-{i}@beta.dev",
                            account_uuid=None,
                            team_name="Core",
                        )
                        for i in range(1, 7)
                    ] + [
                        ApiEvent(
                            org_id=org_a,
                            occurred_at=now,
                            session_id="s-events",
                            user_identifier="canceled-1@acme.dev",
                            account_uuid=None,
                            team_name="Core",
                            agent_type="claude_code",
                            client_surface="cli",
                            client_version=None,
                            model="unpriced",
                            event_type="api_request",
                            input_tokens=10,
                            output_tokens=5,
                            cache_read_tokens=0,
                            cache_creation_tokens=0,
                            cost_usd=None,
                            duration_ms=50,
                            event_id=b"ev" * 16,
                        )
                    ]
                    await worker.flush_batch(batch)

                    seats_a = {
                        r["user_identifier"]: r["is_licensed"]
                        for r in await worker_pool.fetch(
                            "SELECT user_identifier, is_licensed FROM seats WHERE org_id = $1", org_a
                        )
                    }
                    seats_b = {
                        r["user_identifier"]: r["is_licensed"]
                        for r in await worker_pool.fetch(
                            "SELECT user_identifier, is_licensed FROM seats WHERE org_id = $1", org_b
                        )
                    }
                    assert sum(1 for v in seats_a.values() if v) == 5
                    assert seats_a["canceled-6@acme.dev"] is False
                    assert all(seats_b[f"ent-{i}@beta.dev"] is True for i in range(1, 7))

            # Verify get_user_events keeps total accurate when offset >= total > 0,
            # metis_edge_runtime can flush otlp_schema_observations (migration 0025),
            # and GET/PATCH /api/v1/auth/me obey metis_edge_runtime RLS in shared mode
            async with asyncpg.create_pool(runtime_urls[EDGE_RUNTIME_ROLE], min_size=1, max_size=2) as edge_pool:
                with monkeypatch.context() as configured:
                    configured.setattr(settings, "deployment_mode", "shared")
                    configured.setattr(settings, "auth_mode", "oidc")
                    configured.setattr(settings, "public_url", "https://metis.example.test")
                    configured.setattr(settings, "session_secret", "test-dashboard-session-secret-481753")
                    configured.setattr(settings, "metis_demo_mode", True)

                    repo = AnalyticsRepository(edge_pool)
                    paged = await repo.get_user_events(
                        org_a, "canceled-1@acme.dev", days=30, limit=10, offset=50
                    )
                    assert paged["total"] == 1
                    assert paged["events"] == []

                    # Migration 0025: metis_edge_runtime writes & reads otlp_schema_observations under tenant RLS
                    edge_worker = IngestWorker(edge_pool)
                    await edge_worker.flush_schema_observations([
                        SchemaObservation(
                            org_id=org_a,
                            signal="metrics",
                            item_name="edge.custom.metric",
                            attr_key="model",
                            agent_type="claude_code",
                        )
                    ])
                    async with tenant_connection(edge_pool, org_a) as conn:
                        obs_a = await conn.fetch(
                            "SELECT item_name FROM otlp_schema_observations WHERE item_name = 'edge.custom.metric'"
                        )
                        assert len(obs_a) == 1
                    async with tenant_connection(edge_pool, org_b) as conn:
                        obs_b = await conn.fetch(
                            "SELECT item_name FROM otlp_schema_observations WHERE item_name = 'edge.custom.metric'"
                        )
                        assert obs_b == []

                    # GET & PATCH /api/v1/auth/me under metis_edge_runtime RLS
                    async with control_connection(edge_pool, transaction=True) as conn:
                        multi_uid = await conn.fetchval(
                            """
                            INSERT INTO users (email, display_name, auth_provider, provider_issuer, provider_subject, email_verified)
                            VALUES ('multi@acme.dev', 'Multi User', 'oidc', 'https://issuer.test', 'sub-multi', TRUE)
                            RETURNING id
                            """
                        )
                        await conn.execute(
                            "INSERT INTO org_memberships (org_id, user_id, role) VALUES ($1, $2, 'owner'), ($3, $2, 'admin')",
                            org_a, multi_uid, org_b,
                        )
                        solo_uid = await conn.fetchval(
                            """
                            INSERT INTO users (email, display_name, auth_provider, provider_issuer, provider_subject, email_verified)
                            VALUES ('solo@acme.dev', 'Solo User', 'oidc', 'https://issuer.test', 'sub-solo', TRUE)
                            RETURNING id
                            """
                        )

                    app = FastAPI()
                    app.add_middleware(DashboardSecurityMiddleware)
                    app.include_router(router)
                    app.state.pool = edge_pool
                    app.state.analytics_repo = repo
                    app.state.default_org_id = org_a
                    app.state.demo_org_id = uuid4()

                    multi_token = f"tok_{multi_uid.hex}_123456"
                    solo_token = f"tok_{solo_uid.hex}_123456"
                    async with control_connection(edge_pool, transaction=True) as conn:
                        from metis.db import hash_api_key

                        for uid, tok in ((multi_uid, multi_token), (solo_uid, solo_token)):
                            await conn.execute(
                                """
                                INSERT INTO dashboard_sessions (
                                    token_hash, org_id, role, credential_generation,
                                    user_id, auth_method, expires_at
                                )
                                VALUES ($1, $2, 'admin', $3, $4, 'oidc', NOW() + INTERVAL '1 hour')
                                """,
                                hash_api_key(tok),
                                org_a,
                                _user_session_generation(uid),
                                uid,
                            )

                    csrf_headers = {"Origin": "https://metis.example.test", "X-Metis-CSRF": "1"}
                    async with httpx.AsyncClient(
                        transport=httpx.ASGITransport(app=app), base_url=settings.public_url,
                    ) as client:
                        me_res = await client.get("/api/v1/auth/me", cookies={"metis_session": multi_token})
                        assert me_res.status_code == 200
                        assert {w["slug"] for w in me_res.json()["workspaces"]} == {"org-a", "org-b"}

                        patch_b = await client.patch(
                            "/api/v1/auth/me",
                            json={"display_name": "Multi B"},
                            headers={**csrf_headers, "X-Metis-Workspace": "org-b"},
                            cookies={"metis_session": multi_token},
                        )
                        assert patch_b.status_code == 200
                        assert patch_b.json()["user"]["display_name"] == "Multi B"

                        patch_demo = await client.patch(
                            "/api/v1/auth/me",
                            json={"display_name": "Multi Primary"},
                            headers={**csrf_headers, "X-Metis-Workspace": "demo"},
                            cookies={"metis_session": multi_token},
                        )
                        assert patch_demo.status_code == 200

                        patch_solo = await client.patch(
                            "/api/v1/auth/me",
                            json={"display_name": "Solo Renamed"},
                            headers={**csrf_headers, "X-Metis-Workspace": "org-b"},
                            cookies={"metis_session": solo_token},
                        )
                        assert patch_solo.status_code == 200

                    async with tenant_connection(edge_pool, org_b) as conn:
                        logs_b = await conn.fetch(
                            "SELECT entity_id, summary FROM audit_logs WHERE action = 'profile.updated'"
                        )
                        assert [r["entity_id"] for r in logs_b] == ["multi@acme.dev"]
                    async with tenant_connection(edge_pool, org_a) as conn:
                        logs_a = await conn.fetch(
                            "SELECT entity_id FROM audit_logs WHERE action = 'profile.updated'"
                        )
                        assert [r["entity_id"] for r in logs_a] == ["multi@acme.dev"]
                        assert "solo@acme.dev" not in [r["entity_id"] for r in logs_a]
        finally:
            catalog.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(database)))
            for login in (edge_login, worker_login, owner_login):
                catalog.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(login)))
