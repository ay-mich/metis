from __future__ import annotations

import os
import secrets
from datetime import UTC, datetime
from urllib.parse import urlsplit
from uuid import uuid4

import asyncpg
import psycopg
import pytest
from psycopg import sql

from metis.config import settings
from metis.db import (
    EDGE_RUNTIME_ROLE,
    WORKER_RUNTIME_ROLE,
    manage_schema_on_startup,
    run_alembic_migrations,
    validate_runtime_database,
)
from metis.ingest.worker import IngestWorker
from metis.models import ApiEvent, KeyUsageEvent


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
async def test_database_roles_separate_dashboard_and_worker_access():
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
                org_id = await connection.fetchval(
                    "INSERT INTO organizations (name, slug) VALUES ('Synthetic', 'validation') RETURNING id"
                )
                key_id = await connection.fetchval(
                    """
                    INSERT INTO ingest_keys (org_id, name, key_prefix, key_hash)
                    VALUES ($1, 'Synthetic', 'test', repeat('0', 64)) RETURNING id
                    """,
                    org_id,
                )
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await connection.execute("CREATE TABLE unexpected_table (id int)")
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await connection.fetchval("SELECT count(*) FROM ingest_stream_offsets")
            finally:
                await connection.close()

            async with asyncpg.create_pool(runtime_urls[WORKER_RUNTIME_ROLE], min_size=1, max_size=1) as pool:
                worker = IngestWorker(pool)
                now = datetime.now(UTC)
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
                assert await pool.fetchval("SELECT request_count FROM ingest_key_daily_stats") == 1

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
