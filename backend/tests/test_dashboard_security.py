from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from metis.analytics.router import router
from metis.config import Settings, settings
from metis.dashboard_security import MAX_CSV_UPLOAD_BYTES, DashboardSecurityMiddleware
from metis.db import hash_api_key
from metis.main import invalid_request

ADMIN_FIXTURE = "tést-admin-fixture-17"
VIEWER_FIXTURE = "test-viewer-fixture-19"
DASHBOARD = "https://metis.example.test"
CSRF_HEADER = {"X-Metis-CSRF": "1"}


class SessionPool:
    def __init__(self) -> None:
        self.rows: dict[tuple[UUID, str], dict] = {}

    @asynccontextmanager
    async def acquire(self):
        yield self

    @asynccontextmanager
    async def transaction(self):
        yield self

    async def execute(self, sql, org, *args):
        if "set_config" in sql:
            return
        if "INSERT INTO dashboard_sessions" in sql:
            previous, token_hash, role, generation, seconds = args
            self.rows.pop((org, previous), None)
            self.rows[org, token_hash] = {
                "role": role,
                "credential_generation": generation,
                "expires_at": datetime.now(UTC) + timedelta(seconds=seconds),
            }
        else:
            assert "DELETE FROM dashboard_sessions" in sql
            self.rows.pop((org, args[0]), None)

    async def fetchrow(self, sql, org, *args):
        if "FROM dashboard_sessions" in sql:
            row = self.rows.get((org, args[0]))
            return row if row and row["expires_at"] > datetime.now(UTC) else None
        assert "FROM organizations" in sql
        return {"name": "Test workspace", "enabled_agents": [], "onboarding_completed": False}

    async def fetch(self, sql, org):
        assert "SELECT DISTINCT agent_type" in sql
        return []


class DashboardRepository:
    def __init__(self) -> None:
        self.teams_queries: list[UUID] = []

    async def get_teams(self, org_id):
        self.teams_queries.append(org_id)
        return ["Team"]

    async def list_ingest_keys(self, _org_id):
        raise AssertionError("The viewer must not query the key list")


def make_dashboard(pool: SessionPool, live: UUID, demo: UUID) -> FastAPI:
    app = FastAPI()
    app.add_middleware(DashboardSecurityMiddleware)
    app.add_exception_handler(RequestValidationError, invalid_request)
    app.include_router(router)
    app.state.pool = pool
    app.state.analytics_repo = DashboardRepository()
    app.state.default_org_id = live
    app.state.demo_org_id = demo
    return app


@pytest.fixture
def shared_dashboard(monkeypatch):
    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "auth_mode", "password")
    monkeypatch.setattr(settings, "public_url", DASHBOARD)
    monkeypatch.setattr(settings, "admin_password", ADMIN_FIXTURE)
    monkeypatch.setattr(settings, "dashboard_viewer_password", VIEWER_FIXTURE)
    monkeypatch.setattr(settings, "session_secret", "session-hmac-test-fixture-0123456789")
    pool = SessionPool()
    return make_dashboard(pool, uuid4(), uuid4()), pool


def test_deployment_settings_reject_unsafe_configuration() -> None:
    with pytest.raises(ValidationError, match="Shared deployment requires"):
        Settings(_env_file=None, deployment_mode="shared")
    with pytest.raises(ValidationError, match="valid live workspace slug"):
        Settings(_env_file=None, default_org_slug=" Demo ")
    with pytest.raises(ValidationError, match="PUBLIC_URL must be"):
        Settings(_env_file=None, public_url="https://metis.example.test/path")
    with pytest.raises(ValidationError, match="PUBLIC_URL must be") as err:
        Settings(_env_file=None, public_url="https://metis.example.test:wrong")
    assert "wrong" not in str(err.value)
    with pytest.raises(ValidationError, match="Input should be 'none', 'password', 'oidc' or 'hybrid'"):
        Settings(_env_file=None, auth_mode="typo")
    with pytest.raises(ValidationError, match="SESSION_SECRET must be random"):
        Settings(
            _env_file=None, deployment_mode="shared", auth_mode="password",
            public_url=DASHBOARD, admin_password=ADMIN_FIXTURE,
        )
    valid = Settings(
        _env_file=None, deployment_mode="shared", auth_mode="password",
        public_url=f"{DASHBOARD}:443/", admin_password=ADMIN_FIXTURE,
        session_secret="session-hmac-test-fixture-0123456789",
    )
    assert valid.public_url == DASHBOARD


async def test_opaque_sessions_expire_rotate_and_revoke_across_instances(shared_dashboard, monkeypatch):
    app, pool = shared_dashboard
    second = make_dashboard(pool, app.state.default_org_id, app.state.demo_org_id)
    async with (
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=DASHBOARD) as first,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=second), base_url=DASHBOARD) as other,
    ):
        payload = {"password": ADMIN_FIXTURE}
        assert (await first.get("/api/v1/teams")).status_code == 401
        login = await first.post("/api/v1/auth/login", headers=CSRF_HEADER, json=payload)
        assert login.json() == {"authenticated": True, "role": "admin"}
        assert all(part in login.headers["Set-Cookie"] for part in ("HttpOnly", "Secure", "SameSite=lax"))
        assert login.headers["Cache-Control"] == "no-store"
        first_cookie = first.cookies["metis_session"]
        assert len(first_cookie) == 43
        assert (app.state.default_org_id, hash_api_key(first_cookie)) in pool.rows
        assert first_cookie not in repr(pool.rows)

        other.cookies.set("metis_session", first_cookie)
        assert (await other.get("/api/v1/auth/status")).json()["role"] == "admin"
        other.cookies.clear()
        await other.post("/api/v1/auth/login", headers=CSRF_HEADER, json=payload)
        second_cookie = other.cookies["metis_session"]
        assert first_cookie != second_cookie

        logout = await first.post("/api/v1/auth/logout", headers=CSRF_HEADER)
        assert logout.json() == {"authenticated": False}
        first.cookies.clear()
        first.cookies.set("metis_session", first_cookie)
        assert (await first.get("/api/v1/teams")).status_code == 401
        assert (await other.get("/api/v1/teams")).status_code == 200

        pool.rows[app.state.default_org_id, hash_api_key(second_cookie)]["expires_at"] = datetime(2000, 1, 1, tzinfo=UTC)
        assert (await other.get("/api/v1/teams")).status_code == 401
        await other.post("/api/v1/auth/login", headers=CSRF_HEADER, json=payload)
        assert (await other.get("/api/v1/teams")).status_code == 200
        monkeypatch.setattr(settings, "admin_password", "rotated-admin-test-fixture")
        assert (await other.get("/api/v1/teams")).status_code == 401


async def test_dashboard_role_workspace_request_origin_and_public_diagnostics(shared_dashboard):
    app, _ = shared_dashboard
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=DASHBOARD) as client:
        headers = {**CSRF_HEADER, "Origin": DASHBOARD}
        payload = {"password": VIEWER_FIXTURE}
        denied = await client.post("/api/v1/auth/login", headers={"Origin": DASHBOARD}, json=payload)
        assert denied.status_code == 403
        denied = await client.post(
            "/api/v1/auth/login", headers={**headers, "Origin": "https://elsewhere.example.test"}, json=payload,
        )
        assert denied.status_code == 403
        denied = await client.get("/api/v1/auth/status", headers={"Host": "other.example.test"})
        assert denied.status_code == 400
        for path in ("/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json", "/openapi.json/"):
            assert (await client.get(path)).status_code == 404

        login = await client.post("/api/v1/auth/login", headers=headers, json=payload)
        assert login.json()["role"] == "viewer"
        policy = login.headers["Content-Security-Policy"]
        assert "script-src 'self'" in policy and "frame-ancestors 'none'" in policy
        assert "max-age" in login.headers["Strict-Transport-Security"]
        assert (await client.get("/api/v1/setup")).json()["keys"] == []
        for path in ("/api/v1/keys", "/api/v1/system/health", "/api/v1/changes"):
            assert (await client.get(path)).status_code == 403
        for path, method in (("/api/v1/keys", "POST"), ("/api/v1/settings", "PUT")):
            assert (await client.request(method, path, headers=headers, json={})).status_code == 403

        assert (await client.get("/api/v1/teams?workspace=demo")).status_code == 200
        assert app.state.analytics_repo.teams_queries == [app.state.demo_org_id]
        assert (await client.get("/api/v1/teams?workspace=unknown")).status_code == 422
        invalid = await client.get("/api/v1/teams?workspace=demo", headers={"X-Metis-Workspace": "live"})
        assert invalid.status_code == 422
        app.state.demo_org_id = app.state.default_org_id
        assert (await client.get("/api/v1/teams?workspace=demo")).status_code == 404
        assert (await client.get("/api/v1/health")).json() == {"status": "ok"}


async def test_login_throttles_and_validation_does_not_echo_input(shared_dashboard):
    app, _ = shared_dashboard
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=DASHBOARD) as client:
        malformed = await client.post(
            "/api/v1/auth/login", headers=CSRF_HEADER, json={"password": {"private": "sample-credential"}},
        )
        assert malformed.json() == {"detail": "Request validation failed"}
        assert malformed.status_code == 422

        for _ in range(10):
            attempt = await client.post(
                "/api/v1/auth/login", headers=CSRF_HEADER, json={"password": "invalid fixture"},
            )
            assert attempt.status_code == 401
        blocked = await client.post("/api/v1/auth/login", headers=CSRF_HEADER, json={"password": ADMIN_FIXTURE})
        assert blocked.status_code == 429
        assert blocked.headers["Retry-After"] == "60"


async def test_tool_events_allow_viewers_and_scope_to_the_selected_workspace(shared_dashboard, monkeypatch):
    app, _ = shared_dashboard
    repo = app.state.analytics_repo

    async def get_app_settings(org_id):
        assert org_id == app.state.demo_org_id
        return {"settings": {"timezone": "Australia/Sydney"}}

    async def get_tool_events(org_id, tool_name, **filters):
        assert org_id == app.state.demo_org_id and tool_name == "exec_command"
        assert filters["user_identifier"] == "fixture@example.test"
        assert filters["team_name"] == "Core, Australia"
        assert filters["outcome"] == "failed"
        assert filters["timezone"] == "Australia/Sydney"
        return {"events": [{
            "occurred_at": datetime(2026, 12, 4, 14, tzinfo=UTC), "user_identifier": "fixture@example.test",
            "team_name": "Core, Australia", "agent_type": "codex", "success": False,
            "decision": "accept", "duration_ms": 27, "session_id": "internal-session",
        }], "has_more": False}

    monkeypatch.setattr(repo, "get_app_settings", get_app_settings, raising=False)
    monkeypatch.setattr(repo, "get_tool_events", get_tool_events, raising=False)
    params = {
        "workspace": "demo", "tool_name": "exec_command", "user_identifier": "fixture@example.test",
        "team_name": "Core, Australia", "outcome": "failed",
    }
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=DASHBOARD) as client:
        assert (await client.get("/api/v1/tool-events", params=params)).status_code == 401
        login = await client.post("/api/v1/auth/login", headers=CSRF_HEADER, json={"password": VIEWER_FIXTURE})
        assert login.json()["role"] == "viewer"
        response = await client.get("/api/v1/tool-events", params=params)
        assert response.status_code == 200
        event, = response.json()["events"]
        assert event["success"] is False
        assert "session_id" not in event
        invalid = await client.get("/api/v1/tool-events", params={**params, "outcome": "raw"})
        assert invalid.status_code == 422

async def test_dashboard_pre_parser_body_limit_and_access_check(shared_dashboard):
    app, _ = shared_dashboard
    consumed = []

    async def upload():
        consumed.append(True)
        chunk = b"x" * (1024 * 1024)
        for _ in range(MAX_CSV_UPLOAD_BYTES // len(chunk) + 1):
            yield chunk

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=DASHBOARD) as client:
        endpoint = "/api/v1/seats/import"
        response = await client.post(endpoint, headers=CSRF_HEADER, content=upload())
        assert response.status_code == 401
        assert not consumed

        response = await client.post("/api/v1/auth/login", headers=CSRF_HEADER, content=b"x" * 16385)
        assert response.status_code == 413
        await client.post("/api/v1/auth/login", headers=CSRF_HEADER, json={"password": ADMIN_FIXTURE})
        response = await client.post(endpoint, headers=CSRF_HEADER, content=upload())
        assert response.status_code == 413
        assert consumed


def test_stream_signing_secret_cannot_match_viewer_password() -> None:
    viewer_secret = "viewer-secret-matching-stream-0123456789"
    with pytest.raises(ValidationError, match="Stream signing secrets must be random and distinct"):
        Settings(
            _env_file=None,
            deployment_mode="shared",
            auth_mode="password",
            public_url=DASHBOARD,
            admin_password=ADMIN_FIXTURE,
            dashboard_viewer_password=viewer_secret,
            session_secret="session-hmac-test-fixture-0123456789",
            ingest_backend="redpanda",
            kafka_security_protocol="SASL_SSL",
            kafka_sasl_mechanism="SCRAM-SHA-256",
            kafka_sasl_username="metis-edge",
            kafka_sasl_password="kafka-sasl-password-fixture-012345",
            kafka_auto_create_topics=False,
            metis_stream_signing_secret=viewer_secret,
        )


async def test_login_and_logout_return_503_on_session_db_timeout(shared_dashboard) -> None:
    app, _ = shared_dashboard

    class _TimeoutPool:
        @asynccontextmanager
        async def acquire(self):
            raise TimeoutError("pool timed out")
            yield  # pragma: no cover

    app.state.pool = _TimeoutPool()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=DASHBOARD) as client:
        login = await client.post("/api/v1/auth/login", headers=CSRF_HEADER, json={"password": ADMIN_FIXTURE})
        assert login.status_code == 503
        assert login.headers["Retry-After"] == "5"
        client.cookies.set("metis_session", "A" * 43)
        logout = await client.post("/api/v1/auth/logout", headers=CSRF_HEADER)
        assert logout.status_code == 503
        assert logout.headers["Retry-After"] == "5"


async def test_setup_returns_ingest_keys_for_oidc_admin_principal() -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from uuid import uuid4

    from starlette.requests import Request

    from metis.analytics.router import get_setup
    from metis.auth import DashboardPrincipal

    org_id = uuid4()
    sample_keys = [{"id": str(uuid4()), "name": "Prod Key", "key_prefix": "mt_live_abc"}]

    class _Conn:
        @asynccontextmanager
        async def transaction(self):
            yield

        async def execute(self, *_args):
            return None

        async def fetchrow(self, *_args):
            return {
                "name": "Acme",
                "enabled_agents": ["claude_code"],
                "onboarding_completed": True,
                "privacy_mode": "privacy_first",
                "content_retention_days": 14,
            }

        async def fetch(self, *_args):
            return []

    class _Pool:
        @asynccontextmanager
        async def acquire(self):
            yield _Conn()

    def _make_request(role: str) -> Request:
        repo = SimpleNamespace(list_ingest_keys=AsyncMock(return_value=sample_keys))
        req = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/v1/setup",
                "headers": [],
                "query_string": b"",
                "app": SimpleNamespace(
                    state=SimpleNamespace(
                        pool=_Pool(),
                        analytics_repo=repo,
                        default_org_id=org_id,
                        demo_org_id=None,
                    )
                ),
            }
        )
        req.state.dashboard_role = role
        req.state.dashboard_principal = DashboardPrincipal(
            role=role,  # type: ignore[arg-type]
            auth_method="oidc",
            user_id=uuid4(),
            email="alice@acme.com",
            display_name="Alice",
        )
        return req

    admin_res = await get_setup(_make_request("admin"))
    assert admin_res["keys"] == sample_keys

    viewer_res = await get_setup(_make_request("viewer"))
    assert viewer_res["keys"] == []


def test_session_generation_uses_64_char_kdf_and_rotates_with_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import hashlib

    from metis.auth import _session_generation

    secret_alpha = "session-hmac-test-fixture-alpha-00000000"
    monkeypatch.setattr(settings, "session_secret", secret_alpha)
    monkeypatch.setattr(settings, "admin_password", "shared-pass-1234")
    monkeypatch.setattr(settings, "dashboard_viewer_password", "shared-pass-1234")

    admin_gen = _session_generation("admin")
    viewer_gen = _session_generation("viewer")
    expected_admin = hashlib.pbkdf2_hmac(
        "sha256",
        b"shared-pass-1234",
        f"{secret_alpha}\0admin".encode(),
        600_000,
        dklen=32,
    ).hex()
    expected_viewer = hashlib.pbkdf2_hmac(
        "sha256",
        b"shared-pass-1234",
        f"{secret_alpha}\0viewer".encode(),
        600_000,
        dklen=32,
    ).hex()
    assert len(admin_gen) == 64
    assert len(viewer_gen) == 64
    bytes.fromhex(admin_gen)
    bytes.fromhex(viewer_gen)
    assert admin_gen == expected_admin
    assert viewer_gen == expected_viewer
    assert admin_gen != viewer_gen

    monkeypatch.setattr(settings, "admin_password", "rotated-admin-pass-5678")
    assert _session_generation("admin") != admin_gen

    monkeypatch.setattr(settings, "session_secret", "session-hmac-test-fixture-beta-00000000")
    assert _session_generation("viewer") != viewer_gen
