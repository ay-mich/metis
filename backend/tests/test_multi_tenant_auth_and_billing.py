from __future__ import annotations

import hashlib
import hmac
import json
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from pydantic import ValidationError

from metis import oidc
from metis.analytics.router import router as analytics_router
from metis.auth import _user_session_generation
from metis.cloud import billing
from metis.cloud.billing import (
    router as billing_router,
)
from metis.cloud.billing import (
    verify_stripe_signature,
)
from metis.cloud.billing import (
    webhook_router as billing_webhook_router,
)
from metis.config import Settings, settings
from metis.dashboard_security import DashboardSecurityMiddleware
from metis.db import hash_api_key
from metis.oidc import email_domain_allowed, generate_pkce_pair
from metis.workspaces import router as workspaces_router

DASHBOARD = "https://metis.example.test"
SESSION_SECRET = "session-hmac-multi-tenant-test-0123456789"
CSRF_HEADER = {"X-Metis-CSRF": "1"}


class _MultiTenantPool:
    """In-memory asyncpg pool stub supporting users, sessions, memberships, and billing."""

    def __init__(self, default_org: UUID, org_a: UUID, org_b: UUID) -> None:
        self.default_org = default_org
        self.orgs: dict[UUID, dict] = {
            org_a: {"id": org_a, "name": "Acme Corp", "slug": "acme", "created_at": datetime.now(UTC)},
            org_b: {"id": org_b, "name": "Beta Labs", "slug": "beta", "created_at": datetime.now(UTC)},
        }
        self.users: dict[UUID, dict] = {}
        self.memberships: dict[tuple[UUID, UUID], str] = {}
        self.sessions: dict[tuple[UUID, str], dict] = {}
        self.subscriptions: dict[UUID, dict] = {}
        self.oidc_states: dict[str, dict] = {}

    @asynccontextmanager
    async def acquire(self):
        yield self

    @asynccontextmanager
    async def transaction(self):
        yield self

    def add_user(self, user_id: UUID, email: str, display_name: str, org_id: UUID, role: str) -> str:
        self.users[user_id] = {"id": user_id, "email": email, "display_name": display_name}
        self.memberships[(org_id, user_id)] = role
        token = f"tok_{user_id.hex}_123456"  # 43 chars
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
        return token

    async def fetchval(self, sql: str, *args):
        if "FROM org_subscriptions WHERE stripe_customer_id" in sql:
            return next((org_id for org_id, row in self.subscriptions.items()
                         if row["stripe_customer_id"] == args[0]), None)
        if "SELECT role FROM org_memberships" in sql:
            return self.memberships.get((args[0], args[1]))
        if "SELECT EXISTS (SELECT 1 FROM org_memberships" in sql:
            return any(o == args[0] and role == "owner" for (o, _), role in self.memberships.items())
        return None

    async def fetchrow(self, sql: str, *args):
        if "DELETE FROM oidc_auth_states" in sql:
            return self.oidc_states.pop(args[0], None)
        if "FOR UPDATE OF m" in sql:
            role = self.memberships.get((args[0], args[1]))
            return {"role": role, "email": self.users[args[1]]["email"]} if role else None

        if "FROM dashboard_sessions" in sql:
            org_id, token_hash = args
            row = self.sessions.get((org_id, token_hash))
            return row if row and row["expires_at"] > datetime.now(UTC) else None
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
        if "FROM org_subscriptions" in sql:
            return self.subscriptions.get(args[0])
        return None

    async def fetch(self, sql: str, *args):
        if "FROM org_memberships m" in sql:
            (user_id,) = args
            return [
                {
                    "id": oid,
                    "name": self.orgs[oid]["name"],
                    "slug": self.orgs[oid]["slug"],
                    "role": role,
                    "created_at": self.orgs[oid]["created_at"],
                }
                for (oid, uid), role in self.memberships.items()
                if uid == user_id
            ]
        return []

    async def execute(self, sql: str, *args):
        if "INSERT INTO oidc_auth_states" in sql:
            digest, verifier, nonce, redirect, _ = args
            self.oidc_states[digest] = {
                "code_verifier": verifier, "nonce": nonce, "redirect_to": redirect,
            }
        elif "INSERT INTO org_subscriptions" in sql:
            self.subscriptions.setdefault(args[0], {
                "plan": "free", "status": "active", "stripe_customer_id": None,
                "stripe_subscription_id": None, "seat_limit": None, "current_period_end": None,
                "has_customer": False, "checkout_attempt": None, "checkout_plan": None,
                "checkout_expires_at": None,
            })
        elif "SET stripe_customer_id" in sql:
            self.subscriptions[args[0]].update(stripe_customer_id=args[1], has_customer=True)
        elif "SET checkout_attempt" in sql:
            self.subscriptions[args[0]].update(
                checkout_attempt=args[1], checkout_plan=args[2], checkout_expires_at=args[3],
            )
        elif "SET plan = $2" in sql:
            org_id, plan, status, seat_limit, period_end, sub_id, clear_checkout = args
            self.subscriptions[org_id].update(
                plan=plan, status=status, seat_limit=seat_limit,
                current_period_end=period_end, stripe_subscription_id=sub_id,
            )
            if clear_checkout:
                self.subscriptions[org_id].update(
                    checkout_attempt=None, checkout_plan=None, checkout_expires_at=None,
                )


class _RepoStub:
    def __init__(self) -> None:
        self.queried_orgs: list[UUID] = []

    async def get_teams(self, org_id: UUID) -> list[str]:
        self.queried_orgs.append(org_id)
        return [f"team-{org_id.hex[:6]}"]

    async def record_audit_log(self, **kwargs):
        pass


def _make_app(pool: _MultiTenantPool, repo: _RepoStub, default_org: UUID) -> FastAPI:
    app = FastAPI()
    app.add_middleware(DashboardSecurityMiddleware)
    app.include_router(analytics_router)
    app.include_router(workspaces_router)
    app.include_router(oidc.router)
    app.include_router(billing_router)
    app.include_router(billing_webhook_router)
    app.state.pool = pool
    app.state.analytics_repo = repo
    app.state.default_org_id = default_org
    app.state.demo_org_id = uuid4()
    return app


def test_oidc_and_billing_settings_validation() -> None:
    # Self-hosted OIDC requires client ID, client secret, HTTPS issuer, and session secret
    with pytest.raises(ValidationError, match="OIDC_CLIENT_ID"):
        Settings(_env_file=None, auth_mode="oidc", session_secret=SESSION_SECRET)
    with pytest.raises(ValidationError, match="HTTPS"):
        Settings(
            _env_file=None,
            auth_mode="oidc",
            oidc_issuer_url="http://insecure.example",
            oidc_client_id="cid",
            oidc_client_secret="csecret",
            session_secret=SESSION_SECRET,
        )
    # Billing disabled by default requires zero Stripe secrets
    self_hosted = Settings(
        _env_file=None,
        deployment_mode="shared",
        public_url=DASHBOARD,
        auth_mode="oidc",
        oidc_client_id="cid",
        oidc_client_secret="csecret",
        session_secret=SESSION_SECRET,
    )
    assert self_hosted.billing_enabled is False
    assert self_hosted.public_signup_enabled is False

    # Enabling billing requires Stripe secrets
    with pytest.raises(ValidationError, match="STRIPE_SECRET_KEY"):
        Settings(_env_file=None, billing_enabled=True)


def test_pkce_and_domain_allowlist() -> None:
    verifier, challenge = generate_pkce_pair()
    assert len(verifier) >= 43
    assert verifier != challenge
    assert email_domain_allowed("alice@acme.com", "")
    assert email_domain_allowed("alice@acme.com", "acme.com, partner.io")
    assert not email_domain_allowed("alice@other.com", "acme.com, partner.io")


async def test_multi_tenant_workspace_isolation_and_rbac(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "auth_mode", "oidc")
    monkeypatch.setattr(settings, "public_url", DASHBOARD)
    monkeypatch.setattr(settings, "oidc_client_id", "cid")
    monkeypatch.setattr(settings, "oidc_client_secret", "csecret")
    monkeypatch.setattr(settings, "session_secret", SESSION_SECRET)
    monkeypatch.setattr(settings, "billing_enabled", False)

    default_org, org_a, org_b = uuid4(), uuid4(), uuid4()
    pool = _MultiTenantPool(default_org, org_a, org_b)
    repo = _RepoStub()
    alice_token = pool.add_user(uuid4(), "alice@acme.com", "Alice", org_a, "owner")
    bob_token = pool.add_user(uuid4(), "bob@beta.com", "Bob", org_b, "viewer")
    admin_id = uuid4()
    admin_token = pool.add_user(admin_id, "admin@acme.com", "Admin", org_a, "admin")
    app = _make_app(pool, repo, default_org)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=DASHBOARD) as client:
        # Alice reads her own workspace (Acme)
        r = await client.get(
            "/api/v1/teams",
            headers={"X-Metis-Workspace": "acme"},
            cookies={"metis_session": alice_token},
        )
        assert r.status_code == 200
        assert repo.queried_orgs[-1] == org_a

        # Alice is blocked from Beta Labs
        r = await client.get(
            "/api/v1/teams",
            headers={"X-Metis-Workspace": "beta"},
            cookies={"metis_session": alice_token},
        )
        assert r.status_code == 403

        # Bob (viewer) can read Beta Labs, but cannot read Acme or mutate Beta Labs
        r = await client.get(
            "/api/v1/teams",
            headers={"X-Metis-Workspace": "beta"},
            cookies={"metis_session": bob_token},
        )
        assert r.status_code == 200
        assert repo.queried_orgs[-1] == org_b

        r = await client.get(
            "/api/v1/teams",
            headers={"X-Metis-Workspace": "acme"},
            cookies={"metis_session": bob_token},
        )
        assert r.status_code == 403

        r = await client.post(
            "/api/v1/workspaces/invitations",
            headers={"X-Metis-Workspace": "beta", **CSRF_HEADER},
            cookies={"metis_session": bob_token},
            json={"email": "new@beta.com", "role": "viewer"},
        )
        assert r.status_code == 403

        changed = await client.patch(
            f"/api/v1/workspaces/members/{admin_id}",
            headers={"X-Metis-Workspace": "acme", **CSRF_HEADER},
            cookies={"metis_session": admin_token}, json={"role": "owner"},
        )
        assert changed.status_code == 403
        assert pool.memberships[org_a, admin_id] == "admin"

        # Auth status exposes named user & feature flags
        status = await client.get("/api/v1/auth/status", cookies={"metis_session": alice_token})
        assert status.status_code == 200
        body = status.json()
        assert body["authenticated"] is True
        assert body["oidc_enabled"] is True
        assert body["billing_enabled"] is False
        assert body["user"]["email"] == "alice@acme.com"


def test_stripe_webhook_signature_verification() -> None:
    secret = "whsec_test_secret_1234567890"
    payload = b'{"type":"checkout.session.completed"}'
    ts = int(time.time())
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()

    assert verify_stripe_signature(payload, f"t={ts},v1={sig}", secret, now=ts)
    assert not verify_stripe_signature(payload + b" ", f"t={ts},v1={sig}", secret, now=ts)
    assert not verify_stripe_signature(payload, f"t={ts - 600},v1={sig}", secret, now=ts)
    assert not verify_stripe_signature(payload, "invalid", secret, now=ts)


async def test_optional_billing_disabled_and_webhook_sync(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "auth_mode", "oidc")
    monkeypatch.setattr(settings, "public_url", DASHBOARD)
    monkeypatch.setattr(settings, "oidc_client_id", "cid")
    monkeypatch.setattr(settings, "oidc_client_secret", "csecret")
    monkeypatch.setattr(settings, "session_secret", SESSION_SECRET)

    default_org, org_a, org_b = uuid4(), uuid4(), uuid4()
    pool = _MultiTenantPool(default_org, org_a, org_b)
    repo = _RepoStub()
    alice_token = pool.add_user(uuid4(), "alice@acme.com", "Alice", org_a, "owner")
    app = _make_app(pool, repo, default_org)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=DASHBOARD) as client:
        # Billing OFF (self-hosted default)
        monkeypatch.setattr(settings, "billing_enabled", False)
        r = await client.get("/api/v1/billing/status", cookies={"metis_session": alice_token})
        assert r.status_code == 200
        assert r.json()["plan"] == "self_hosted"
        assert r.json()["billing_enabled"] is False

        r = await client.post(
            "/api/v1/billing/checkout",
            headers=CSRF_HEADER,
            cookies={"metis_session": alice_token},
            json={"plan": "pro"},
        )
        assert r.status_code == 404

        # Billing ON (Metis Cloud)
        wh_secret = "whsec_cloud_test_secret_0123456789"
        monkeypatch.setattr(settings, "billing_enabled", True)
        monkeypatch.setattr(settings, "stripe_secret_key", "sk_test_0123456789")
        monkeypatch.setattr(settings, "stripe_webhook_secret", wh_secret)

        monkeypatch.setattr(settings, "stripe_price_id_pro", "price_pro_fixture")
        monkeypatch.setattr(settings, "stripe_price_id_team", "price_team_fixture")
        call_keys = []
        subscriptions = []

        async def stripe(method, path, data, *, idempotency_key=None):
            if path == "/customers":
                return {"id": "cus_acme_123"}
            if path == "/subscriptions":
                return {"data": subscriptions}
            assert path == "/checkout/sessions"
            assert data["customer"] == "cus_acme_123"
            call_keys.append(idempotency_key)
            return {"url": "https://checkout.example.test/session"}

        monkeypatch.setattr(billing, "_stripe_request", stripe)
        for _ in range(2):
            checkout = await client.post(
                "/api/v1/billing/checkout", headers=CSRF_HEADER,
                cookies={"metis_session": alice_token}, json={"plan": "pro"},
            )
            assert checkout.status_code == 200
        assert call_keys[0] and call_keys[0] == call_keys[1]
        changed = await client.post(
            "/api/v1/billing/checkout", headers=CSRF_HEADER,
            cookies={"metis_session": alice_token}, json={"plan": "team"},
        )
        assert changed.status_code == 409
        subscriptions.append({
            "id": "sub_current", "status": "active",
            "items": {"data": [{"price": {"id": "price_pro_fixture"}}]},
        })
        # An older cancellation is reconciled with Stripe's current active subscription.
        event = {
            "type": "customer.subscription.deleted",
            "data": {"object": {"id": "sub_old", "customer": "cus_acme_123", "status": "canceled"}},
        }
        raw = json.dumps(event).encode("utf-8")
        ts = int(time.time())
        sig = hmac.new(wh_secret.encode(), f"{ts}.".encode() + raw, hashlib.sha256).hexdigest()

        for _ in range(2):
            wh = await client.post(
                "/api/v1/billing/webhook",
                content=raw,
                headers={"Stripe-Signature": f"t={ts},v1={sig}", "Content-Type": "application/json"},
            )
            assert wh.status_code == 200
        assert pool.subscriptions[org_a]["stripe_subscription_id"] == "sub_current"

        st = await client.get(
            "/api/v1/billing/status",
            headers={"X-Metis-Workspace": "acme"},
            cookies={"metis_session": alice_token},
        )
        assert st.status_code == 200
        assert st.json()["plan"] == "pro"
        assert st.json()["seat_limit"] == 50


def test_oidc_id_token_requires_signed_issuer_audience_and_nonce(monkeypatch) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(oidc, "_jwks_client", lambda url: SimpleNamespace(
        get_signing_key_from_jwt=lambda token: key.public_key(),
    ))
    monkeypatch.setattr(settings, "oidc_client_id", "metis-test")
    now = int(time.time())
    claims = {
        "iss": settings.oidc_issuer_url, "aud": "metis-test",
        "exp": now + 300, "iat": now, "sub": "person", "nonce": "flow",
    }
    signed = jwt.encode(claims, key, algorithm="RS256")
    assert oidc._verify_id_token(signed, "https://issuer.example.test/keys", "flow")["sub"] == "person"
    with pytest.raises(ValueError, match="nonce"):
        oidc._verify_id_token(signed, "https://issuer.example.test/keys", "other-flow")
    wrong_audience = jwt.encode({**claims, "aud": "other-app"}, key, algorithm="RS256")
    with pytest.raises(jwt.InvalidAudienceError):
        oidc._verify_id_token(wrong_audience, "https://issuer.example.test/keys", "flow")


async def test_oidc_callback_requires_browser_and_invite_when_signup_disabled(monkeypatch) -> None:
    monkeypatch.setattr(settings, "auth_mode", "oidc")
    monkeypatch.setattr(settings, "public_url", DASHBOARD)
    monkeypatch.setattr(settings, "public_signup_enabled", False)
    monkeypatch.setattr(settings, "oidc_bootstrap_owner_email", "")
    default_org = uuid4()
    pool = _MultiTenantPool(default_org, uuid4(), uuid4())
    app = _make_app(pool, _RepoStub(), default_org)

    async def discovery(issuer):
        return {"authorization_endpoint": "https://provider.example.test/authorize"}

    async def verified_user(**kwargs):
        return oidc.OidcUserInfo("fixture-subject", "someone@example.test", True, "Someone")

    monkeypatch.setattr(oidc, "discover_oidc_config", discovery)
    monkeypatch.setattr(oidc, "exchange_code_and_fetch_userinfo", verified_user)
    transport = httpx.ASGITransport(app=app)
    async with (
        httpx.AsyncClient(transport=transport, base_url=DASHBOARD) as first,
        httpx.AsyncClient(transport=transport, base_url=DASHBOARD) as second,
    ):
        start = await first.get("/api/v1/auth/oidc/start")
        assert start.status_code == 302
        params = {"state": parse_qs(urlsplit(start.headers["location"]).query)["state"][0], "code": "fixture"}
        assert (await second.get("/api/v1/auth/oidc/callback", params=params)).status_code == 400
        assert (await first.get("/api/v1/auth/oidc/callback", params=params)).status_code == 403
        assert pool.memberships == {}
