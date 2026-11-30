from __future__ import annotations

import os
import secrets
from datetime import UTC, datetime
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
from metis.config import settings
from metis.dashboard_security import DashboardSecurityMiddleware
from metis.db import (
    EDGE_RUNTIME_ROLE,
    WORKER_RUNTIME_ROLE,
    manage_schema_on_startup,
    run_alembic_migrations,
    validate_runtime_database,
)
from metis.ingest.worker import IngestWorker
from metis.models import ApiEvent, KeyUsageEvent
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
