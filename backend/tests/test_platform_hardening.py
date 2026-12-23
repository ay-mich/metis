from __future__ import annotations

import asyncio
import io
import json
import logging
import socket
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest

from metis.auth import (
    DASHBOARD_SESSION_COOKIE,
    _session_generation,
    _user_session_generation,
)
from metis.cloud.billing import SeatLimitExceededError
from metis.config import settings
from metis.db import PartitionManager, hash_api_key
from metis.logging_config import configure_logging
from metis.main import app, seat_limit_exceeded
from metis.platform_telemetry import (
    PlatformTelemetryCollector,
    collect_live_runtime,
    collect_workspace_runtime,
    render_prometheus_metrics,
)
from metis.worker_main import _start_worker_health_server

DASHBOARD = "https://metis.example.test"
SESSION_SECRET = "platform-hardening-session-secret-0123456789"
ADMIN_PW = "platform-admin-pw-fixture-99"
VIEWER_PW = "platform-viewer-pw-fixture-88"

REDACTED_RUNTIME_FIELDS = (
    "python_version",
    "started_at",
    "process_uptime_sec",
    "memory_rss_mb",
    "cpu_user_sec",
    "cpu_sys_sec",
    "ingest_backend",
    "run_mode",
    "db_ping_ms",
    "db_size_bytes",
    "db_pool_size",
    "db_pool_in_use",
    "db_pool_free",
    "db_pool_max",
    "queue_depth",
    "queue_capacity",
    "uses_stream",
    "stream_connected",
    "worker_state",
    "oldest_unprocessed_event_age_sec",
    "events_topic",
    "usage_topic",
    "metrics_topic",
    "content_topic",
    "dlq_topic",
)


class _StubPool:
    def __init__(self, default_org_id: UUID, *, db_fail: bool = False) -> None:
        self.default_org_id = default_org_id
        self.db_fail = db_fail
        self.sessions: dict[tuple[UUID, str], dict] = {}
        self.memberships: dict[tuple[UUID, UUID], tuple[str, str]] = {}
        self.executed: list[tuple[str, tuple]] = []

    @asynccontextmanager
    async def acquire(self, timeout: float | None = None):
        if self.db_fail:
            raise OSError("db unreachable")
        yield self

    @asynccontextmanager
    async def transaction(self):
        yield self

    def get_size(self) -> int:
        return 6

    def get_idle_size(self) -> int:
        return 4

    def get_max_size(self) -> int:
        return 15

    def add_oidc_session(self, user_id: UUID, email: str, org_id: UUID, slug: str, role: str) -> str:
        token = f"oidc_{user_id.hex}_12345"
        assert len(token) == 43
        self.memberships[(org_id, user_id)] = (role, slug)
        self.sessions[(self.default_org_id, hash_api_key(token))] = {
            "role": "admin",
            "credential_generation": _user_session_generation(user_id),
            "user_id": user_id,
            "auth_method": "oidc",
            "email": email,
            "display_name": email,
            "expires_at": datetime.now(UTC) + timedelta(hours=1),
        }
        return token

    def add_password_session(self, role: str) -> str:
        token = f"pw_{role[:3]}_{uuid4().hex}"[:43]
        if len(token) < 43:
            token = token.ljust(43, "x")
        self.sessions[(self.default_org_id, hash_api_key(token))] = {
            "role": role,
            "credential_generation": _session_generation(role),  # type: ignore[arg-type]
            "user_id": None,
            "auth_method": "password",
            "email": None,
            "display_name": None,
            "expires_at": datetime.now(UTC) + timedelta(hours=1),
        }
        return token

    async def fetchval(self, sql: str, *args):
        if "pg_database_size" in sql:
            return 1024 * 1024
        if sql.strip() == "SELECT 1":
            return 1
        return None

    async def fetch(self, sql: str, *args):
        if "lock_platform_telemetry_orgs" in sql:
            return [{"id": org_id} for org_id in args[0]]
        if "pg_stat_user_tables" in sql:
            return [{"table_name": "api_events", "total_bytes": 4096, "approx_rows": 12}]
        return []

    async def fetchrow(self, sql: str, *args):
        if "FROM dashboard_sessions" in sql:
            org_id, token_hash = args
            row = self.sessions.get((org_id, token_hash))
            return row if row and row["expires_at"] > datetime.now(UTC) else None
        if "FROM org_memberships m" in sql:
            user_id = args[0]
            for (oid, uid), (role, slug) in self.memberships.items():
                if uid == user_id:
                    return {"org_id": oid, "role": role, "slug": slug}
        return None

    async def execute(self, sql: str, *args):
        self.executed.append((sql, args))
        return "DELETE 1"


    async def executemany(self, sql: str, records):
        self.executed.append((sql, tuple(records)))


class _StubAnalyticsRepo:
    def __init__(self) -> None:
        self.last_health_kwargs: dict = {}
        self.last_audit_kwargs: dict = {}

    async def get_app_settings(self, _org_id: UUID) -> dict:
        return {"settings": {"timezone": "UTC"}}

    async def get_platform_health(
        self,
        org_id: UUID,
        *,
        days: int = 30,
        start_date=None,
        end_date=None,
        timezone: str = "UTC",
        runtime: dict | None = None,
        instance_org_id: UUID | None = None,
        include_snapshots: bool = True,
        include_dlq_internals: bool = True,
    ) -> dict:
        self.last_health_kwargs = {
            "org_id": org_id,
            "days": days,
            "instance_org_id": instance_org_id,
            "include_snapshots": include_snapshots,
            "include_dlq_internals": include_dlq_internals,
        }
        return {
            "window_days": days,
            "runtime": runtime or {},
            "summary": {"total_requests": 0},
            "daily": [],
            "by_route": [],
            "dlq_summary": {"total": 1, "quarantined": 1, "acknowledged": 0, "resolved": 0},
            "dlq_events": [
                {
                    "id": 1,
                    "occurred_at": datetime.now(UTC).isoformat(),
                    "source_topic": "metis.ingest.usage" if include_dlq_internals else None,
                    "source_partition": 2 if include_dlq_internals else None,
                    "source_offset": 42 if include_dlq_internals else None,
                    "error_type": "InvalidOtlpPayload",
                    "signal": "logs",
                    "payload_bytes": 512,
                    "payload_omitted": True,
                    "status": "quarantined",
                }
            ],
            "auth_events": [],
            "snapshots": (
                [
                    {
                        "captured_at": datetime.now(UTC).isoformat(),
                        "memory_rss_mb": 128.0,
                        "db_size_bytes": 1024 * 1024,
                    }
                ]
                if include_snapshots
                else []
            ),
            "insights": {"headline": "ok", "highlights": [], "metrics": {}},
        }

    async def get_audit_logs(
        self,
        org_id: UUID,
        *,
        days: int = 30,
        start_date=None,
        end_date=None,
        timezone: str = "UTC",
        category: str | None = None,
        actor: str | None = None,
        entity_type: str | None = None,
        entity_id: str | None = None,
        search: str | None = None,
        sort_by: str = "occurred_at",
        sort_dir: str = "desc",
        limit: int = 200,
        offset: int = 0,
    ) -> dict:
        self.last_audit_kwargs = {
            "org_id": org_id,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "sort_by": sort_by,
            "sort_dir": sort_dir,
            "limit": limit,
            "offset": offset,
        }
        return {
            "days": days,
            "total": 0,
            "limit": limit,
            "offset": offset,
            "summary": {"total_changes": 0, "by_category": {}, "unique_actors": 0},
            "actors": [],
            "changes": [],
        }


@pytest.mark.asyncio
async def test_collect_workspace_runtime_redacts_host_and_reports_db_status() -> None:
    default_org = uuid4()
    healthy_pool = _StubPool(default_org)
    ws_runtime = await collect_workspace_runtime(healthy_pool)  # type: ignore[arg-type]
    assert ws_runtime["scope"] == "workspace"
    assert ws_runtime["status"] == "healthy"
    assert ws_runtime["db_ok"] is True
    assert ws_runtime["table_storage"] == []
    for field in REDACTED_RUNTIME_FIELDS:
        assert ws_runtime[field] is None

    broken_pool = _StubPool(default_org, db_fail=True)
    degraded = await collect_workspace_runtime(broken_pool)  # type: ignore[arg-type]
    assert degraded["scope"] == "workspace"
    assert degraded["status"] == "degraded"
    assert degraded["db_ok"] is False

    live = await collect_live_runtime(healthy_pool, worker=None)  # type: ignore[arg-type]
    assert live["scope"] == "instance"
    assert live["status"] == "healthy"
    assert live["db_size_bytes"] == 1024 * 1024


@pytest.mark.asyncio
async def test_system_health_scoping_for_tenant_vs_operator(monkeypatch) -> None:
    default_org = uuid4()
    tenant_org = uuid4()
    pool = _StubPool(default_org)

    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "auth_mode", "hybrid")
    monkeypatch.setattr(settings, "public_url", DASHBOARD)
    monkeypatch.setattr(settings, "session_secret", SESSION_SECRET)
    monkeypatch.setattr(settings, "admin_password", ADMIN_PW)
    monkeypatch.setattr(settings, "dashboard_viewer_password", VIEWER_PW)
    monkeypatch.setattr(settings, "public_signup_enabled", True)
    monkeypatch.setattr(settings, "billing_enabled", True)
    monkeypatch.setattr(settings, "operator_emails", "Ops@Acme.dev")
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    repo = _StubAnalyticsRepo()
    monkeypatch.setattr(app.state, "analytics_repo", repo, raising=False)
    monkeypatch.setattr(app.state, "default_org_id", default_org, raising=False)
    monkeypatch.setattr(app.state, "demo_org_id", uuid4(), raising=False)
    monkeypatch.setattr(app.state, "ingest_worker", None, raising=False)

    tenant_token = pool.add_oidc_session(uuid4(), "alice@tenant.dev", tenant_org, "tenant-co", "owner")
    operator_token = pool.add_oidc_session(uuid4(), "ops@acme.dev", tenant_org, "tenant-co", "admin")
    pw_admin_token = pool.add_password_session("admin")

    transport = httpx.ASGITransport(app=app, client=("198.51.100.20", 44321))
    async with httpx.AsyncClient(transport=transport, base_url=DASHBOARD) as client:
        # 1. Non-operator SaaS OIDC tenant gets workspace scope with redacted host/DB/snapshots/DLQ internals
        tenant_resp = await client.get(
            "/api/v1/system/health",
            headers={"Cookie": f"{DASHBOARD_SESSION_COOKIE}={tenant_token}"},
        )
        assert tenant_resp.status_code == 200
        tenant_data = tenant_resp.json()
        assert tenant_data["runtime"]["scope"] == "workspace"
        assert tenant_data["runtime"]["table_storage"] == []
        for field in REDACTED_RUNTIME_FIELDS:
            assert tenant_data["runtime"][field] is None
        assert tenant_data["snapshots"] == []
        assert repo.last_health_kwargs["instance_org_id"] is None
        assert repo.last_health_kwargs["include_snapshots"] is False
        assert repo.last_health_kwargs["include_dlq_internals"] is False
        assert tenant_data["dlq_events"][0]["source_topic"] is None
        assert tenant_data["dlq_events"][0]["source_partition"] is None
        assert tenant_data["dlq_events"][0]["source_offset"] is None

        # 2. Operator email in OIDC gets full instance scope + snapshots + DLQ internals
        op_resp = await client.get(
            "/api/v1/system/health",
            headers={"Cookie": f"{DASHBOARD_SESSION_COOKIE}={operator_token}"},
        )
        assert op_resp.status_code == 200
        op_data = op_resp.json()
        assert op_data["runtime"]["scope"] == "instance"
        assert op_data["runtime"]["db_size_bytes"] == 1024 * 1024
        assert len(op_data["snapshots"]) == 1
        assert repo.last_health_kwargs["instance_org_id"] == default_org
        assert repo.last_health_kwargs["include_snapshots"] is True
        assert repo.last_health_kwargs["include_dlq_internals"] is True
        assert op_data["dlq_events"][0]["source_topic"] == "metis.ingest.usage"
        assert op_data["dlq_events"][0]["source_partition"] == 2
        assert op_data["dlq_events"][0]["source_offset"] == 42

        # 3. Password admin gets full instance scope
        pw_resp = await client.get(
            "/api/v1/system/health",
            headers={"Cookie": f"{DASHBOARD_SESSION_COOKIE}={pw_admin_token}"},
        )
        assert pw_resp.status_code == 200
        assert pw_resp.json()["runtime"]["scope"] == "instance"

        # 4. Owning the default workspace does not authorize cross-workspace reads
        default_admin_token = pool.add_oidc_session(
            uuid4(), "solo@company.dev", default_org, "default", "owner"
        )
        monkeypatch.setattr(settings, "public_signup_enabled", False)
        monkeypatch.setattr(settings, "billing_enabled", False)
        solo_resp = await client.get(
            "/api/v1/system/health",
            headers={"Cookie": f"{DASHBOARD_SESSION_COOKIE}={default_admin_token}"},
        )
        assert solo_resp.status_code == 200
        assert solo_resp.json()["runtime"]["scope"] == "workspace"
        assert repo.last_health_kwargs["instance_org_id"] is None

        # 5. Local deployment mode gets full instance scope
        monkeypatch.setattr(settings, "deployment_mode", "local")
        monkeypatch.setattr(settings, "auth_mode", "none")
        local_resp = await client.get("/api/v1/system/health")
        assert local_resp.status_code == 200
        assert local_resp.json()["runtime"]["scope"] == "instance"


@pytest.mark.asyncio
async def test_prune_platform_telemetry_prunes_oidc_states_and_invitations(monkeypatch) -> None:
    pool = _StubPool(uuid4())
    now = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
    monkeypatch.setattr(settings, "security_event_retention_days", 30)

    await PartitionManager._prune_platform_telemetry(pool, now)  # type: ignore[arg-type]

    sqls = [sql for sql, _ in pool.executed]
    assert any("DELETE FROM oidc_auth_states WHERE expires_at <= $1" in s for s in sqls)
    assert any(
        "DELETE FROM workspace_invitations WHERE expires_at <= $1 OR (accepted_at IS NOT NULL AND accepted_at < $2)" in s
        for s in sqls
    )

    oidc_call = next((sql, args) for sql, args in pool.executed if "DELETE FROM oidc_auth_states" in sql)
    assert oidc_call[1] == (now,)

    invite_call = next((sql, args) for sql, args in pool.executed if "DELETE FROM workspace_invitations" in sql)
    assert invite_call[1] == (now, now - timedelta(days=30))


def test_configure_logging_json_emits_valid_json_lines(monkeypatch) -> None:
    stream = io.StringIO()
    uv_access = logging.getLogger("uvicorn.access")
    monkeypatch.setattr(uv_access, "handlers", [logging.NullHandler()])
    try:
        configure_logging("json")
        root = logging.getLogger()
        assert len(root.handlers) == 1
        handler = root.handlers[0]
        assert isinstance(handler, logging.StreamHandler)
        handler.stream = stream

        test_logger = logging.getLogger("metis.test_logging")
        test_logger.info("hello %s", "world")
        try:
            raise ValueError("boom")
        except ValueError:
            test_logger.exception("failed op")

        uv_error = logging.getLogger("uvicorn.error")
        uv_error.info("uvicorn startup %d", 8000)
        uv_access.info('%s - "%s %s HTTP/%s" %d', "localhost", "GET", "/healthz?audit=sample", "1.1", 200)

        lines = [line for line in stream.getvalue().splitlines() if line.strip()]
        assert len(lines) == 4

        first = json.loads(lines[0])
        assert first["level"] == "INFO"
        assert first["logger"] == "metis.test_logging"
        assert first["message"] == "hello world"
        assert "timestamp" in first
        assert "exc_info" not in first

        second = json.loads(lines[1])
        assert second["level"] == "ERROR"
        assert second["message"] == "failed op"
        assert "ValueError: boom" in second["exc_info"]

        third = json.loads(lines[2])
        assert third["level"] == "INFO"
        assert third["logger"] == "uvicorn.error"
        assert third["message"] == "uvicorn startup 8000"

        fourth = json.loads(lines[3])
        assert fourth["logger"] == "uvicorn.access"
        assert fourth["message"] == 'localhost - "GET /healthz HTTP/1.1" 200'
    finally:
        configure_logging("text")


@pytest.mark.parametrize("log_format", ["text", "json"])
def test_configure_logging_preserves_disabled_uvicorn_access(log_format, monkeypatch) -> None:
    access = logging.getLogger("uvicorn.access")
    monkeypatch.setattr(access, "handlers", [])
    monkeypatch.setattr(access, "propagate", False)
    try:
        configure_logging(log_format)
        assert not access.hasHandlers()
    finally:
        configure_logging("text")


def test_render_prometheus_metrics_formats_all_gauges() -> None:
    text = render_prometheus_metrics(
        {
            "status": "healthy",
            "process_uptime_sec": 42,
            "memory_rss_mb": 100.0,
            "db_ok": True,
            "db_ping_ms": 1.5,
            "db_pool_in_use": 2,
            "db_pool_free": 4,
            "db_pool_max": 15,
            "queue_depth": 7,
            "stream_connected": True,
        }
    )
    expected_metrics = (
        "metis_up 1",
        "metis_process_uptime_seconds 42.0",
        f"metis_process_memory_rss_bytes {100 * 1024 * 1024}",
        "metis_db_ok 1",
        "metis_db_ping_ms 1.5",
        "metis_db_pool_in_use 2",
        "metis_db_pool_free 4",
        "metis_db_pool_max 15",
        "metis_ingest_queue_depth 7",
        "metis_stream_connected 1",
    )
    for line in expected_metrics:
        assert line in text
    assert text.endswith("\n")


@pytest.mark.asyncio
async def test_metrics_endpoint_access_control_and_prometheus_output(monkeypatch) -> None:
    default_org = uuid4()
    tenant_org = uuid4()
    pool = _StubPool(default_org)

    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "auth_mode", "hybrid")
    monkeypatch.setattr(settings, "public_url", DASHBOARD)
    monkeypatch.setattr(settings, "session_secret", SESSION_SECRET)
    monkeypatch.setattr(settings, "admin_password", ADMIN_PW)
    monkeypatch.setattr(settings, "dashboard_viewer_password", VIEWER_PW)
    monkeypatch.setattr(settings, "operator_emails", "ops@acme.dev")
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    monkeypatch.setattr(app.state, "default_org_id", default_org, raising=False)
    monkeypatch.setattr(app.state, "ingest_worker", None, raising=False)

    tenant_token = pool.add_oidc_session(uuid4(), "alice@tenant.dev", tenant_org, "tenant-co", "owner")
    operator_token = pool.add_oidc_session(uuid4(), "ops@acme.dev", tenant_org, "tenant-co", "admin")
    pw_admin_token = pool.add_password_session("admin")
    pw_viewer_token = pool.add_password_session("viewer")

    # 1. Disabled -> 404 even from loopback
    monkeypatch.setattr(settings, "metrics_enabled", False)
    loopback_transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
    async with httpx.AsyncClient(transport=loopback_transport, base_url=DASHBOARD) as client:
        disabled = await client.get("/metrics")
        assert disabled.status_code == 404

        # 2. Enabled + loopback -> 200 Prometheus text
        monkeypatch.setattr(settings, "metrics_enabled", True)
        ok_loopback = await client.get("/metrics")
        assert ok_loopback.status_code == 200
        assert ok_loopback.headers["content-type"].startswith("text/plain; version=0.0.4")
        assert "metis_up 1" in ok_loopback.text
        assert "metis_db_pool_max 15" in ok_loopback.text

    # 3. Non-loopback IP access checks
    remote_transport = httpx.ASGITransport(app=app, client=("198.51.100.10", 50000))
    async with httpx.AsyncClient(transport=remote_transport, base_url=DASHBOARD) as client:
        assert (await client.get("/metrics")).status_code == 404
        assert (
            await client.get("/metrics", headers={"Cookie": f"{DASHBOARD_SESSION_COOKIE}={tenant_token}"})
        ).status_code == 404
        assert (
            await client.get("/metrics", headers={"Cookie": f"{DASHBOARD_SESSION_COOKIE}={pw_viewer_token}"})
        ).status_code == 404

        op_ok = await client.get(
            "/metrics", headers={"Cookie": f"{DASHBOARD_SESSION_COOKIE}={operator_token}"}
        )
        assert op_ok.status_code == 200
        assert "metis_up 1" in op_ok.text

        pw_ok = await client.get(
            "/metrics", headers={"Cookie": f"{DASHBOARD_SESSION_COOKIE}={pw_admin_token}"}
        )
        assert pw_ok.status_code == 200
        assert "metis_db_ok 1" in pw_ok.text

    # 4. IPv6 loopback (::1) and shared-mode loopback Host headers are permitted when metrics are enabled
    v6_loopback_transport = httpx.ASGITransport(app=app, client=("::1", 50000))
    async with httpx.AsyncClient(transport=v6_loopback_transport, base_url=DASHBOARD) as client:
        v6_ok = await client.get("/metrics")
        assert v6_ok.status_code == 200
        assert "metis_up 1" in v6_ok.text

    async with httpx.AsyncClient(
        transport=loopback_transport, base_url="http://127.0.0.1:8000"
    ) as client:
        local_host_ok = await client.get("/metrics")
        assert local_host_ok.status_code == 200
        assert "metis_up 1" in local_host_ok.text

    async with httpx.AsyncClient(
        transport=v6_loopback_transport, base_url="http://[::1]:8000"
    ) as client:
        v6_host_ok = await client.get("/metrics")
        assert v6_host_ok.status_code == 200
        assert "metis_up 1" in v6_host_ok.text

    async with httpx.AsyncClient(
        transport=remote_transport, base_url="http://127.0.0.1:8000"
    ) as client:
        remote_spoof_host = await client.get("/metrics")
        assert remote_spoof_host.status_code == 400


@pytest.mark.asyncio
async def test_seat_limit_exceeded_exception_handler_returns_402() -> None:
    assert SeatLimitExceededError in app.exception_handlers
    exc = SeatLimitExceededError(seat_limit=5, current_seats=5, requested_seats=6)
    resp = await seat_limit_exceeded(None, exc)  # type: ignore[arg-type]
    assert resp.status_code == 402
    assert json.loads(resp.body) == {"detail": str(exc)}


@pytest.mark.asyncio
async def test_worker_health_server_metrics_and_probes(monkeypatch) -> None:
    pool = _StubPool(uuid4())

    class _StubConsumer:
        def __init__(self) -> None:
            self.partition_progress = {}

        def progress_status(self) -> dict:
            return {
                "worker_state": "catching_up",
                "healthy": True,
                "stream_connected": True,
                "messages_consumed": 42,
                "dlq_count": 1,
                "offset_commit_failures": 0,
                "oldest_unprocessed_event_age_sec": 3.5,
                "fatal_error": None,
            }

    class _StubWorker:
        def __init__(self) -> None:
            self.pool = pool
            self.queue: asyncio.Queue = asyncio.Queue(maxsize=100)
            self.queue.put_nowait("item")
            self.uses_stream = True
            self._consumer = _StubConsumer()

        def stream_status(self) -> dict:
            return {
                "ingest_backend": "redpanda",
                "run_mode": "worker",
                "stream_connected": True,
                "worker_state": "catching_up",
                "oldest_unprocessed_event_age_sec": 3.5,
            }

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    server = await _start_worker_health_server(_StubWorker(), port)  # type: ignore[arg-type]
    assert server is not None

    async def _raw_get(path: str) -> tuple[int, dict[str, str], str]:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        try:
            writer.write(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode("ascii"))
            await writer.drain()
            raw = await reader.read()
        finally:
            writer.close()
            await writer.wait_closed()
        head, body = raw.split(b"\r\n\r\n", 1)
        lines = head.decode("ascii").split("\r\n")
        status_code = int(lines[0].split()[1])
        headers = {
            k.strip().lower(): v.strip()
            for line in lines[1:]
            if ":" in line
            for k, v in [line.split(":", 1)]
        }
        return status_code, headers, body.decode("utf-8")

    try:
        monkeypatch.setattr(settings, "metrics_enabled", False)
        status, headers, body = await _raw_get("/metrics")
        assert status == 404
        assert headers["content-type"] == "application/json"
        assert json.loads(body) == {"detail": "Not found"}

        monkeypatch.setattr(settings, "metrics_enabled", True)
        status, headers, body = await _raw_get("/metrics")
        assert status == 200
        assert headers["content-type"].startswith("text/plain; version=0.0.4")
        assert "metis_up 1" in body
        assert "metis_ingest_queue_depth 1" in body
        assert "metis_ingest_queue_capacity 100" in body
        assert "metis_worker_healthy 1" in body
        assert 'metis_worker_state{state="catching_up"} 1' in body
        assert "metis_worker_lag_seconds 3.5" in body
        assert "metis_worker_messages_consumed_total 42" in body
        assert "metis_worker_dlq_events_total 1" in body
        assert "metis_worker_offset_commit_failures_total 0" in body

        live_status, _, live_body = await _raw_get("/livez")
        assert live_status == 200
        assert json.loads(live_body) == {"status": "ok"}

        health_status, _, health_body = await _raw_get("/healthz")
        assert health_status == 200
        assert json.loads(health_body)["worker_state"] == "catching_up"
    finally:
        server.close()
        await server.wait_closed()


async def test_hosted_monitor_reports_auth_lookup_and_dashboard_independently(monkeypatch, capsys) -> None:
    from metis.auth import IngestKeyLookupBusy
    from metis.main import _sample_edge_pipeline

    monkeypatch.setattr(settings, "cloudwatch_pipeline_scope", "test-deployment")

    async def ready(_target):
        return True, None

    class BusyKeyCache:
        async def resolve(self, _probe_key):
            raise IngestKeyLookupBusy

    monkeypatch.setattr("metis.main._check_db_ready", ready)
    monkeypatch.setattr("metis.main._check_transport_ready", ready)
    await _sample_edge_pipeline(None, None, BusyKeyCache(), "synthetic-probe")  # type: ignore[arg-type]
    line = capsys.readouterr().out
    event = json.loads(line)
    assert event["Deployment"] == "test-deployment"
    assert event["DashboardReady"] == 1
    assert event["AuthenticatedIngestReady"] == 0
    assert event["_aws"]["CloudWatchMetrics"][0]["Dimensions"] == [["Deployment"]]
    assert "synthetic-probe" not in line


@pytest.mark.asyncio
async def test_changes_endpoint_forwards_sort_params_and_validates(monkeypatch) -> None:
    default_org = uuid4()
    pool = _StubPool(default_org)
    repo = _StubAnalyticsRepo()

    monkeypatch.setattr(settings, "deployment_mode", "local")
    monkeypatch.setattr(settings, "auth_mode", "none")
    monkeypatch.setattr(settings, "public_url", "http://localhost:8000")
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    monkeypatch.setattr(app.state, "analytics_repo", repo, raising=False)
    monkeypatch.setattr(app.state, "default_org_id", default_org, raising=False)
    monkeypatch.setattr(app.state, "demo_org_id", uuid4(), raising=False)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
        default_resp = await client.get("/api/v1/changes")
        assert default_resp.status_code == 200
        assert repo.last_audit_kwargs["sort_by"] == "occurred_at"
        assert repo.last_audit_kwargs["sort_dir"] == "desc"

        sorted_resp = await client.get("/api/v1/changes?sort_by=actor&sort_dir=asc")
        assert sorted_resp.status_code == 200
        assert repo.last_audit_kwargs["sort_by"] == "actor"
        assert repo.last_audit_kwargs["sort_dir"] == "asc"

        bad_col = await client.get("/api/v1/changes?sort_by=details")
        assert bad_col.status_code == 422

        bad_dir = await client.get("/api/v1/changes?sort_dir=random")
        assert bad_dir.status_code == 422


@pytest.mark.asyncio
async def test_auth_status_exposes_public_signup_enabled(monkeypatch) -> None:
    default_org = uuid4()
    pool = _StubPool(default_org)
    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "auth_mode", "oidc")
    monkeypatch.setattr(settings, "public_url", DASHBOARD)
    monkeypatch.setattr(settings, "session_secret", SESSION_SECRET)
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    monkeypatch.setattr(app.state, "default_org_id", default_org, raising=False)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=DASHBOARD) as client:
        monkeypatch.setattr(settings, "public_signup_enabled", True)
        r_true = await client.get("/api/v1/auth/status")
        assert r_true.status_code == 200
        assert r_true.json()["public_signup_enabled"] is True

        monkeypatch.setattr(settings, "public_signup_enabled", False)
        r_false = await client.get("/api/v1/auth/status")
        assert r_false.status_code == 200
        assert r_false.json()["public_signup_enabled"] is False


@pytest.mark.asyncio
async def test_billing_webhook_rate_limited_before_body_buffering(monkeypatch) -> None:
    default_org = uuid4()
    pool = _StubPool(default_org)
    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "auth_mode", "oidc")
    monkeypatch.setattr(settings, "public_url", DASHBOARD)
    monkeypatch.setattr(settings, "session_secret", SESSION_SECRET)
    monkeypatch.setattr(settings, "billing_enabled", True)
    monkeypatch.setattr(settings, "stripe_webhook_secret", "webhook_fixture_secret")
    monkeypatch.setattr(settings, "billing_webhook_rate_limit_per_min", 1)
    monkeypatch.setattr(settings, "billing_webhook_global_rate_limit_per_min", 10)
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    monkeypatch.setattr(app.state, "default_org_id", default_org, raising=False)
    monkeypatch.setattr(app.state, "billing_webhook_ip_limiter", None, raising=False)
    monkeypatch.setattr(app.state, "billing_webhook_global_limiter", None, raising=False)

    consumed: list[bytes] = []

    async def tracked_body():
        chunk = b'{"type":"invoice.paid"}'
        consumed.append(chunk)
        yield chunk

    transport = httpx.ASGITransport(app=app, client=("198.51.100.33", 44321))
    async with httpx.AsyncClient(transport=transport, base_url=DASHBOARD) as client:
        first = await client.post("/api/v1/billing/webhook", content=b"{}")
        assert first.status_code == 400  # invalid signature after passing rate limit

        limited = await client.post("/api/v1/billing/webhook", content=tracked_body())
        assert limited.status_code == 429
        assert limited.headers["Retry-After"] == "60"
        assert consumed == []


@pytest.mark.asyncio
async def test_platform_telemetry_writes_use_control_connection_in_shared_mode(monkeypatch) -> None:
    default_org = uuid4()
    pool = _StubPool(default_org)
    monkeypatch.setattr(settings, "deployment_mode", "shared")

    collector = PlatformTelemetryCollector(pool, default_org)  # type: ignore[arg-type]
    collector.record_http(
        route_group="analytics_api", status_code=200, bytes_in=10, bytes_out=20, duration_ms=5
    )
    collector.record_pipeline(ingest_backend="memory", messages_received=1)
    collector.record_dlq_event(error_type="TestError", signal="logs")

    await collector.record_auth_event(event_type="login_success", client_ip="198.51.100.1")
    await collector.flush_all()
    await collector.capture_snapshot()

    control_calls = [
        args
        for sql, args in pool.executed
        if "set_config" in sql and args == ("metis.control_plane", "on")
    ]
    # 1 (auth) + 3 (http, pipeline, dlq) + 1 (snapshot) = 5 control_connection transactions
    assert len(control_calls) == 5
    sqls = "\n".join(sql for sql, _ in pool.executed)
    for table in (
        "platform_auth_events",
        "platform_http_hourly",
        "platform_pipeline_hourly",
        "platform_dlq_events",
        "platform_instance_snapshots",
    ):
        assert table in sqls
