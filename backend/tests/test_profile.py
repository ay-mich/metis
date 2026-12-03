from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from metis.analytics.router import router
from metis.auth import DashboardPrincipal


class _FakeConn:
    def __init__(
        self,
        *,
        user_row: dict | None = None,
        ws_rows: list[dict] | None = None,
        sess_row: dict | None = None,
        deleted_rows: list[dict] | None = None,
    ) -> None:
        self.user_row = user_row
        self.ws_rows = ws_rows or []
        self.sess_row = sess_row
        self.deleted_rows = deleted_rows or []
        self.executed: list[tuple[str, tuple]] = []

    async def fetchrow(self, sql: str, *args):
        if "FROM users" in sql:
            return self.user_row
        if "FROM dashboard_sessions" in sql:
            return self.sess_row
        if "FROM org_memberships" in sql and self.ws_rows:
            return {
                "role": self.ws_rows[0]["role"],
                "org_id": self.ws_rows[0]["id"],
                "slug": self.ws_rows[0]["slug"],
            }
        return None

    async def fetch(self, sql: str, *args):
        if "FROM org_memberships" in sql:
            return self.ws_rows
        if "DELETE FROM dashboard_sessions" in sql:
            return self.deleted_rows
        return []

    async def execute(self, sql: str, *args):
        self.executed.append((sql, args))
        if "UPDATE users SET display_name" in sql and self.user_row is not None:
            self.user_row["display_name"] = args[1]
        return "UPDATE 1"


class _FakePool:
    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn

    def acquire(self):
        conn = self._conn

        class _Ctx:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *exc):
                return False

        return _Ctx()


def _build_client(monkeypatch, principal: DashboardPrincipal, conn: _FakeConn):
    async def _fake_resolve(request):
        request.state.dashboard_role = principal.role
        request.state.dashboard_principal = principal
        return principal

    monkeypatch.setattr("metis.auth.resolve_dashboard_principal", _fake_resolve)

    app = FastAPI()
    app.include_router(router)
    org_id = uuid4()
    audit_entries: list[dict] = []

    class _FakeRepo:
        async def record_audit_log(self, **kwargs):
            audit_entries.append(kwargs)

    app.state.analytics_repo = _FakeRepo()
    app.state.default_org_id = org_id
    app.state.demo_org_id = uuid4()
    app.state.pool = _FakePool(conn)
    return TestClient(app, base_url="http://localhost:8000"), audit_entries


def test_get_and_update_named_user_profile(monkeypatch) -> None:
    monkeypatch.setattr("metis.analytics.router.settings.auth_mode", "hybrid")
    monkeypatch.setattr("metis.analytics.router.settings.oidc_provider_name", "Google")

    user_id = uuid4()
    org_id = uuid4()
    now = datetime(2026, 11, 30, 2, 0, tzinfo=UTC)
    conn = _FakeConn(
        user_row={
            "id": user_id,
            "email": "ayden@example.com",
            "display_name": "Ayden",
            "avatar_url": "https://example.com/avatar.png",
            "auth_provider": "oidc",
            "email_verified": True,
            "created_at": now - timedelta(days=5),
            "last_login_at": now,
        },
        ws_rows=[
            {
                "id": org_id,
                "name": "Engineering",
                "slug": "default",
                "role": "owner",
                "created_at": now - timedelta(days=5),
            }
        ],
        sess_row={"active_count": 2, "current_expires_at": now + timedelta(hours=12)},
        deleted_rows=[{"token_hash": "a"}, {"token_hash": "b"}],
    )
    principal = DashboardPrincipal(
        role="admin",
        auth_method="oidc",
        user_id=user_id,
        email="ayden@example.com",
        display_name="Ayden",
    )
    client, audit_entries = _build_client(monkeypatch, principal, conn)

    # 1. GET /api/v1/auth/me returns full profile, session, and workspaces
    res = client.get("/api/v1/auth/me")
    assert res.status_code == 200
    body = res.json()
    assert body["auth_method"] == "oidc"
    assert body["auth_provider_name"] == "Google"
    assert body["user"]["email"] == "ayden@example.com"
    assert body["user"]["display_name"] == "Ayden"
    assert body["user"]["email_verified"] is True
    assert body["session"]["active_sessions"] == 2
    assert len(body["workspaces"]) == 1
    assert body["workspaces"][0]["role"] == "owner"

    origin = {"Origin": "http://localhost:8000", "X-Metis-CSRF": "1"}

    # 2. PATCH /api/v1/auth/me rejects blank display_name
    bad = client.patch("/api/v1/auth/me", json={"display_name": "   "}, headers=origin)
    assert bad.status_code == 422

    # 3. PATCH /api/v1/auth/me updates display_name and records audit log
    patch_res = client.patch("/api/v1/auth/me", json={"display_name": "Ayden M."}, headers=origin)
    assert patch_res.status_code == 200
    assert patch_res.json()["user"]["display_name"] == "Ayden M."
    assert len(audit_entries) == 1
    assert audit_entries[0]["action"] == "profile.updated"
    assert audit_entries[0]["changes"] == {"display_name": {"from": "Ayden", "to": "Ayden M."}}

    # 4. POST /api/v1/auth/logout-all revokes all sessions
    out = client.post("/api/v1/auth/logout-all", headers=origin)
    assert out.status_code == 200
    assert out.json() == {"authenticated": False, "revoked_sessions": 2}


def test_password_session_profile_cannot_edit_display_name(monkeypatch) -> None:
    monkeypatch.setattr("metis.analytics.router.settings.auth_mode", "password")
    conn = _FakeConn(sess_row={"active_count": 1, "current_expires_at": None})
    principal = DashboardPrincipal(role="admin", auth_method="password")
    client, _ = _build_client(monkeypatch, principal, conn)

    res = client.get("/api/v1/auth/me")
    assert res.status_code == 200
    assert res.json()["user"] is None
    assert res.json()["auth_provider_name"] == "Password"

    patch_res = client.patch(
        "/api/v1/auth/me",
        json={"display_name": "Test"},
        headers={"Origin": "http://localhost:8000", "X-Metis-CSRF": "1"},
    )
    assert patch_res.status_code == 400
