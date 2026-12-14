from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI

from metis import oidc
from metis.analytics.router import router as analytics_router
from metis.auth import _user_session_generation
from metis.config import settings
from metis.dashboard_security import DashboardSecurityMiddleware
from metis.db import hash_api_key
from metis.workspaces import router as workspaces_router

DASHBOARD = "https://metis.example.test"
SESSION_SECRET = "session-hmac-hardening-test-0123456789"
CSRF_HEADER = {"X-Metis-CSRF": "1"}


class _HardeningPool:
    """In-memory asyncpg pool stub for workspace, invitation, OIDC, and setup tests."""

    def __init__(self, default_org: UUID) -> None:
        self.default_org = default_org
        self.orgs: dict[UUID, dict] = {
            default_org: {
                "id": default_org,
                "name": "Default Workspace",
                "slug": "default",
                "created_at": datetime.now(UTC),
                "enabled_agents": ["claude_code"],
                "onboarding_completed": True,
                "privacy_mode": "privacy_first",
                "content_retention_days": 14,
            }
        }
        self.users: dict[UUID, dict] = {}
        self.memberships: dict[tuple[UUID, UUID], str] = {}
        self.sessions: dict[tuple[UUID, str], dict] = {}
        self.invitations: dict[UUID, dict] = {}
        self.subscriptions: dict[UUID, dict] = {}
        self.oidc_states: dict[str, dict] = {}
        self.deletion_audits: list[tuple[UUID, UUID]] = []
        self.sql_log: list[str] = []

    @asynccontextmanager
    async def acquire(self):
        yield self

    @asynccontextmanager
    async def transaction(self):
        yield self

    def add_org(self, name: str, slug: str) -> UUID:
        org_id = uuid4()
        self.orgs[org_id] = {
            "id": org_id,
            "name": name,
            "slug": slug,
            "created_at": datetime.now(UTC),
            "enabled_agents": ["claude_code"],
            "onboarding_completed": True,
            "privacy_mode": "privacy_first",
            "content_retention_days": 14,
        }
        return org_id

    def add_user(
        self,
        email: str,
        display_name: str,
        org_id: UUID | None = None,
        role: str | None = None,
    ) -> tuple[UUID, str]:
        user_id = uuid4()
        self.users[user_id] = {"id": user_id, "email": email, "display_name": display_name}
        if org_id is not None and role is not None:
            self.memberships[(org_id, user_id)] = role
        token = f"tok_{user_id.hex}_123456"
        assert len(token) == 43
        self.sessions[(self.default_org, hash_api_key(token))] = {
            "role": "admin" if role in ("owner", "admin") else "viewer",
            "credential_generation": _user_session_generation(user_id),
            "user_id": user_id,
            "auth_method": "oidc",
            "email": email,
            "display_name": display_name,
            "expires_at": datetime.now(UTC) + timedelta(hours=1),
        }
        return user_id, token

    async def fetchval(self, sql: str, *args):
        self.sql_log.append(sql)
        if "FROM users WHERE id = $1 FOR UPDATE" in sql:
            return args[0] if args[0] in self.users else None
        if "WHERE user_id = $1 AND role IN ('owner', 'admin')" in sql:
            uid = args[0]
            return any(u == uid and r in ("owner", "admin") for (_, u), r in self.memberships.items())
        if "SELECT count(*) FROM org_memberships WHERE user_id = $1 AND role = 'owner'" in sql:
            uid = args[0]
            return sum(1 for (_, u), r in self.memberships.items() if u == uid and r == "owner")
        if "SELECT 1 FROM organizations WHERE slug = $1" in sql:
            slug = args[0]
            return 1 if any(o["slug"] == slug for o in self.orgs.values()) else None
        if "SELECT id FROM organizations WHERE id = $1 FOR UPDATE" in sql:
            return args[0] if args[0] in self.orgs else None
        if "SELECT slug FROM organizations WHERE id = $1 FOR UPDATE" in sql:
            org = self.orgs.get(args[0])
            return org["slug"] if org else None
        if "SELECT role FROM org_memberships" in sql:
            return self.memberships.get((args[0], args[1]))
        if "INSERT INTO org_memberships" in sql and "RETURNING role" in sql:
            org_id, user_id, role = args
            if (org_id, user_id) in self.memberships:
                return None
            self.memberships[(org_id, user_id)] = role
            return role
        if "FROM org_subscriptions" in sql and "EXISTS" in sql:
            org_id = args[0]
            sub = self.subscriptions.get(org_id)
            if not sub:
                return False
            now = datetime.now(UTC)
            active_sub = sub.get("stripe_subscription_id") is not None and sub.get("status") != "canceled"
            pending_checkout = sub.get("checkout_expires_at") is not None and sub["checkout_expires_at"] > now
            return active_sub or pending_checkout
        if "FROM org_memberships m" in sql and "JOIN users u" in sql and "u.email = $2" in sql:
            org_id, email = args
            return 1 if any(
                o == org_id and self.users[u]["email"] == email
                for (o, u) in self.memberships
            ) else None
        if "SELECT 1" in sql and "FROM workspace_invitations" in sql and "email = $2" in sql:
            org_id, email = args
            now = datetime.now(UTC)
            return 1 if any(
                inv["org_id"] == org_id
                and inv["email"] == email
                and inv["accepted_at"] is None
                and inv["expires_at"] > now
                for inv in self.invitations.values()
            ) else None
        if "SELECT count(*)" in sql and "FROM workspace_invitations" in sql:
            org_id = args[0]
            now = datetime.now(UTC)
            return sum(
                1
                for inv in self.invitations.values()
                if inv["org_id"] == org_id and inv["accepted_at"] is None and inv["expires_at"] > now
            )
        return None

    async def fetchrow(self, sql: str, *args):
        self.sql_log.append(sql)
        if "FROM dashboard_sessions" in sql:
            org_id, token_hash = args
            row = self.sessions.get((org_id, token_hash))
            return row if row and row["expires_at"] > datetime.now(UTC) else None
        if "INSERT INTO organizations" in sql:
            name, slug = args
            org_id = uuid4()
            row = {
                "id": org_id,
                "name": name,
                "slug": slug,
                "created_at": datetime.now(UTC),
                "enabled_agents": ["claude_code"],
                "onboarding_completed": False,
                "privacy_mode": "privacy_first",
                "content_retention_days": 14,
            }
            self.orgs[org_id] = row
            return row
        if "DELETE FROM organizations WHERE id = $1" in sql:
            org_id = args[0]
            org = self.orgs.pop(org_id, None)
            if org is None:
                return None
            for key in [k for k in self.memberships if k[0] == org_id]:
                self.memberships.pop(key, None)
            return {"id": org["id"], "slug": org["slug"]}
        if "INSERT INTO workspace_invitations" in sql:
            org_id, email, role, token_hash, invited_by, expires_at = args
            inv_id = uuid4()
            row = {
                "id": inv_id,
                "org_id": org_id,
                "email": email,
                "role": role,
                "token_hash": token_hash,
                "invited_by": invited_by,
                "expires_at": expires_at,
                "accepted_at": None,
                "created_at": datetime.now(UTC),
            }
            self.invitations[inv_id] = row
            return row
        if "DELETE FROM workspace_invitations" in sql and "RETURNING email, role" in sql:
            inv_id, org_id = args
            inv = self.invitations.get(inv_id)
            if inv is None or inv["org_id"] != org_id or inv["accepted_at"] is not None:
                return None
            self.invitations.pop(inv_id)
            return {"email": inv["email"], "role": inv["role"]}
        if "FROM org_memberships m" in sql and "o.slug = $2" in sql:
            user_id, slug = args
            for oid, org in self.orgs.items():
                if org["slug"] == slug and (oid, user_id) in self.memberships:
                    return {"org_id": oid, "role": self.memberships[(oid, user_id)], "slug": slug}
            return None
        if "FROM org_memberships m" in sql and "m.org_id = $2" in sql:
            user_id, oid = args
            role = self.memberships.get((oid, user_id))
            if role is None:
                return None
            return {"org_id": oid, "role": role, "slug": self.orgs[oid]["slug"]}
        if "FROM org_memberships m" in sql and "LIMIT 1" in sql:
            (user_id,) = args
            for (oid, uid), role in self.memberships.items():
                if uid == user_id:
                    return {"org_id": oid, "role": role, "slug": self.orgs[oid]["slug"]}
            return None
        if "FROM organizations" in sql and "WHERE id = $1" in sql:
            return self.orgs.get(args[0])
        if "FROM workspace_invitations" in sql and "token_hash = $1" in sql:
            token_hash = args[0]
            return next(
                (inv for inv in self.invitations.values() if inv["token_hash"] == token_hash),
                None,
            )
        return None

    async def fetch(self, sql: str, *args):
        self.sql_log.append(sql)
        if "SELECT DISTINCT agent_type FROM daily_user_stats" in sql:
            return []
        return []

    async def execute(self, sql: str, *args):
        self.sql_log.append(sql)
        if "INSERT INTO org_memberships" in sql:
            org_id, user_id = args[0], args[1]
            role = args[2] if len(args) > 2 else "owner"
            self.memberships[(org_id, user_id)] = role
        elif "UPDATE workspace_invitations SET accepted_at = NOW()" in sql:
            inv_id = args[0]
            if inv_id in self.invitations:
                self.invitations[inv_id]["accepted_at"] = datetime.now(UTC)
        elif "INSERT INTO workspace_deletion_audit" in sql:
            self.deletion_audits.append((args[0], args[1]))
        elif "INSERT INTO oidc_auth_states" in sql:
            digest, verifier, nonce, redirect, _ = args
            self.oidc_states[digest] = {
                "code_verifier": verifier,
                "nonce": nonce,
                "redirect_to": redirect,
            }
        elif "set_config" in sql:
            self.sql_log.append(f"set_config:{args}")


class _RepoStub:
    def __init__(self) -> None:
        self.audit_logs: list[dict] = []
        self.ingest_keys: dict[UUID, list[dict]] = {}

    async def record_audit_log(self, **kwargs):
        self.audit_logs.append(kwargs)

    async def list_ingest_keys(self, org_id: UUID) -> list[dict]:
        return self.ingest_keys.get(org_id, [])


class _KeyCacheStub:
    def __init__(self) -> None:
        self.invalidate_calls = 0

    def invalidate(self) -> None:
        self.invalidate_calls += 1


def _make_app(
    pool: _HardeningPool,
    repo: _RepoStub,
    default_org: UUID,
    key_cache: _KeyCacheStub | None = None,
) -> FastAPI:
    app = FastAPI()
    app.add_middleware(DashboardSecurityMiddleware)
    app.include_router(analytics_router)
    app.include_router(workspaces_router)
    app.include_router(oidc.router)
    app.state.pool = pool
    app.state.analytics_repo = repo
    app.state.default_org_id = default_org
    app.state.demo_org_id = uuid4()
    if key_cache is not None:
        app.state.key_cache = key_cache
    return app


def _configure_shared_oidc(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "auth_mode", "oidc")
    monkeypatch.setattr(settings, "public_url", DASHBOARD)
    monkeypatch.setattr(settings, "oidc_client_id", "cid")
    monkeypatch.setattr(settings, "oidc_client_secret", "csecret")
    monkeypatch.setattr(settings, "session_secret", SESSION_SECRET)
    monkeypatch.setattr(settings, "trusted_proxy_cidrs", "")


async def test_create_workspace_policy_gate_and_quota(monkeypatch) -> None:
    _configure_shared_oidc(monkeypatch)
    monkeypatch.setattr(settings, "public_signup_enabled", False)
    monkeypatch.setattr(settings, "max_workspaces_per_user", 2)

    default_org = uuid4()
    pool = _HardeningPool(default_org)
    org_acme = pool.add_org("Acme", "acme")
    _, viewer_tok = pool.add_user("viewer@acme.test", "Viewer", org_acme, "viewer")
    _, outsider_tok = pool.add_user("outsider@acme.test", "Outsider", None, None)
    _, admin_tok = pool.add_user("admin@acme.test", "Admin", org_acme, "admin")
    owner_id, owner_tok = pool.add_user("owner@acme.test", "Owner", org_acme, "owner")

    app = _make_app(pool, _RepoStub(), default_org)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=DASHBOARD) as client:
        # When public_signup_enabled=False, viewer-only and non-members are rejected (403)
        r = await client.post(
            "/api/v1/workspaces",
            headers=CSRF_HEADER,
            cookies={"metis_session": viewer_tok},
            json={"name": "Viewer Org"},
        )
        assert r.status_code == 403

        r = await client.post(
            "/api/v1/workspaces",
            headers=CSRF_HEADER,
            cookies={"metis_session": outsider_tok},
            json={"name": "Outsider Org"},
        )
        assert r.status_code == 403

        # Admin in an existing org can create workspaces up to max_workspaces_per_user (2 owned)
        r = await client.post(
            "/api/v1/workspaces",
            headers=CSRF_HEADER,
            cookies={"metis_session": admin_tok},
            json={"name": "Admin WS 1"},
        )
        assert r.status_code == 201
        assert any("FROM users WHERE id = $1 FOR UPDATE" in sql for sql in pool.sql_log)

        r = await client.post(
            "/api/v1/workspaces",
            headers=CSRF_HEADER,
            cookies={"metis_session": admin_tok},
            json={"name": "Admin WS 2"},
        )
        assert r.status_code == 201

        # 3rd owned workspace hits max_workspaces_per_user=2
        r = await client.post(
            "/api/v1/workspaces",
            headers=CSRF_HEADER,
            cookies={"metis_session": admin_tok},
            json={"name": "Admin WS 3"},
        )
        assert r.status_code == 403

        # Owner already owns 1 (org_acme), can create 1 more, then hits quota 2
        r = await client.post(
            "/api/v1/workspaces",
            headers=CSRF_HEADER,
            cookies={"metis_session": owner_tok},
            json={"name": "Owner WS 2"},
        )
        assert r.status_code == 201
        assert sum(1 for (_, u), role in pool.memberships.items() if u == owner_id and role == "owner") == 2

        r = await client.post(
            "/api/v1/workspaces",
            headers=CSRF_HEADER,
            cookies={"metis_session": owner_tok},
            json={"name": "Owner WS 3"},
        )
        assert r.status_code == 403

        # Public signup enabled allows viewer-only to create their own workspace
        monkeypatch.setattr(settings, "public_signup_enabled", True)
        r = await client.post(
            "/api/v1/workspaces",
            headers=CSRF_HEADER,
            cookies={"metis_session": viewer_tok},
            json={"name": "Viewer Own WS"},
        )
        assert r.status_code == 201

        # max_workspaces_per_user == 0 rejects even with public signup enabled
        monkeypatch.setattr(settings, "max_workspaces_per_user", 0)
        r = await client.post(
            "/api/v1/workspaces",
            headers=CSRF_HEADER,
            cookies={"metis_session": outsider_tok},
            json={"name": "Zero Quota WS"},
        )
        assert r.status_code == 403


async def test_invitations_cap_duplicate_and_revoke(monkeypatch) -> None:
    _configure_shared_oidc(monkeypatch)
    monkeypatch.setattr(settings, "max_pending_invitations_per_workspace", 2)

    default_org = uuid4()
    pool = _HardeningPool(default_org)
    org_acme = pool.add_org("Acme", "acme")
    _, owner_tok = pool.add_user("owner@acme.test", "Owner", org_acme, "owner")
    _, viewer_tok = pool.add_user("viewer@acme.test", "Viewer", org_acme, "viewer")
    repo = _RepoStub()

    # Pre-seed an expired invitation for reuse@acme.test (should NOT block or count toward cap)
    expired_id = uuid4()
    pool.invitations[expired_id] = {
        "id": expired_id,
        "org_id": org_acme,
        "email": "reuse@acme.test",
        "role": "viewer",
        "token_hash": "a" * 64,
        "invited_by": None,
        "expires_at": datetime.now(UTC) - timedelta(hours=1),
        "accepted_at": None,
        "created_at": datetime.now(UTC) - timedelta(days=8),
    }
    # Pre-seed an accepted invitation (should NOT be revocable)
    accepted_id = uuid4()
    pool.invitations[accepted_id] = {
        "id": accepted_id,
        "org_id": org_acme,
        "email": "joined@acme.test",
        "role": "viewer",
        "token_hash": "b" * 64,
        "invited_by": None,
        "expires_at": datetime.now(UTC) + timedelta(days=5),
        "accepted_at": datetime.now(UTC) - timedelta(hours=1),
        "created_at": datetime.now(UTC) - timedelta(days=2),
    }

    app = _make_app(pool, repo, default_org)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=DASHBOARD) as client:
        # Create 1st active invite (reusing email with expired invite succeeds)
        r1 = await client.post(
            "/api/v1/workspaces/invitations",
            headers={"X-Metis-Workspace": "acme", **CSRF_HEADER},
            cookies={"metis_session": owner_tok},
            json={"email": "reuse@acme.test", "role": "admin"},
        )
        assert r1.status_code == 201
        inv1_id = r1.json()["id"]
        assert any("FROM organizations WHERE id = $1 FOR UPDATE" in sql for sql in pool.sql_log)

        # Duplicate active pending invite for same email returns 409
        dup = await client.post(
            "/api/v1/workspaces/invitations",
            headers={"X-Metis-Workspace": "acme", **CSRF_HEADER},
            cookies={"metis_session": owner_tok},
            json={"email": "REUSE@acme.test", "role": "viewer"},
        )
        assert dup.status_code == 409

        # Create 2nd active invite (reaches cap of 2)
        r2 = await client.post(
            "/api/v1/workspaces/invitations",
            headers={"X-Metis-Workspace": "acme", **CSRF_HEADER},
            cookies={"metis_session": owner_tok},
            json={"email": "second@acme.test", "role": "viewer"},
        )
        assert r2.status_code == 201

        # 3rd active invite exceeds cap (429)
        r3 = await client.post(
            "/api/v1/workspaces/invitations",
            headers={"X-Metis-Workspace": "acme", **CSRF_HEADER},
            cookies={"metis_session": owner_tok},
            json={"email": "third@acme.test", "role": "viewer"},
        )
        assert r3.status_code == 429

        # Viewer cannot revoke an invitation (403)
        r_viewer = await client.delete(
            f"/api/v1/workspaces/invitations/{inv1_id}",
            headers={"X-Metis-Workspace": "acme", **CSRF_HEADER},
            cookies={"metis_session": viewer_tok},
        )
        assert r_viewer.status_code == 403

        # Revoking missing or already-accepted invitation returns 404
        r_missing = await client.delete(
            f"/api/v1/workspaces/invitations/{uuid4()}",
            headers={"X-Metis-Workspace": "acme", **CSRF_HEADER},
            cookies={"metis_session": owner_tok},
        )
        assert r_missing.status_code == 404

        r_accepted = await client.delete(
            f"/api/v1/workspaces/invitations/{accepted_id}",
            headers={"X-Metis-Workspace": "acme", **CSRF_HEADER},
            cookies={"metis_session": owner_tok},
        )
        assert r_accepted.status_code == 404

        # Owner revokes 1st pending invite -> 200 + audit log + frees slot
        r_del = await client.delete(
            f"/api/v1/workspaces/invitations/{inv1_id}",
            headers={"X-Metis-Workspace": "acme", **CSRF_HEADER},
            cookies={"metis_session": owner_tok},
        )
        assert r_del.status_code == 200
        assert r_del.json() == {"revoked": True, "id": inv1_id}
        revoked_audit = repo.audit_logs[-1]
        assert revoked_audit["category"] == "account"
        assert revoked_audit["action"] == "workspace.invitation_revoked"
        assert revoked_audit["entity_type"] == "invitation"
        assert revoked_audit["entity_id"] == "reuse@acme.test"
        assert revoked_audit["changes"] == {"role": {"from": "admin", "to": None}}

        # Slot freed: 3rd invite now succeeds
        r3_retry = await client.post(
            "/api/v1/workspaces/invitations",
            headers={"X-Metis-Workspace": "acme", **CSRF_HEADER},
            cookies={"metis_session": owner_tok},
            json={"email": "third@acme.test", "role": "viewer"},
        )
        assert r3_retry.status_code == 201


async def test_oidc_start_per_ip_and_global_rate_limits(monkeypatch) -> None:
    _configure_shared_oidc(monkeypatch)
    monkeypatch.setattr(settings, "trusted_proxy_cidrs", "127.0.0.1/32")

    discovery_calls = 0

    async def fake_discovery(_issuer: str) -> dict:
        nonlocal discovery_calls
        discovery_calls += 1
        return {"authorization_endpoint": "https://provider.example.test/authorize"}

    monkeypatch.setattr(oidc, "discover_oidc_config", fake_discovery)

    # Part A: per-IP limit (2/min), global limit (10/min)
    monkeypatch.setattr(settings, "oidc_start_rate_limit_per_min", 2)
    monkeypatch.setattr(settings, "oidc_start_global_rate_limit_per_min", 10)
    pool = _HardeningPool(uuid4())
    app = _make_app(pool, _RepoStub(), pool.default_org)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=DASHBOARD) as client:
        for _ in range(2):
            resp = await client.get("/api/v1/auth/oidc/start", headers={"X-Forwarded-For": "198.51.100.10"})
            assert resp.status_code == 302
        limited = await client.get("/api/v1/auth/oidc/start", headers={"X-Forwarded-For": "198.51.100.10"})
        assert limited.status_code == 429
        assert limited.headers.get("retry-after") == "60"
        assert discovery_calls == 2
        assert len(pool.oidc_states) == 2

        # Different client IP still allowed under global limit
        other = await client.get("/api/v1/auth/oidc/start", headers={"X-Forwarded-For": "198.51.100.11"})
        assert other.status_code == 302
        assert discovery_calls == 3

    # Part B: global limit (3/min) blocks even fresh IPs without calling discovery or DB
    discovery_calls = 0
    monkeypatch.setattr(settings, "oidc_start_rate_limit_per_min", 10)
    monkeypatch.setattr(settings, "oidc_start_global_rate_limit_per_min", 3)
    pool2 = _HardeningPool(uuid4())
    app2 = _make_app(pool2, _RepoStub(), pool2.default_org)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app2), base_url=DASHBOARD) as client:
        for idx in range(3):
            resp = await client.get("/api/v1/auth/oidc/start", headers={"X-Forwarded-For": f"203.0.113.{idx + 1}"})
            assert resp.status_code == 302
        global_limited = await client.get(
            "/api/v1/auth/oidc/start", headers={"X-Forwarded-For": "203.0.113.99"}
        )
        assert global_limited.status_code == 429
        assert global_limited.headers.get("retry-after") == "60"
        assert discovery_calls == 3
        assert len(pool2.oidc_states) == 3


async def test_setup_returns_keys_for_oidc_owner_admin_and_empty_for_viewer(monkeypatch) -> None:
    _configure_shared_oidc(monkeypatch)
    default_org = uuid4()
    pool = _HardeningPool(default_org)
    org_owner = pool.add_org("Owner WS", "owner-ws")
    org_admin = pool.add_org("Admin WS", "admin-ws")
    org_viewer = pool.add_org("Viewer WS", "viewer-ws")

    uid, tok = pool.add_user("multi@acme.test", "Multi", org_owner, "owner")
    pool.memberships[(org_admin, uid)] = "admin"
    pool.memberships[(org_viewer, uid)] = "viewer"

    repo = _RepoStub()
    repo.ingest_keys[org_owner] = [{"id": str(uuid4()), "name": "Owner Key", "key_prefix": "mt_live_own"}]
    repo.ingest_keys[org_admin] = [{"id": str(uuid4()), "name": "Admin Key", "key_prefix": "mt_live_adm"}]
    repo.ingest_keys[org_viewer] = [{"id": str(uuid4()), "name": "Secret Key", "key_prefix": "mt_live_sec"}]

    app = _make_app(pool, repo, default_org)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=DASHBOARD) as client:
        r_owner = await client.get(
            "/api/v1/setup", headers={"X-Metis-Workspace": "owner-ws"}, cookies={"metis_session": tok}
        )
        assert r_owner.status_code == 200
        assert r_owner.json()["keys"] == repo.ingest_keys[org_owner]

        r_admin = await client.get(
            "/api/v1/setup", headers={"X-Metis-Workspace": "admin-ws"}, cookies={"metis_session": tok}
        )
        assert r_admin.status_code == 200
        assert r_admin.json()["keys"] == repo.ingest_keys[org_admin]

        r_viewer = await client.get(
            "/api/v1/setup", headers={"X-Metis-Workspace": "viewer-ws"}, cookies={"metis_session": tok}
        )
        assert r_viewer.status_code == 200
        assert r_viewer.json()["keys"] == []


async def test_delete_workspace_blocks_billing_and_invalidates_key_cache(monkeypatch) -> None:
    _configure_shared_oidc(monkeypatch)
    default_org = uuid4()
    pool = _HardeningPool(default_org)
    ws_active_sub = pool.add_org("Active Sub", "active-sub")
    ws_pending_co = pool.add_org("Pending CO", "pending-co")
    ws_deletable = pool.add_org("Deletable", "deletable")

    owner_id, owner_tok = pool.add_user("owner@acme.test", "Owner", ws_active_sub, "owner")
    pool.memberships[(ws_pending_co, owner_id)] = "owner"
    pool.memberships[(ws_deletable, owner_id)] = "owner"

    pool.subscriptions[ws_active_sub] = {
        "stripe_subscription_id": "sub_active_fixture",
        "status": "active",
        "checkout_expires_at": None,
    }
    pool.subscriptions[ws_pending_co] = {
        "stripe_subscription_id": None,
        "status": "active",
        "checkout_expires_at": datetime.now(UTC) + timedelta(minutes=15),
    }
    pool.subscriptions[ws_deletable] = {
        "stripe_subscription_id": "sub_canceled_fixture",
        "status": "canceled",
        "checkout_expires_at": datetime.now(UTC) - timedelta(minutes=5),
    }

    key_cache = _KeyCacheStub()
    app = _make_app(pool, _RepoStub(), default_org, key_cache=key_cache)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=DASHBOARD) as client:
        r_sub = await client.delete(
            f"/api/v1/workspaces/{ws_active_sub}",
            headers={"X-Metis-Workspace": "active-sub", **CSRF_HEADER},
            cookies={"metis_session": owner_tok},
        )
        assert r_sub.status_code == 409
        assert ws_active_sub in pool.orgs
        assert key_cache.invalidate_calls == 0

        r_co = await client.delete(
            f"/api/v1/workspaces/{ws_pending_co}",
            headers={"X-Metis-Workspace": "pending-co", **CSRF_HEADER},
            cookies={"metis_session": owner_tok},
        )
        assert r_co.status_code == 409
        assert ws_pending_co in pool.orgs
        assert key_cache.invalidate_calls == 0

        r_ok = await client.delete(
            f"/api/v1/workspaces/{ws_deletable}",
            headers={"X-Metis-Workspace": "deletable", **CSRF_HEADER},
            cookies={"metis_session": owner_tok},
        )
        assert r_ok.status_code == 200
        assert r_ok.json() == {"deleted": True, "id": str(ws_deletable), "slug": "deletable"}
        assert ws_deletable not in pool.orgs
        assert (ws_deletable, owner_id) in pool.deletion_audits
        assert key_cache.invalidate_calls == 1


@pytest.mark.parametrize("limit", [0])
async def test_oidc_start_zero_rate_limit_disables_limiting(monkeypatch, limit: int) -> None:
    _configure_shared_oidc(monkeypatch)
    monkeypatch.setattr(settings, "oidc_start_rate_limit_per_min", limit)
    monkeypatch.setattr(settings, "oidc_start_global_rate_limit_per_min", limit)

    async def fake_discovery(_issuer: str) -> dict:
        return {"authorization_endpoint": "https://provider.example.test/authorize"}

    monkeypatch.setattr(oidc, "discover_oidc_config", fake_discovery)

    pool = _HardeningPool(uuid4())
    app = _make_app(pool, _RepoStub(), pool.default_org)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=DASHBOARD) as client:
        for _ in range(3):
            resp = await client.get("/api/v1/auth/oidc/start")
            assert resp.status_code == 302


async def test_workspace_audit_logs_pass_transaction_connection_and_set_tenant_rls(
    monkeypatch,
) -> None:
    _configure_shared_oidc(monkeypatch)
    monkeypatch.setattr(settings, "public_signup_enabled", True)

    default_org = uuid4()
    pool = _HardeningPool(default_org)
    org_acme = pool.add_org("Acme", "acme")
    _, owner_tok = pool.add_user("owner@acme.test", "Owner", org_acme, "owner")
    _, invitee_tok = pool.add_user("invitee@acme.test", "Invitee", None, None)
    repo = _RepoStub()

    app = _make_app(pool, repo, default_org)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=DASHBOARD) as client:
        r_ws = await client.post(
            "/api/v1/workspaces",
            headers=CSRF_HEADER,
            cookies={"metis_session": owner_tok},
            json={"name": "New Workspace"},
        )
        assert r_ws.status_code == 201
        created_audit = repo.audit_logs[-1]
        assert created_audit["action"] == "workspace.created"
        assert created_audit["connection"] is pool
        assert any(
            entry == f"set_config:('{r_ws.json()['id']}',)"
            for entry in pool.sql_log
        )

        r_inv = await client.post(
            "/api/v1/workspaces/invitations",
            headers={"X-Metis-Workspace": "acme", **CSRF_HEADER},
            cookies={"metis_session": owner_tok},
            json={"email": "invitee@acme.test", "role": "viewer"},
        )
        assert r_inv.status_code == 201
        assert repo.audit_logs[-1]["action"] == "workspace.member_invited"
        assert repo.audit_logs[-1]["connection"] is pool

        r_acc = await client.post(
            "/api/v1/workspaces/invitations/accept",
            headers=CSRF_HEADER,
            cookies={"metis_session": invitee_tok},
            json={"token": r_inv.json()["invite_token"]},
        )
        assert r_acc.status_code == 200
        accepted_audit = repo.audit_logs[-1]
        assert accepted_audit["action"] == "workspace.member_joined"
        assert accepted_audit["connection"] is pool
        assert any(
            entry == f"set_config:('{org_acme}',)"
            for entry in pool.sql_log
        )


async def test_oidc_callback_zero_workspace_quota_blocks_signup(monkeypatch) -> None:
    _configure_shared_oidc(monkeypatch)
    monkeypatch.setattr(settings, "public_signup_enabled", True)
    monkeypatch.setattr(settings, "max_workspaces_per_user", 0)
    monkeypatch.setattr(settings, "oidc_bootstrap_owner_email", "")

    async def fake_discovery(_issuer: str) -> dict:
        return {"authorization_endpoint": "https://provider.example.test/authorize"}

    async def fake_userinfo(**_kwargs):
        return oidc.OidcUserInfo("sub-zero-quota", "zero@acme.test", True, "Zero Quota")

    monkeypatch.setattr(oidc, "discover_oidc_config", fake_discovery)
    monkeypatch.setattr(oidc, "exchange_code_and_fetch_userinfo", fake_userinfo)

    default_org = uuid4()
    pool = _HardeningPool(default_org)
    orig_fetchrow = pool.fetchrow
    orig_fetchval = pool.fetchval

    async def oidc_fetchrow(sql: str, *args):
        if "DELETE FROM oidc_auth_states" in sql:
            return pool.oidc_states.pop(args[0], None)
        if "FROM users" in sql and "provider_subject" in sql:
            return None
        if "INSERT INTO users" in sql:
            uid = uuid4()
            row = {"id": uid, "email": args[0], "display_name": args[1]}
            pool.users[uid] = row
            return row
        return await orig_fetchrow(sql, *args)

    async def oidc_fetchval(sql: str, *args):
        if "SELECT count(*) FROM org_memberships WHERE user_id = $1" in sql:
            return sum(1 for (_, u) in pool.memberships if u == args[0])
        return await orig_fetchval(sql, *args)

    pool.fetchrow = oidc_fetchrow  # type: ignore[method-assign]
    pool.fetchval = oidc_fetchval  # type: ignore[method-assign]

    app = _make_app(pool, _RepoStub(), default_org)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=DASHBOARD) as client:
        started = await client.get("/api/v1/auth/oidc/start")
        state = started.headers["location"].split("state=")[1].split("&")[0]
        resp = await client.get(
            "/api/v1/auth/oidc/callback",
            params={"state": state, "code": "fixture"},
        )
        assert resp.status_code == 403
        assert resp.json()["detail"] == "Workspace creation is disabled"
        assert len(pool.orgs) == 1
        assert len(pool.memberships) == 0


async def test_workspace_creation_returns_conflict_when_slug_is_concurrently_claimed(monkeypatch):
    _configure_shared_oidc(monkeypatch)
    monkeypatch.setattr(settings, "public_signup_enabled", True)
    monkeypatch.setattr(settings, "max_workspaces_per_user", 5)
    pool = _HardeningPool(uuid4())
    _, token = pool.add_user("new@example.test", "New user")
    fetchrow = pool.fetchrow

    async def concurrent_insert(statement, *args):
        if "INSERT INTO organizations" in statement:
            assert "ON CONFLICT (slug) DO NOTHING" in statement
            return None
        return await fetchrow(statement, *args)

    monkeypatch.setattr(pool, "fetchrow", concurrent_insert)
    app = _make_app(pool, _RepoStub(), pool.default_org)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=DASHBOARD, cookies={"metis_session": token},
    ) as client:
        response = await client.post(
            "/api/v1/workspaces", headers=CSRF_HEADER, json={"name": "New workspace", "slug": "new-workspace"},
        )
    assert response.status_code == 409


@pytest.mark.parametrize(("picture", "expected"), [
    ("p" * 2049, None),
    ("http://cdn.example.test/avatar.png", None),
    ("javascript:preview()", None),
    ("https:///avatar.png", None),
    ("https://cdn.example.test:bad/avatar.png", None),
    ("https://name@cdn.example.test/avatar.png", None),
    ("https://cdn.example.test/avatar.png", "https://cdn.example.test/avatar.png"),
])
async def test_oidc_userinfo_validates_avatar_url(monkeypatch, picture, expected):
    endpoint = "https://provider.example.test"

    async def discover(_issuer):
        return {"token_endpoint": endpoint + "/token", "jwks_uri": endpoint + "/keys", "userinfo_endpoint": endpoint + "/me"}

    def provider(request):
        if request.url.path == "/token":
            return httpx.Response(200, json={"access_token": "fixture", "id_token": "fixture"})
        return httpx.Response(200, json={
            "sub": "user", "email": "user@example.test", "email_verified": True, "picture": picture,
        })

    def client(**_kwargs):
        return httpx_client(transport=httpx.MockTransport(provider))

    httpx_client = httpx.AsyncClient
    monkeypatch.setattr(oidc, "discover_oidc_config", discover)
    monkeypatch.setattr(oidc, "_verify_id_token", lambda *_args: {"sub": "user"})
    monkeypatch.setattr(oidc.httpx, "AsyncClient", client)
    assert (await oidc.exchange_code_and_fetch_userinfo("code", "verifier", "nonce")).avatar_url == expected
