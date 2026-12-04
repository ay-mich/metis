from __future__ import annotations

import asyncio
import base64
import hashlib
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
import jwt
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import RedirectResponse

from metis.auth import DASHBOARD_SESSION_COOKIE, create_user_dashboard_session
from metis.config import settings
from metis.db import hash_api_key
from metis.ingest.router import SlidingWindowRateLimiter, _client_ip
from metis.tenant import control_connection

router = APIRouter(prefix="/api/v1/auth/oidc", tags=["auth"])

_STATE_TTL_SECONDS = 600
_DISCOVERY_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_DISCOVERY_TTL_SECONDS = 3600


@dataclass(slots=True)
class OidcUserInfo:
    subject: str
    email: str
    email_verified: bool
    display_name: str
    avatar_url: str | None = None


def generate_pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def email_domain_allowed(email: str, allowed_domains_csv: str) -> bool:
    allowed = [d.strip().lower() for d in allowed_domains_csv.split(",") if d.strip()]
    if not allowed:
        return True
    if "@" not in email:
        return False
    domain = email.rsplit("@", 1)[1].lower()
    return domain in allowed


def _safe_redirect_path(redirect_to: str | None) -> str:
    if (
        not redirect_to or not redirect_to.startswith("/") or redirect_to.startswith("//")
        or "\\" in redirect_to or any(ord(character) < 32 for character in redirect_to)
    ):
        return "/"
    target = urlsplit(redirect_to[:512])
    query = urlencode([(key, value) for key, value in parse_qsl(target.query) if key != "invite"])
    return urlunsplit(("", "", target.path, query, ""))


def _oidc_callback_url() -> str:
    return f"{settings.public_url.rstrip('/')}/api/v1/auth/oidc/callback"


async def discover_oidc_config(issuer_url: str) -> dict[str, Any]:
    now = time.monotonic()
    cached = _DISCOVERY_CACHE.get(issuer_url)
    if cached and cached[0] > now:
        return cached[1]
    url = f"{issuer_url.rstrip('/')}/.well-known/openid-configuration"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        doc = resp.json()
    if doc.get("issuer") != issuer_url:
        raise ValueError("OIDC discovery issuer does not match configuration")
    for field in ("authorization_endpoint", "token_endpoint", "userinfo_endpoint", "jwks_uri"):
        if not isinstance(doc.get(field), str) or not doc[field].startswith("https://"):
            raise ValueError(f"OIDC discovery document missing HTTPS {field}")
    _DISCOVERY_CACHE[issuer_url] = (now + _DISCOVERY_TTL_SECONDS, doc)
    return doc


@lru_cache(maxsize=8)
def _jwks_client(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(url, timeout=8)


def _verify_id_token(token: str, jwks_url: str, expected_nonce: str) -> dict[str, Any]:
    algorithms = ("RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512")
    if jwt.get_unverified_header(token).get("alg") not in algorithms:
        raise ValueError("Unsupported OIDC signing algorithm")
    key = _jwks_client(jwks_url).get_signing_key_from_jwt(token)
    claims = jwt.decode(
        token, key, algorithms=algorithms, audience=settings.oidc_client_id,
        issuer=settings.oidc_issuer_url, leeway=30,
        options={"require": ["iss", "aud", "exp", "iat", "sub", "nonce"]},
    )
    if not isinstance(claims["nonce"], str) or not secrets.compare_digest(
        claims["nonce"].encode(), expected_nonce.encode()
    ):
        raise ValueError("OIDC nonce mismatch")
    audience = claims["aud"]
    if ((isinstance(audience, list) and len(audience) > 1) or "azp" in claims) and (
        claims.get("azp") != settings.oidc_client_id
    ):
        raise ValueError("OIDC authorized party mismatch")
    return claims


def _state_cookie_name() -> str:
    return "__Host-metis_oidc_state" if settings.public_url.startswith("https://") else "metis_oidc_state"


def _avatar_url(value: object) -> str | None:
    if (
        not isinstance(value, str) or len(value) > 2048
        or "\\" in value or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value)
    ):
        return None
    try:
        url = urlsplit(value)
        if (
            url.scheme == "https" and url.hostname and url.username is None and url.password is None
            and (url.port is None or url.port > 0)
        ):
            return value
    except ValueError:
        pass
    return None


async def exchange_code_and_fetch_userinfo(
    code: str,
    code_verifier: str,
    expected_nonce: str,
) -> OidcUserInfo:
    doc = await discover_oidc_config(settings.oidc_issuer_url)
    async with httpx.AsyncClient(timeout=10.0) as client:
        token_resp = await client.post(
            doc["token_endpoint"],
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": _oidc_callback_url(),
                "client_id": settings.oidc_client_id,
                "client_secret": settings.oidc_client_secret,
                "code_verifier": code_verifier,
            },
            headers={"Accept": "application/json"},
        )
        token_resp.raise_for_status()
        token_data = token_resp.json()
        access_token = token_data.get("access_token")
        id_token = token_data.get("id_token")
        if not isinstance(access_token, str) or not isinstance(id_token, str):
            raise TypeError("OIDC token response is incomplete")
        claims = await asyncio.to_thread(_verify_id_token, id_token, doc["jwks_uri"], expected_nonce)

        userinfo_resp = await client.get(
            doc["userinfo_endpoint"],
            headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
        )
        userinfo_resp.raise_for_status()
        info = userinfo_resp.json()

    subject = info.get("sub")
    if subject != claims["sub"] or not isinstance(subject, str) or not subject:
        raise ValueError("OIDC UserInfo subject does not match the ID token")
    email = str(info.get("email") or "").strip().lower()
    email_verified = info.get("email_verified") is True
    display_name = str(info.get("name") or email.split("@", 1)[0]).strip()[:120]
    if not subject or not email:
        raise ValueError("OIDC userinfo response missing sub or email")
    return OidcUserInfo(
        subject=subject,
        email=email,
        email_verified=email_verified,
        display_name=display_name,
        avatar_url=_avatar_url(info.get("picture")),
    )


@router.get("/start")
async def oidc_start(
    request: Request,
    redirect_to: str | None = Query(default="/"),
) -> RedirectResponse:
    if settings.auth_mode not in ("oidc", "hybrid"):
        raise HTTPException(status_code=404, detail="OIDC sign-in is not enabled")

    client_ip = _client_ip(request)
    state_obj = request.app.state
    limits = getattr(state_obj, "oidc_start_limits", None)
    if (
        limits is None
        or limits[0].max_requests != settings.oidc_start_rate_limit_per_min
        or limits[1].max_requests != settings.oidc_start_global_rate_limit_per_min
    ):
        limits = state_obj.oidc_start_limits = (
            SlidingWindowRateLimiter(settings.oidc_start_rate_limit_per_min),
            SlidingWindowRateLimiter(settings.oidc_start_global_rate_limit_per_min, max_buckets=1),
        )
    per_ip, global_limit = limits
    if not per_ip.can_allow(client_ip) or not global_limit.can_allow("instance"):
        raise HTTPException(
            status_code=429,
            detail="Too many sign-in attempts",
            headers={"Retry-After": "60"},
        )
    per_ip.allow(client_ip)
    global_limit.allow("instance")

    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(24)
    verifier, challenge = generate_pkce_pair()
    safe_target = _safe_redirect_path(redirect_to)

    try:
        doc = await discover_oidc_config(settings.oidc_issuer_url)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="OIDC provider is unavailable") from exc

    async with asyncio.timeout(3), request.app.state.pool.acquire() as conn:
        await conn.execute(
            """
            DELETE FROM oidc_auth_states WHERE expires_at <= NOW();
            """
        )
        await conn.execute(
            """
            INSERT INTO oidc_auth_states (state_hash, code_verifier, nonce, redirect_to, expires_at)
            VALUES ($1, $2, $3, $4, $5)
            """,
            hash_api_key(state),
            verifier,
            nonce,
            safe_target,
            datetime.now(UTC) + timedelta(seconds=_STATE_TTL_SECONDS),
        )

    params = {
        "client_id": settings.oidc_client_id,
        "redirect_uri": _oidc_callback_url(),
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    auth_url = f"{doc['authorization_endpoint']}?{urlencode(params)}"
    response = RedirectResponse(url=auth_url, status_code=302)
    response.set_cookie(
        _state_cookie_name(), state, max_age=_STATE_TTL_SECONDS,
        httponly=True, secure=settings.public_url.startswith("https://"), samesite="lax",
    )
    return response


@router.get("/callback")
async def oidc_callback(
    request: Request,
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
) -> RedirectResponse:
    if settings.auth_mode not in ("oidc", "hybrid"):
        raise HTTPException(status_code=404, detail="OIDC sign-in is not enabled")
    if error or not code or not state:
        raise HTTPException(status_code=400, detail="OIDC sign-in was cancelled or incomplete")

    browser_state = request.cookies.get(_state_cookie_name(), "")
    if not browser_state or not secrets.compare_digest(browser_state.encode(), state.encode()):
        raise HTTPException(status_code=400, detail="OIDC login must finish in the initiating browser")

    state_hash = hash_api_key(state)
    async with asyncio.timeout(3), request.app.state.pool.acquire() as conn:
        state_row = await conn.fetchrow(
            """
            DELETE FROM oidc_auth_states
            WHERE state_hash = $1 AND expires_at > NOW()
            RETURNING code_verifier, nonce, redirect_to
            """,
            state_hash,
        )
    if state_row is None:
        raise HTTPException(status_code=400, detail="OIDC login state is invalid or expired")

    try:
        userinfo = await exchange_code_and_fetch_userinfo(
            code=code,
            code_verifier=state_row["code_verifier"],
            expected_nonce=state_row["nonce"],
        )
    except Exception as exc:
        raise HTTPException(status_code=401, detail="OIDC authentication failed") from exc

    if not userinfo.email_verified:
        raise HTTPException(status_code=403, detail="A verified email address is required")
    if not email_domain_allowed(userinfo.email, settings.oidc_allowed_domains):
        raise HTTPException(status_code=403, detail="Your email domain is not authorized")

    audit_events = []
    async with (
        asyncio.timeout(5),
        control_connection(request.app.state.pool, transaction=True) as conn,
    ):
        user = await conn.fetchrow(
            """
            SELECT id, email, display_name
            FROM users
            WHERE auth_provider = 'oidc' AND provider_issuer = $1 AND provider_subject = $2
            """,
            settings.oidc_issuer_url,
            userinfo.subject,
        )
        pending_invites = await conn.fetch(
            """
            SELECT id, org_id, role
            FROM workspace_invitations
            WHERE email = $1 AND accepted_at IS NULL AND expires_at > NOW()
            ORDER BY created_at DESC FOR UPDATE
            """,
            userinfo.email,
        )
        default_org_id = request.app.state.default_org_id
        bootstrap_owner = False
        if userinfo.email == settings.oidc_bootstrap_owner_email.strip().lower():
            await conn.fetchval("SELECT id FROM organizations WHERE id = $1 FOR UPDATE", default_org_id)
            bootstrap_owner = not await conn.fetchval(
                "SELECT EXISTS (SELECT 1 FROM org_memberships WHERE org_id = $1 AND role = 'owner')",
                default_org_id,
            )
        if user is None and not (pending_invites or settings.public_signup_enabled or bootstrap_owner):
            raise HTTPException(
                status_code=403,
                detail="An invitation is required to access this Metis deployment",
            )

        if user is None:
            user = await conn.fetchrow(
                """
                INSERT INTO users (
                    email, display_name, avatar_url, auth_provider, provider_issuer, provider_subject,
                    email_verified, last_login_at
                )
                VALUES ($1, $2, $3, 'oidc', $4, $5, TRUE, NOW())
                ON CONFLICT DO NOTHING
                RETURNING id, email, display_name
                """,
                userinfo.email,
                userinfo.display_name,
                userinfo.avatar_url,
                settings.oidc_issuer_url,
                userinfo.subject,
            )
            if user is None:
                raise HTTPException(status_code=409, detail="This identity conflicts with an existing Metis account")
        else:
            if user["email"] != userinfo.email:
                raise HTTPException(status_code=409, detail="Contact your administrator to update your email")
            await conn.execute(
                """
                UPDATE users
                SET display_name = COALESCE(NULLIF($2, ''), display_name),
                    avatar_url = COALESCE($3, avatar_url),
                    email_verified = TRUE,
                    last_login_at = NOW()
                WHERE id = $1
                """,
                user["id"],
                userinfo.display_name,
                userinfo.avatar_url,
            )

        if bootstrap_owner:
            await conn.execute(
                """
                INSERT INTO org_memberships (org_id, user_id, role)
                VALUES ($1, $2, 'owner')
                ON CONFLICT (org_id, user_id) DO UPDATE SET role = 'owner'
                """,
                default_org_id, user["id"],
            )
            audit_events.append((default_org_id, "workspace.owner_bootstrapped", "owner"))

        for inv in pending_invites:
            joined = await conn.fetchval(
                """
                INSERT INTO org_memberships (org_id, user_id, role)
                VALUES ($1, $2, $3)
                ON CONFLICT (org_id, user_id) DO NOTHING
                RETURNING role
                """,
                inv["org_id"],
                user["id"],
                inv["role"],
            )
            await conn.execute(
                "UPDATE workspace_invitations SET accepted_at = NOW() WHERE id = $1",
                inv["id"],
            )
            if joined is not None:
                audit_events.append((inv["org_id"], "workspace.member_joined", joined))

        membership_count = await conn.fetchval(
            "SELECT count(*) FROM org_memberships WHERE user_id = $1",
            user["id"],
        )
        if membership_count == 0:
            if settings.public_signup_enabled:
                if settings.max_workspaces_per_user <= 0:
                    raise HTTPException(
                        status_code=403,
                        detail="Workspace creation is disabled",
                    )
                ws_name = f"{userinfo.display_name}'s Workspace"[:120]
                ws_slug = f"ws-{secrets.token_hex(4)}"
                new_org_id = await conn.fetchval(
                    "INSERT INTO organizations (name, slug) VALUES ($1, $2) RETURNING id",
                    ws_name,
                    ws_slug,
                )
                await conn.execute(
                    """
                    INSERT INTO org_memberships (org_id, user_id, role)
                    VALUES ($1, $2, 'owner')
                    """,
                    new_org_id,
                    user["id"],
                )
                audit_events.append((new_org_id, "workspace.created", "owner"))
            else:
                raise HTTPException(
                    status_code=403,
                    detail="No workspace membership found for this account",
                )

        repo = getattr(request.app.state, "analytics_repo", None)
        if repo is not None:
            for org_id, action, member_role in audit_events:
                if settings.deployment_mode == "shared":
                    await conn.execute("SELECT set_config('metis.tenant_id', $1, true)", str(org_id))
                await repo.record_audit_log(
                    org_id=org_id, actor=userinfo.email, category="account", action=action,
                    entity_type="membership", entity_id=userinfo.email,
                    summary=f'Added {userinfo.email} as "{member_role}"',
                    changes={"role": {"from": None, "to": member_role}}, connection=conn,
                )

    session_token = await create_user_dashboard_session(request, user["id"], role="admin")
    collector = getattr(request.app.state, "platform_telemetry", None)
    if collector is not None:
        await collector.record_auth_event(
            event_type="login_success",
            actor=user["email"],
            client_ip=_client_ip(request),
            user_agent=request.headers.get("user-agent"),
            auth_mode="oidc",
        )

    redirect = RedirectResponse(url=_safe_redirect_path(state_row["redirect_to"]), status_code=302)
    redirect.delete_cookie(
        _state_cookie_name(), secure=settings.public_url.startswith("https://"), httponly=True, samesite="lax",
    )
    redirect.set_cookie(
        key=DASHBOARD_SESSION_COOKIE,
        value=session_token,
        httponly=True,
        secure=settings.public_url.startswith("https://"),
        samesite="lax",
        max_age=settings.dashboard_session_ttl_seconds,
    )
    return redirect
