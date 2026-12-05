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
from metis.analytics.repository import AnalyticsRepository
from metis.analytics.router import router as analytics_router
from metis.auth import _session_generation, _user_session_generation
from metis.cloud import billing
from metis.cloud.billing import (
    SeatLimitExceededError,
    verify_stripe_signature,
)
from metis.cloud.billing import (
    router as billing_router,
)
from metis.cloud.billing import (
    webhook_router as billing_webhook_router,
)
from metis.config import Settings, settings
from metis.dashboard_security import DashboardSecurityMiddleware
from metis.db import hash_api_key
from metis.ingest.worker import IngestWorker
from metis.models import ApiEvent, SeatPing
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
        self.seats: dict[tuple[UUID, str], bool] = {}
        self.active_connections = 0

    @asynccontextmanager
    async def acquire(self):
        self.active_connections += 1
        try:
            yield self
        finally:
            self.active_connections -= 1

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

    def add_password_session(self, role: str = "admin") -> str:
        token = f"pwd_{uuid4().hex}_123456"  # 43 chars
        assert len(token) == 43
        self.sessions[(self.default_org, hash_api_key(token))] = {
            "role": role,
            "credential_generation": _session_generation(role),
            "user_id": None,
            "auth_method": "password",
            "email": None,
            "display_name": None,
            "expires_at": datetime.now(UTC) + timedelta(hours=1),
        }
        return token

    async def fetchval(self, sql: str, *args):
        if "SELECT id FROM organizations" in sql and "FOR KEY SHARE" in sql:
            return args[0] if args[0] in self.orgs or args[0] == self.default_org else None
        if "SELECT COUNT(*) FROM seats" in sql and "is_licensed = TRUE" in sql:
            return sum(
                1 for (oid, _), is_lic in self.seats.items() if oid == args[0] and is_lic
            )
        if "SELECT stripe_customer_id FROM org_subscriptions" in sql:
            row = self.subscriptions.get(args[0])
            return row.get("stripe_customer_id") if row else None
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
        if "SELECT org_id, updated_at" in sql and "FROM org_subscriptions" in sql:
            for org_id, row in self.subscriptions.items():
                if row["stripe_customer_id"] == args[0]:
                    return {
                        "org_id": org_id,
                        "updated_at": row["updated_at"],
                        **{key: row.get(key) for key in (
                            "checkout_attempt", "checkout_session_attempt", "checkout_session_id",
                        )},
                    }
            return None
        if "FROM org_subscriptions" in sql:
            row = self.subscriptions.get(args[0])
            return {"org_id": args[0], **row} if row is not None else None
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
            seat_limit = args[1] if len(args) > 1 else None
            self.subscriptions.setdefault(args[0], {
                "plan": "free", "status": "active", "stripe_customer_id": None,
                "stripe_subscription_id": None, "seat_limit": seat_limit, "current_period_end": None,
                "has_customer": False, "checkout_attempt": None, "checkout_plan": None, "checkout_session_attempt": None,
                "checkout_expires_at": None, "checkout_correlated_attempt": None, "updated_at": datetime.now(UTC),
            })
        elif "SET stripe_customer_id" in sql:
            if self.subscriptions[args[0]].get("stripe_customer_id") is None:
                self.subscriptions[args[0]].update(stripe_customer_id=args[1], has_customer=True)
        elif "SET checkout_attempt = NULL" in sql:
            sub = self.subscriptions.get(args[0])
            if (
                sub and sub.get("checkout_attempt") == args[1] and sub["stripe_customer_id"] == args[2]
                and (not args[3] or sub.get("checkout_session_attempt") != args[1])
                and (sub["stripe_subscription_id"] is None or sub["status"] == "canceled")
            ):
                sub.update(
                    checkout_attempt=None, checkout_plan=None, checkout_expires_at=None,
                    checkout_correlated_attempt=None,
                )
        elif "SET checkout_attempt" in sql:
            self.subscriptions[args[0]].update(
                checkout_attempt=args[1], checkout_plan=args[2], checkout_expires_at=args[3],
                checkout_correlated_attempt=args[1], checkout_scoped_attempt=args[1],
            )
        elif "SET checkout_scoped_attempt = $4" in sql:
            org_id, attempt, customer, scoped, correlated, session_id = args
            sub = self.subscriptions[org_id]
            if sub["checkout_attempt"] == attempt and sub["stripe_customer_id"] == customer:
                sub.update(
                    checkout_scoped_attempt=scoped, checkout_correlated_attempt=correlated,
                    checkout_session_attempt=attempt, checkout_session_id=session_id,
                )
                return "UPDATE 1"
            return "UPDATE 0"
        elif "SET plan = $2" in sql:
            org_id, plan, status, seat_limit, period_end, sub_id, clear_checkout = args
            self.subscriptions[org_id].update(
                plan=plan, status=status, seat_limit=seat_limit,
                current_period_end=period_end, stripe_subscription_id=sub_id,
                updated_at=datetime.now(UTC),
            )
            if clear_checkout:
                self.subscriptions[org_id].update(
                    checkout_attempt=None, checkout_plan=None, checkout_expires_at=None,
                    checkout_correlated_attempt=None,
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
    secret = "webhook_fixture_signing_value"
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
        wh_secret = "webhook_cloud_fixture_value"
        monkeypatch.setattr(settings, "billing_enabled", True)
        monkeypatch.setattr(settings, "stripe_secret_key", "stripe_fixture_api_key")
        monkeypatch.setattr(settings, "stripe_webhook_secret", wh_secret)

        monkeypatch.setattr(settings, "stripe_price_id_pro", "price_pro_fixture")
        monkeypatch.setattr(settings, "stripe_price_id_team", "price_team_fixture")
        call_keys = []
        subscriptions = []

        pool.seats[(org_a, "alice@acme.com")] = True
        pool.seats[(org_a, "bob@acme.com")] = True
        pool.seats[(org_a, "carol@acme.com")] = False

        async def stripe(method, path, data, *, idempotency_key=None):
            assert pool.active_connections == 0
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
        assert st.json()["licensed_seats"] == 2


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


async def test_billing_checkout_and_portal_owner_only_for_oidc_and_password_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "auth_mode", "hybrid")
    monkeypatch.setattr(settings, "public_url", DASHBOARD)
    monkeypatch.setattr(settings, "oidc_client_id", "cid")
    monkeypatch.setattr(settings, "oidc_client_secret", "csecret")
    monkeypatch.setattr(settings, "admin_password", "admin-pass-fixture")
    monkeypatch.setattr(settings, "session_secret", SESSION_SECRET)
    monkeypatch.setattr(settings, "billing_enabled", True)
    monkeypatch.setattr(settings, "stripe_secret_key", "stripe_fixture_api_key")
    monkeypatch.setattr(settings, "stripe_webhook_secret", "webhook_cloud_fixture_value")
    monkeypatch.setattr(settings, "stripe_price_id_pro", "price_pro_fixture")
    monkeypatch.setattr(settings, "stripe_price_id_team", "price_team_fixture")

    default_org, org_b = uuid4(), uuid4()
    pool = _MultiTenantPool(default_org, default_org, org_b)
    pool.orgs[default_org] = {
        "id": default_org,
        "name": "Default Org",
        "slug": "default",
        "created_at": datetime.now(UTC),
    }
    owner_token = pool.add_user(uuid4(), "owner@acme.com", "Owner", default_org, "owner")
    admin_token = pool.add_user(uuid4(), "admin@acme.com", "Admin", default_org, "admin")
    viewer_token = pool.add_user(uuid4(), "viewer@acme.com", "Viewer", default_org, "viewer")
    password_admin_token = pool.add_password_session()
    app = _make_app(pool, _RepoStub(), default_org)

    async def fake_stripe(method, path, data, *, idempotency_key=None):
        assert pool.active_connections == 0
        if path == "/customers":
            return {"id": "cus_owner_1"}
        if path == "/subscriptions":
            return {"data": []}
        if path == "/checkout/sessions":
            return {"url": "https://checkout.example.test/session"}
        if path == "/billing_portal/sessions":
            return {"url": "https://portal.example.test/session"}
        raise AssertionError(f"Unexpected Stripe path: {path}")

    monkeypatch.setattr(billing, "_stripe_request", fake_stripe)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=DASHBOARD) as client:
        for denied_token in (admin_token, viewer_token):
            r_chk = await client.post(
                "/api/v1/billing/checkout",
                headers=CSRF_HEADER,
                cookies={"metis_session": denied_token},
                json={"plan": "pro"},
            )
            assert r_chk.status_code == 403
            r_prt = await client.post(
                "/api/v1/billing/portal",
                headers=CSRF_HEADER,
                cookies={"metis_session": denied_token},
            )
            assert r_prt.status_code == 403

        # OIDC owner is allowed
        ok_chk = await client.post(
            "/api/v1/billing/checkout",
            headers=CSRF_HEADER,
            cookies={"metis_session": owner_token},
            json={"plan": "pro"},
        )
        assert ok_chk.status_code == 200
        ok_prt = await client.post(
            "/api/v1/billing/portal",
            headers=CSRF_HEADER,
            cookies={"metis_session": owner_token},
        )
        assert ok_prt.status_code == 200

        # Password-mode admin (no OIDC user_id) remains allowed
        pwd_chk = await client.post(
            "/api/v1/billing/checkout",
            headers=CSRF_HEADER,
            cookies={"metis_session": password_admin_token},
            json={"plan": "pro"},
        )
        assert pwd_chk.status_code == 200
        pwd_prt = await client.post(
            "/api/v1/billing/portal",
            headers=CSRF_HEADER,
            cookies={"metis_session": password_admin_token},
        )
        assert pwd_prt.status_code == 200


async def test_billing_webhook_rate_limiting_and_stale_ordering_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wh_secret = "webhook_cloud_fixture_value"
    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "auth_mode", "oidc")
    monkeypatch.setattr(settings, "public_url", DASHBOARD)
    monkeypatch.setattr(settings, "oidc_client_id", "cid")
    monkeypatch.setattr(settings, "oidc_client_secret", "csecret")
    monkeypatch.setattr(settings, "session_secret", SESSION_SECRET)
    monkeypatch.setattr(settings, "billing_enabled", True)
    monkeypatch.setattr(settings, "stripe_secret_key", "stripe_fixture_api_key")
    monkeypatch.setattr(settings, "stripe_webhook_secret", wh_secret)
    monkeypatch.setattr(settings, "stripe_price_id_pro", "price_pro_fixture")
    monkeypatch.setattr(settings, "stripe_price_id_team", "price_team_fixture")
    monkeypatch.setattr(settings, "billing_webhook_rate_limit_per_min", 2)
    monkeypatch.setattr(settings, "billing_webhook_global_rate_limit_per_min", 10)

    default_org, org_a, org_b = uuid4(), uuid4(), uuid4()
    pool = _MultiTenantPool(default_org, org_a, org_b)
    t_old = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    t_new = datetime(2026, 12, 1, 10, 5, tzinfo=UTC)
    pool.subscriptions[org_a] = {
        "plan": "team",
        "status": "active",
        "stripe_customer_id": "cus_stale_test",
        "stripe_subscription_id": "sub_newer",
        "seat_limit": 250,
        "current_period_end": None,
        "has_customer": True,
        "checkout_attempt": None,
        "checkout_plan": None,
        "checkout_expires_at": None,
        "updated_at": t_new,
    }
    pool.subscriptions[org_a]["updated_at"] = t_old
    stripe_calls = 0
    app = _make_app(pool, _RepoStub(), default_org)

    async def stale_stripe(method, path, data, *, idempotency_key=None):
        nonlocal stripe_calls
        stripe_calls += 1
        assert pool.active_connections == 0
        assert path == "/subscriptions"
        if stripe_calls == 1:
            # A second webhook commits while the first Stripe read is in flight.
            pool.subscriptions[org_a]["updated_at"] = t_new
        return {"data": [{
            "id": "sub_older" if stripe_calls == 1 else "sub_newer",
            "status": "active",
            "items": {"data": [{"price": {"id": "price_pro_fixture" if stripe_calls == 1 else "price_team_fixture"}}]},
        }]}

    monkeypatch.setattr(billing, "_stripe_request", stale_stripe)

    event = {
        "type": "customer.subscription.updated",
        "data": {"object": {"id": "sub_older", "customer": "cus_stale_test", "status": "active"}},
    }
    raw = json.dumps(event).encode("utf-8")
    ts = int(time.time())
    sig = hmac.new(wh_secret.encode(), f"{ts}.".encode() + raw, hashlib.sha256).hexdigest()
    headers = {"Stripe-Signature": f"t={ts},v1={sig}", "Content-Type": "application/json"}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=DASHBOARD) as client:
        # 1st delivery: stale ordering guard prevents overwriting newer team subscription
        r1 = await client.post("/api/v1/billing/webhook", content=raw, headers=headers)
        assert r1.status_code == 200
        assert r1.json() == {"received": True}
        assert stripe_calls == 2
        assert pool.subscriptions[org_a]["plan"] == "team"
        assert pool.subscriptions[org_a]["stripe_subscription_id"] == "sub_newer"

        # 2nd delivery allowed; 3rd exceeds per-IP limit of 2 -> 429 + Retry-After: 60
        r2 = await client.post("/api/v1/billing/webhook", content=raw, headers=headers)
        assert r2.status_code == 200
        r3 = await client.post("/api/v1/billing/webhook", content=raw, headers=headers)
        assert r3.status_code == 429
        assert r3.headers["Retry-After"] == "60"

        # Global rate limit enforcement
        monkeypatch.setattr(settings, "billing_webhook_rate_limit_per_min", 100)
        monkeypatch.setattr(settings, "billing_webhook_global_rate_limit_per_min", 1)
        g1 = await client.post("/api/v1/billing/webhook", content=raw, headers=headers)
        assert g1.status_code == 200
        g2 = await client.post("/api/v1/billing/webhook", content=raw, headers=headers)
        assert g2.status_code == 429
        assert g2.headers["Retry-After"] == "60"


class _SeatLimitPool:
    """In-memory asyncpg pool stub for seat-limit tests on repository & worker."""

    def __init__(self) -> None:
        self.subscriptions: dict[UUID, dict] = {}
        self.seats: dict[tuple[UUID, str], dict] = {}
        self.daily_stats: list[tuple] = []
        self.api_events: list[tuple] = []
        self.audit_logs: list[tuple] = []

    @asynccontextmanager
    async def acquire(self):
        yield self

    @asynccontextmanager
    async def transaction(self):
        yield self

    async def fetchval(self, sql: str, *args):
        norm = " ".join(sql.split())
        if "SELECT 1 FROM org_subscriptions" in norm:
            return 1 if args[0] in self.subscriptions else None
        if "SELECT is_licensed FROM seats" in norm:
            row = self.seats.get((args[0], args[1]))
            return row["is_licensed"] if row is not None else None
        if "SELECT 1 FROM daily_user_stats" in norm:
            return 1 if any(r[0] == args[0] and r[2] == args[1] for r in self.daily_stats) else None
        if "NOT (user_identifier = ANY($2::text[]))" in norm:
            org_id, excluded = args
            excluded_set = set(excluded)
            return sum(
                1
                for (oid, uid), s in self.seats.items()
                if oid == org_id and s["is_licensed"] and uid not in excluded_set
            )
        if "SELECT COUNT(*)" in norm and "FROM seats" in norm and "is_licensed = TRUE" in norm:
            org_id = args[0]
            return sum(
                1 for (oid, _), s in self.seats.items() if oid == org_id and s["is_licensed"]
            )
        return None

    async def fetchrow(self, sql: str, *args):
        if "FROM org_subscriptions" in sql:
            return self.subscriptions.get(args[0])
        if "UPDATE seats s" in sql:
            org_id, uid = args[0], args[1]
            seat = self.seats.get((org_id, uid))
            if seat is None:
                return None
            prev = dict(seat)
            if args[2]:
                seat["display_name"] = args[3]
            if args[4]:
                seat["team_name"] = args[5]
            if args[6]:
                seat["monthly_seat_cost"] = args[7]
            if args[8]:
                seat["is_licensed"] = args[9]
            return {
                "user_identifier": uid,
                "display_name": seat["display_name"] or uid,
                "team_name": seat["team_name"],
                "is_licensed": seat["is_licensed"],
                "monthly_seat_cost": float(seat["monthly_seat_cost"]),
                "first_seen_at": seat["first_seen_at"],
                "last_seen_at": seat["last_seen_at"],
                "is_dormant": False,
                "prev_display_name": prev["display_name"] or uid,
                "prev_team_name": prev["team_name"],
                "prev_monthly_seat_cost": float(prev["monthly_seat_cost"]),
                "prev_is_licensed": prev["is_licensed"],
            }
        if "FROM daily_user_stats" in sql and "HAVING COUNT(*) > 0" in sql:
            org_id, uid = args
            days = [r[1] for r in self.daily_stats if r[0] == org_id and r[2] == uid]
            if not days:
                return None
            return {"first_day": min(days), "last_day": max(days)}
        if "INSERT INTO seats" in sql:
            org_id, uid, dname, team, lic, cost, first_seen, last_seen = args[:8]
            self.seats[(org_id, uid)] = {
                "display_name": dname,
                "team_name": team,
                "is_licensed": lic,
                "monthly_seat_cost": cost,
                "first_seen_at": first_seen,
                "last_seen_at": last_seen,
            }
            return {
                "user_identifier": uid,
                "display_name": dname or uid,
                "team_name": team,
                "is_licensed": lic,
                "monthly_seat_cost": float(cost),
                "first_seen_at": first_seen,
                "last_seen_at": last_seen,
                "is_dormant": False,
            }
        return None

    async def fetch(self, sql: str, *args):
        if "WHERE NOT EXISTS" in sql and "FROM seats" in sql:
            return [
                {"org_id": org_id, "user_identifier": user_id}
                for org_id, user_id in zip(*args, strict=True)
                if (org_id, user_id) not in self.seats
            ]
        if "INSERT INTO seats" in sql:
            inserted = []
            for org_id, uid, _account, team, licensed, first_seen, last_seen in zip(*args, strict=True):
                if (org_id, uid) not in self.seats:
                    self.seats[org_id, uid] = {
                        "display_name": None,
                        "team_name": team,
                        "is_licensed": licensed,
                        "monthly_seat_cost": 0.0,
                        "first_seen_at": first_seen,
                        "last_seen_at": last_seen,
                    }
                    inserted.append({"org_id": org_id, "user_identifier": uid})
            return inserted
        if "FROM org_subscriptions" in sql and "ANY($1::uuid[])" in sql:
            org_ids = set(args[0])
            return [
                {
                    "org_id": oid,
                    "plan": row.get("plan", "free"),
                    "seat_limit": row["seat_limit"],
                    "status": row["status"],
                }
                for oid, row in self.subscriptions.items()
                if oid in org_ids
            ]
        if "FROM seats" in sql and "GROUP BY org_id" in sql:
            org_ids = set(args[0])
            counts: dict[UUID, int] = {}
            for (oid, _), s in self.seats.items():
                if oid in org_ids and s["is_licensed"]:
                    counts[oid] = counts.get(oid, 0) + 1
            return [{"org_id": oid, "licensed_count": c} for oid, c in counts.items()]
        return []

    async def execute(self, sql: str, *args):
        if "INSERT INTO seats" in sql and "unnest" in sql:
            org_id, emails, names, teams, costs = args
            changed = 0
            for email, name, team, cost in zip(emails, names, teams, costs, strict=True):
                key = (org_id, email)
                prev = self.seats.get(key)
                if prev is None:
                    self.seats[key] = {
                        "display_name": name,
                        "team_name": team,
                        "is_licensed": True,
                        "monthly_seat_cost": cost,
                        "first_seen_at": None,
                        "last_seen_at": None,
                    }
                    changed += 1
                else:
                    new_name = name if name is not None else prev["display_name"]
                    if (
                        prev["display_name"],
                        prev["team_name"],
                        prev["is_licensed"],
                        prev["monthly_seat_cost"],
                    ) != (new_name, team, True, cost):
                        prev["display_name"] = new_name
                        prev["team_name"] = team
                        prev["is_licensed"] = True
                        prev["monthly_seat_cost"] = cost
                        changed += 1
            return f"INSERT 0 {changed}"
        if "UPDATE seats s SET" in sql:
            for org_id, uid, _account, team, first_seen, last_seen in zip(*args, strict=True):
                seat = self.seats[org_id, uid]
                if seat["team_name"] == "Unassigned" and team != "Unassigned":
                    seat["team_name"] = team
                seat["first_seen_at"] = min(seat["first_seen_at"] or first_seen, first_seen)
                seat["last_seen_at"] = max(seat["last_seen_at"] or last_seen, last_seen)
        if "INSERT INTO daily_user_stats" in sql:
            self.daily_stats.extend(zip(*args, strict=True))
        if "INSERT INTO audit_logs" in sql:
            self.audit_logs.append(args)
            return "INSERT 0 1"
        return "OK"

    async def copy_records_to_table(self, table: str, *, records, columns):
        if table == "api_events":
            self.api_events.extend(records)


async def test_seat_limit_enforcement_and_bypass(monkeypatch: pytest.MonkeyPatch) -> None:
    pool = _SeatLimitPool()
    repo = AnalyticsRepository(pool)  # type: ignore[arg-type]
    worker = IngestWorker(pool)  # type: ignore[arg-type]
    org = uuid4()
    pool.subscriptions[org] = {"plan": "free", "status": "active", "seat_limit": 3}

    monkeypatch.setattr(settings, "billing_enabled", True)

    # 1. import_roster enforces seat_limit=3
    imported = await repo.import_roster(
        org,
        [
            {"email": "u1@acme.com", "team_name": "Core"},
            {"email": "u2@acme.com", "team_name": "Core"},
            {"email": "u3@acme.com", "team_name": "Core"},
        ],
    )
    assert imported == 3

    # Re-importing the same 3 seats succeeds (existing_other_licensed == 0)
    assert await repo.import_roster(
        org,
        [
            {"email": "u1@acme.com", "team_name": "Platform"},
            {"email": "u2@acme.com", "team_name": "Platform"},
            {"email": "u3@acme.com", "team_name": "Platform"},
        ],
    ) == 3

    # Adding a 4th seat exceeds limit=3
    with pytest.raises(SeatLimitExceededError) as exc_info:
        await repo.import_roster(org, [{"email": "u4@acme.com", "team_name": "Core"}])
    assert exc_info.value.seat_limit == 3
    assert exc_info.value.current_seats == 3
    assert exc_info.value.requested_seats == 4

    # 2. update_user_profile enforces seat_limit on new/flipped license, allows edits & un-licensing
    ts = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    pool.daily_stats.append((org, ts.date(), "u4@acme.com"))
    pool.seats[(org, "u_unlic@acme.com")] = {
        "display_name": "Unlicensed",
        "team_name": "Core",
        "is_licensed": False,
        "monthly_seat_cost": 0.0,
        "first_seen_at": ts,
        "last_seen_at": ts,
    }

    with pytest.raises(SeatLimitExceededError):
        await repo.update_user_profile(org, "u4@acme.com", is_licensed=True, is_licensed_set=True)
    with pytest.raises(SeatLimitExceededError):
        await repo.update_user_profile(org, "u_unlic@acme.com", is_licensed=True, is_licensed_set=True)

    # Editing already-licensed seat succeeds
    edited = await repo.update_user_profile(org, "u1@acme.com", team_name="Security", team_name_set=True)
    assert edited is not None and edited["team_name"] == "Security"

    # Un-licensing succeeds and frees 1 slot so u_unlic can be licensed
    unlicensed = await repo.update_user_profile(org, "u3@acme.com", is_licensed=False, is_licensed_set=True)
    assert unlicensed is not None and unlicensed["is_licensed"] is False
    now_licensed = await repo.update_user_profile(org, "u_unlic@acme.com", is_licensed=True, is_licensed_set=True)
    assert now_licensed is not None and now_licensed["is_licensed"] is True

    # 3. IngestWorker.flush_batch grants is_licensed=True within default limit (5), False beyond,
    #    keeps existing seat license flags unchanged, and never drops telemetry.
    org_worker = uuid4()  # no org_subscriptions row -> defaults to 5
    pool.seats[(org_worker, "existing_unlic@acme.com")] = {
        "display_name": None,
        "team_name": "Core",
        "is_licensed": False,
        "monthly_seat_cost": 0.0,
        "first_seen_at": ts,
        "last_seen_at": ts,
    }
    for i in range(1, 5):
        pool.seats[(org_worker, f"d{i}@acme.com")] = {
            "display_name": None,
            "team_name": "Core",
            "is_licensed": True,
            "monthly_seat_cost": 0.0,
            "first_seen_at": ts,
            "last_seen_at": ts,
        }

    batch = [
        ApiEvent(
            org_id=org_worker, occurred_at=ts, session_id="s1", user_identifier="d5@acme.com",
            account_uuid=None, team_name="Core", agent_type="claude_code", client_surface="cli",
            client_version=None, model="claude-sonnet-4-20250514", event_type="api_request",
            input_tokens=10, output_tokens=5, cache_read_tokens=0, cache_creation_tokens=0,
            cost_usd=None, duration_ms=10,
        ),
        SeatPing(
            org_id=org_worker, occurred_at=ts, user_identifier="d6@acme.com",
            account_uuid=None, team_name="Core",
        ),
        ApiEvent(
            org_id=org_worker, occurred_at=ts, session_id="s2", user_identifier="d7@acme.com",
            account_uuid=None, team_name="Core", agent_type="claude_code", client_surface="cli",
            client_version=None, model="claude-sonnet-4-20250514", event_type="api_request",
            input_tokens=10, output_tokens=5, cache_read_tokens=0, cache_creation_tokens=0,
            cost_usd=None, duration_ms=10,
        ),
        SeatPing(
            org_id=org_worker, occurred_at=ts, user_identifier="existing_unlic@acme.com",
            account_uuid=None, team_name="Core",
        ),
    ]
    await worker.flush_batch(batch)
    assert pool.seats[(org_worker, "d5@acme.com")]["is_licensed"] is True
    assert pool.seats[(org_worker, "d6@acme.com")]["is_licensed"] is False
    assert pool.seats[(org_worker, "d7@acme.com")]["is_licensed"] is False
    assert pool.seats[(org_worker, "existing_unlic@acme.com")]["is_licensed"] is False
    # Telemetry was NOT dropped for unlicensed user d7
    assert len(pool.api_events) == 2

    # 4. When billing_enabled=False, seat_limit is completely bypassed
    monkeypatch.setattr(settings, "billing_enabled", False)
    assert await repo.import_roster(
        org,
        [{"email": f"extra{i}@acme.com", "team_name": "Core"} for i in range(6)],
    ) == 6
    flipped = await repo.update_user_profile(org, "u3@acme.com", is_licensed=True, is_licensed_set=True)
    assert flipped is not None and flipped["is_licensed"] is True
    await worker.flush_batch([
        SeatPing(
            org_id=org_worker, occurred_at=ts, user_identifier="d8@acme.com",
            account_uuid=None, team_name="Core",
        )
    ])
    assert pool.seats[(org_worker, "d8@acme.com")]["is_licensed"] is True


async def test_create_checkout_preserves_attempt_on_stripe_failure_or_missing_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "auth_mode", "oidc")
    monkeypatch.setattr(settings, "public_url", DASHBOARD)
    monkeypatch.setattr(settings, "oidc_client_id", "cid")
    monkeypatch.setattr(settings, "oidc_client_secret", "csecret")
    monkeypatch.setattr(settings, "session_secret", SESSION_SECRET)
    monkeypatch.setattr(settings, "billing_enabled", True)
    monkeypatch.setattr(settings, "stripe_secret_key", "stripe_fixture_api_key")
    monkeypatch.setattr(settings, "stripe_webhook_secret", "webhook_cloud_fixture_value")
    monkeypatch.setattr(settings, "stripe_price_id_pro", "price_pro_fixture")
    monkeypatch.setattr(settings, "stripe_price_id_team", "price_team_fixture")

    default_org, org_a, org_b = uuid4(), uuid4(), uuid4()
    pool = _MultiTenantPool(default_org, org_a, org_b)
    alice_token = pool.add_user(uuid4(), "alice@acme.com", "Alice", org_a, "owner")
    app = _make_app(pool, _RepoStub(), default_org)

    mode = "raise_502"
    checkout_keys = []
    stripe_checkout_status = "open"

    async def fake_stripe(method, path, data, *, idempotency_key=None):
        if path == "/customers":
            return {"id": "cus_retry_1"}
        if path == "/subscriptions":
            return {"data": []}
        assert path == "/checkout/sessions"
        if method == "GET":
            assert data["customer"] == "cus_retry_1"
            return {"data": [{
                "id": "cs_fixture", "mode": "subscription", "client_reference_id": str(org_a),
                "status": stripe_checkout_status,
            }] if stripe_checkout_status else []}
        checkout_keys.append(idempotency_key)
        assert data["metadata[metis_checkout_attempt]"] == str(pool.subscriptions[org_a]["checkout_attempt"])
        if mode == "rejected":
            raise billing._CheckoutRejected(status_code=502)
        if mode == "raise_502":
            from fastapi import HTTPException

            raise HTTPException(status_code=502, detail="Stripe billing request failed")
        if mode == "no_url":
            return {}
        return {"url": "https://checkout.example.test/pro"}

    monkeypatch.setattr(billing, "_stripe_request", fake_stripe)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=DASHBOARD) as client:
        r_fail = await client.post(
            "/api/v1/billing/checkout",
            headers=CSRF_HEADER,
            cookies={"metis_session": alice_token},
            json={"plan": "pro"},
        )
        assert r_fail.status_code == 502
        attempt = pool.subscriptions[org_a]["checkout_attempt"]
        assert attempt is not None
        assert pool.subscriptions[org_a]["checkout_plan"] == "pro"

        mode = "no_url"
        r_no_url = await client.post(
            "/api/v1/billing/checkout",
            headers=CSRF_HEADER,
            cookies={"metis_session": alice_token},
            json={"plan": "pro"},
        )
        assert r_no_url.status_code == 409
        assert pool.subscriptions[org_a]["checkout_attempt"] == attempt

        mode = "ok"
        r_team = await client.post(
            "/api/v1/billing/checkout",
            headers=CSRF_HEADER,
            cookies={"metis_session": alice_token},
            json={"plan": "team"},
        )
        assert r_team.status_code == 409
        retry = await client.post(
            "/api/v1/billing/checkout", headers=CSRF_HEADER,
            cookies={"metis_session": alice_token}, json={"plan": "pro"},
        )
        assert retry.status_code == 200
        assert retry.json()["checkout_url"] == "https://checkout.example.test/pro"
        assert checkout_keys == [f"metis-checkout-{attempt}"] * 3

        mode = "rejected"
        rejected = await client.post(
            "/api/v1/billing/checkout", headers=CSRF_HEADER,
            cookies={"metis_session": alice_token}, json={"plan": "pro"},
        )
        assert rejected.status_code == 502
        assert pool.subscriptions[org_a]["checkout_attempt"] == attempt

        stripe_checkout_status = "complete"
        completed = await client.post(
            "/api/v1/billing/checkout", headers=CSRF_HEADER,
            cookies={"metis_session": alice_token}, json={"plan": "pro"},
        )
        assert completed.status_code == 502
        assert pool.subscriptions[org_a]["checkout_attempt"] == attempt

        stripe_checkout_status = None
        rejected = await client.post(
            "/api/v1/billing/checkout", headers=CSRF_HEADER,
            cookies={"metis_session": alice_token}, json={"plan": "pro"},
        )
        assert rejected.status_code == 502
        assert pool.subscriptions[org_a]["checkout_attempt"] is None
        assert pool.subscriptions[org_a]["checkout_expires_at"] is None
        mode = "ok"
        switched = await client.post(
            "/api/v1/billing/checkout", headers=CSRF_HEADER,
            cookies={"metis_session": alice_token}, json={"plan": "team"},
        )
        assert switched.status_code == 200
        assert pool.subscriptions[org_a]["checkout_attempt"] != attempt


async def test_stripe_webhook_incomplete_and_unpaid_keep_free_plan_and_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wh_secret = "webhook_cloud_fixture_value"
    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "auth_mode", "oidc")
    monkeypatch.setattr(settings, "public_url", DASHBOARD)
    monkeypatch.setattr(settings, "oidc_client_id", "cid")
    monkeypatch.setattr(settings, "oidc_client_secret", "csecret")
    monkeypatch.setattr(settings, "session_secret", SESSION_SECRET)
    monkeypatch.setattr(settings, "billing_enabled", True)
    monkeypatch.setattr(settings, "stripe_secret_key", "stripe_fixture_api_key")
    monkeypatch.setattr(settings, "stripe_webhook_secret", wh_secret)
    monkeypatch.setattr(settings, "stripe_price_id_pro", "price_pro_fixture")
    monkeypatch.setattr(settings, "stripe_price_id_team", "price_team_fixture")
    monkeypatch.setattr(settings, "billing_webhook_rate_limit_per_min", 100)

    default_org, org_a, org_b = uuid4(), uuid4(), uuid4()
    pool = _MultiTenantPool(default_org, org_a, org_b)
    pool.subscriptions[org_a] = {
        "plan": "free",
        "status": "active",
        "stripe_customer_id": "cus_status_test",
        "stripe_subscription_id": None,
        "seat_limit": 5,
        "current_period_end": None,
        "has_customer": True,
        "checkout_attempt": uuid4(),
        "checkout_plan": "pro",
        "checkout_expires_at": datetime.now(UTC) + timedelta(hours=20),
        "updated_at": datetime(2026, 12, 1, 9, 0, tzinfo=UTC),
    }
    app = _make_app(pool, _RepoStub(), default_org)

    stripe_sub_status = "incomplete"

    async def fake_stripe(method, path, data, *, idempotency_key=None):
        assert path == "/subscriptions"
        return {
            "data": [
                {
                    "id": "sub_status_1",
                    "status": stripe_sub_status,
                    "items": {"data": [{"price": {"id": "price_pro_fixture"}}]},
                }
            ]
        }

    monkeypatch.setattr(billing, "_stripe_request", fake_stripe)

    def _signed_webhook() -> tuple[bytes, dict[str, str]]:
        raw = json.dumps(
            {
                "type": "customer.subscription.updated",
                "data": {"object": {"id": "sub_status_1", "customer": "cus_status_test"}},
            }
        ).encode("utf-8")
        ts = int(time.time())
        sig = hmac.new(wh_secret.encode(), f"{ts}.".encode() + raw, hashlib.sha256).hexdigest()
        return raw, {"Stripe-Signature": f"t={ts},v1={sig}", "Content-Type": "application/json"}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=DASHBOARD) as client:
        for non_active in ("incomplete", "unpaid"):
            stripe_sub_status = non_active
            raw, headers = _signed_webhook()
            res = await client.post("/api/v1/billing/webhook", content=raw, headers=headers)
            assert res.status_code == 200
            assert pool.subscriptions[org_a]["plan"] == "free"
            assert pool.subscriptions[org_a]["seat_limit"] == 5

        stripe_sub_status = "trialing"
        raw, headers = _signed_webhook()
        res_trial = await client.post("/api/v1/billing/webhook", content=raw, headers=headers)
        assert res_trial.status_code == 200
        assert pool.subscriptions[org_a]["plan"] == "pro"
        assert pool.subscriptions[org_a]["status"] == "trialing"
        assert pool.subscriptions[org_a]["seat_limit"] == 50


async def test_worker_effective_seat_limits_and_demo_import_bypass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert billing.resolve_effective_seat_limit("enterprise", None, "active") is None
    assert billing.resolve_effective_seat_limit("enterprise", None, "trialing") is None
    assert billing.resolve_effective_seat_limit("enterprise", None, "canceled") == 5
    assert billing.resolve_effective_seat_limit("pro", 50, "incomplete") == 5
    assert billing.resolve_effective_seat_limit("pro", None, "active") == 50
    assert billing.resolve_effective_seat_limit("team", None, "trialing") == 250

    pool = _SeatLimitPool()
    repo = AnalyticsRepository(pool)  # type: ignore[arg-type]
    worker = IngestWorker(pool)  # type: ignore[arg-type]
    monkeypatch.setattr(settings, "billing_enabled", True)

    ts = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    org_ent = uuid4()
    pool.subscriptions[org_ent] = {"plan": "enterprise", "status": "active", "seat_limit": None}
    await worker.flush_batch(
        [
            SeatPing(org_id=org_ent, occurred_at=ts, user_identifier=f"e{i}@acme.com", account_uuid=None, team_name="Core")
            for i in range(1, 8)
        ]
    )
    assert all(pool.seats[(org_ent, f"e{i}@acme.com")]["is_licensed"] is True for i in range(1, 8))

    # Canceled enterprise falls back to free limit (5) for new seats
    org_canceled = uuid4()
    pool.subscriptions[org_canceled] = {"plan": "enterprise", "status": "canceled", "seat_limit": None}
    await worker.flush_batch(
        [
            SeatPing(org_id=org_canceled, occurred_at=ts, user_identifier=f"c{i}@acme.com", account_uuid=None, team_name="Core")
            for i in range(1, 7)
        ]
    )
    assert all(pool.seats[(org_canceled, f"c{i}@acme.com")]["is_licensed"] is True for i in range(1, 6))
    assert pool.seats[(org_canceled, "c6@acme.com")]["is_licensed"] is False

    # import_roster(enforce_seat_limit=False) bypasses seat_limit for demo seeding
    org_demo = uuid4()
    pool.subscriptions[org_demo] = {"plan": "free", "status": "active", "seat_limit": 2}
    imported = await repo.import_roster(
        org_demo,
        [{"email": f"demo{i}@acme.dev", "team_name": "Core"} for i in range(1, 6)],
        enforce_seat_limit=False,
    )
    assert imported == 5


async def test_plan_from_price_id_and_webhook_preserves_custom_enterprise_plan(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    wh_secret = "webhook_cloud_fixture_value"
    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "auth_mode", "oidc")
    monkeypatch.setattr(settings, "public_url", DASHBOARD)
    monkeypatch.setattr(settings, "oidc_client_id", "cid")
    monkeypatch.setattr(settings, "oidc_client_secret", "csecret")
    monkeypatch.setattr(settings, "session_secret", SESSION_SECRET)
    monkeypatch.setattr(settings, "billing_enabled", True)
    monkeypatch.setattr(settings, "stripe_secret_key", "stripe_fixture_api_key")
    monkeypatch.setattr(settings, "stripe_webhook_secret", wh_secret)
    monkeypatch.setattr(settings, "stripe_price_id_pro", "price_pro_fixture")
    monkeypatch.setattr(settings, "stripe_price_id_team", "price_team_fixture")
    monkeypatch.setattr(settings, "billing_webhook_rate_limit_per_min", 100)

    assert billing._plan_from_price_id("price_team_fixture") == "team"
    assert billing._plan_from_price_id("price_pro_fixture") == "pro"
    assert billing._plan_from_price_id(None) == "free"
    assert billing._plan_from_price_id("") == "free"
    assert billing._plan_from_price_id("price_enterprise_custom") is None

    default_org, org_a, org_b = uuid4(), uuid4(), uuid4()
    pool = _MultiTenantPool(default_org, org_a, org_b)
    pool.subscriptions[org_a] = {
        "plan": "enterprise",
        "status": "active",
        "stripe_customer_id": "cus_enterprise_1",
        "stripe_subscription_id": None,
        "seat_limit": None,
        "current_period_end": None,
        "has_customer": True,
        "checkout_attempt": None,
        "checkout_plan": None,
        "checkout_expires_at": None,
        "updated_at": datetime(2026, 12, 1, 9, 0, tzinfo=UTC),
    }
    pool.subscriptions[org_b] = {
        "plan": "enterprise",
        "status": "trialing",
        "stripe_customer_id": "cus_custom_cap",
        "stripe_subscription_id": "sub_custom_cap",
        "seat_limit": 120,
        "current_period_end": None,
        "has_customer": True,
        "checkout_attempt": None,
        "checkout_plan": None,
        "checkout_expires_at": None,
        "updated_at": datetime(2026, 12, 1, 9, 0, tzinfo=UTC),
    }
    app = _make_app(pool, _RepoStub(), default_org)

    enterprise_status = "past_due"

    async def fake_stripe(method, path, data, *, idempotency_key=None):
        assert path == "/subscriptions"
        cust = data["customer"]
        return {
            "data": [
                {
                    "id": f"sub_{cust}",
                    "status": enterprise_status if cust == "cus_enterprise_1" else "trialing",
                    "items": {"data": [{"price": {"id": "price_enterprise_custom"}}]},
                }
            ]
        }

    monkeypatch.setattr(billing, "_stripe_request", fake_stripe)

    def _signed(cust_id: str) -> tuple[bytes, dict[str, str]]:
        raw = json.dumps(
            {
                "type": "customer.subscription.updated",
                "data": {"object": {"id": f"sub_{cust_id}", "customer": cust_id}},
            }
        ).encode("utf-8")
        ts = int(time.time())
        sig = hmac.new(wh_secret.encode(), f"{ts}.".encode() + raw, hashlib.sha256).hexdigest()
        return raw, {"Stripe-Signature": f"t={ts},v1={sig}", "Content-Type": "application/json"}

    with caplog.at_level("WARNING", logger="metis.cloud.billing"):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=DASHBOARD) as client:
            first, first_headers = _signed("cus_enterprise_1")
            past_due = await client.post("/api/v1/billing/webhook", content=first, headers=first_headers)
            assert past_due.status_code == 200
            assert pool.subscriptions[org_a]["status"] == "past_due"
            assert pool.subscriptions[org_a]["plan"] == "enterprise"
            assert billing.resolve_effective_seat_limit("enterprise", None, "past_due") == 5

            enterprise_status = "active"
            for cust in ("cus_enterprise_1", "cus_custom_cap"):
                raw, headers = _signed(cust)
                resp = await client.post("/api/v1/billing/webhook", content=raw, headers=headers)
                assert resp.status_code == 200

    assert pool.subscriptions[org_a]["plan"] == "enterprise"
    assert pool.subscriptions[org_a]["seat_limit"] is None
    assert pool.subscriptions[org_a]["stripe_subscription_id"] == "sub_cus_enterprise_1"
    assert pool.subscriptions[org_b]["plan"] == "enterprise"
    assert pool.subscriptions[org_b]["seat_limit"] == 120
    assert any("Unrecognized Stripe price ID" in rec.message for rec in caplog.records)
    assert all("cus_" not in rec.message and "price_enterprise_custom" not in rec.message for rec in caplog.records)


async def test_current_subscription_prefers_an_active_subscription_to_newer_incomplete(monkeypatch):
    async def stripe(*_args, **_kwargs):
        return {"data": [{"id": "pending", "status": "incomplete"}, {"id": "paid", "status": "active"}]}

    monkeypatch.setattr(billing, "_stripe_request", stripe)
    assert (await billing._current_subscription("customer"))["id"] == "paid"


@pytest.mark.parametrize(("status", "error", "retry", "rejected"), [
    (400, {"type": "invalid_request_error", "code": "resource_missing"}, None, True),
    (400, {"type": "invalid_request_error", "code": "lock_timeout"}, "true", False),
    (400, {"type": "idempotency_error"}, None, False),
    (409, {"type": "invalid_request_error", "code": "idempotency_key_in_use"}, None, False),
    (429, {"type": "invalid_request_error"}, None, False),
    (500, {"type": "api_error"}, None, False),
])
async def test_checkout_error_classification(monkeypatch, status, error, retry, rejected):
    original_client = httpx.AsyncClient

    def stripe(_request):
        return httpx.Response(status, json={"error": error}, headers={"Stripe-Should-Retry": retry} if retry else {})

    monkeypatch.setattr(billing.httpx, "AsyncClient", lambda **_kw: original_client(transport=httpx.MockTransport(stripe)))
    with pytest.raises(billing.HTTPException) as failure:
        await billing._stripe_request("POST", "/checkout/sessions", {})
    assert failure.value.status_code == 502
    assert isinstance(failure.value, billing._CheckoutRejected) is rejected


@pytest.mark.parametrize("auth_mode", ["password", "hybrid"])
async def test_password_viewer_exports_only_a_valid_demo_workspace(monkeypatch, auth_mode):
    monkeypatch.setattr(settings, "deployment_mode", "shared")
    monkeypatch.setattr(settings, "auth_mode", auth_mode)
    monkeypatch.setattr(settings, "public_url", DASHBOARD)
    monkeypatch.setattr(settings, "session_secret", SESSION_SECRET)

    class Repo(_RepoStub):
        async def get_app_settings(self, org_id):
            assert org_id == app.state.demo_org_id
            return {"settings": {"timezone": "UTC"}}

        async def get_audit_logs(self, org_id, **_filters):
            assert org_id == app.state.demo_org_id
            return {"changes": []}

    default_org = uuid4()
    pool = _MultiTenantPool(default_org, uuid4(), uuid4())
    token = pool.add_password_session("viewer")
    app = _make_app(pool, Repo(), default_org)
    payload = {"sections": ["changes"]}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=DASHBOARD, cookies={"metis_session": token},
    ) as client:
        assert (await client.get("/api/v1/exports/catalog")).status_code == 403
        demo_catalog = await client.get("/api/v1/exports/catalog?workspace=demo")
        assert demo_catalog.status_code == 200
        assert "changes" in {item["id"] for item in demo_catalog.json()["reports"]}
        assert "captures" not in {item["id"] for item in demo_catalog.json()["reports"]}
        restricted = await client.post(
            "/api/v1/exports?workspace=demo", headers=CSRF_HEADER, json={"sections": ["changes", "captures"]},
        )
        assert restricted.status_code == 403
        exported = await client.post("/api/v1/exports?workspace=demo", headers=CSRF_HEADER, json=payload)
        assert exported.status_code == 200
        assert exported.headers["content-type"] == "application/zip"
        assert (await client.post("/api/v1/exports", headers=CSRF_HEADER, json=payload)).status_code == 403
        conflict = await client.post(
            "/api/v1/exports?workspace=live", headers={**CSRF_HEADER, "X-Metis-Workspace": "demo"}, json=payload,
        )
        assert conflict.status_code == 422
        app.state.demo_org_id = default_org
        unavailable = await client.post("/api/v1/exports?workspace=demo", headers=CSRF_HEADER, json=payload)
        assert unavailable.status_code == 404
