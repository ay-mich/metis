from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import quote, urlencode
from uuid import UUID, uuid4

import asyncpg
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from metis.analytics.router import _get_org_id
from metis.auth import get_current_actor, get_current_principal
from metis.config import settings
from metis.dashboard_security import require_dashboard_access
from metis.ingest.router import SlidingWindowRateLimiter, _client_ip
from metis.tenant import control_connection, tenant_connection

router = APIRouter(
    prefix="/api/v1/billing",
    tags=["billing"],
    dependencies=[Depends(require_dashboard_access)],
)
webhook_router = APIRouter(prefix="/api/v1/billing", tags=["billing"])
logger = logging.getLogger("metis.cloud.billing")

_STRIPE_API_BASE = "https://api.stripe.com/v1"
_WEBHOOK_TOLERANCE_SECONDS = 300
_CHECKOUT_LIFETIME = timedelta(hours=23)
_PLAN_SEAT_LIMITS: dict[str, int | None] = {
    "free": 5,
    "pro": 50,
    "team": 250,
    "enterprise": None,
}


class _CheckoutRejected(HTTPException):
    """Stripe reported a definitive validation error when creating a session."""


class _CheckoutIdempotencyMismatch(HTTPException):
    """Stripe already received this checkout key with different parameters."""


class SeatLimitExceededError(Exception):
    """Raised when an operation would exceed a workspace's licensed seat limit."""

    def __init__(
        self,
        seat_limit: int,
        current_seats: int,
        requested_seats: int,
        message: str | None = None,
    ) -> None:
        self.seat_limit = seat_limit
        self.current_seats = current_seats
        self.requested_seats = requested_seats
        super().__init__(
            message
            or f"Seat limit reached ({current_seats}/{seat_limit} licensed seats used; "
            f"requested {requested_seats}). Upgrade your workspace plan to add more licensed seats."
        )


def resolve_effective_seat_limit(
    plan: str | None,
    seat_limit: int | None,
    status: str | None,
) -> int | None:
    """Compute the effective licensed seat cap from subscription plan, limit, and status."""
    if status not in ("active", "trialing"):
        return _PLAN_SEAT_LIMITS["free"]
    if plan == "enterprise":
        return int(seat_limit) if seat_limit is not None else None
    if seat_limit is not None:
        return int(seat_limit)
    return _PLAN_SEAT_LIMITS.get(plan or "free", _PLAN_SEAT_LIMITS["free"])


async def get_org_seat_limit(conn: asyncpg.Connection, org_id: UUID) -> int | None:
    """Return the workspace's licensed seat limit, or None when billing/limit is unbounded."""
    if not settings.billing_enabled:
        return None
    row = await conn.fetchrow(
        "SELECT plan, seat_limit, status FROM org_subscriptions WHERE org_id = $1",
        org_id,
    )
    if row is None:
        return _PLAN_SEAT_LIMITS["free"]
    row_map = dict(row)
    return resolve_effective_seat_limit(
        row_map.get("plan", "free"),
        row_map["seat_limit"],
        row_map.get("status", "active"),
    )


async def _require_billing_owner(
    request: Request, conn: asyncpg.Connection, org_id: UUID
) -> None:
    principal = get_current_principal(request)
    if principal is not None and principal.user_id is not None:
        role = await conn.fetchval(
            "SELECT role FROM org_memberships WHERE org_id = $1 AND user_id = $2",
            org_id,
            principal.user_id,
        )
        if role != "owner":
            raise HTTPException(
                status_code=403,
                detail="Only workspace owners can manage billing",
            )


def check_billing_webhook_rate_limit(request: Request) -> None:
    if getattr(request.state, "billing_webhook_rate_limited", False):
        return
    per_ip_limit = settings.billing_webhook_rate_limit_per_min
    global_limit = settings.billing_webhook_global_rate_limit_per_min
    ip_limiter: SlidingWindowRateLimiter | None = getattr(
        request.app.state, "billing_webhook_ip_limiter", None
    )
    if ip_limiter is None or ip_limiter.max_requests != per_ip_limit:
        ip_limiter = SlidingWindowRateLimiter(per_ip_limit)
        request.app.state.billing_webhook_ip_limiter = ip_limiter
    global_limiter: SlidingWindowRateLimiter | None = getattr(
        request.app.state, "billing_webhook_global_limiter", None
    )
    if global_limiter is None or global_limiter.max_requests != global_limit:
        global_limiter = SlidingWindowRateLimiter(global_limit, max_buckets=1)
        request.app.state.billing_webhook_global_limiter = global_limiter

    client_ip = _client_ip(request)
    if not ip_limiter.can_allow(client_ip) or not global_limiter.can_allow("global"):
        raise HTTPException(
            status_code=429,
            detail="Billing webhook rate limit exceeded",
            headers={"Retry-After": "60"},
        )
    ip_limiter.allow(client_ip)
    global_limiter.allow("global")
    request.state.billing_webhook_rate_limited = True


class CreateCheckoutRequest(BaseModel):
    plan: Literal["pro", "team"]


def _require_billing_enabled() -> None:
    if not settings.billing_enabled:
        raise HTTPException(status_code=404, detail="Billing is not enabled on this deployment")


def verify_stripe_signature(
    payload: bytes,
    sig_header: str,
    webhook_secret: str,
    *,
    now: int | None = None,
) -> bool:
    """Verify Stripe's `Stripe-Signature` header using constant-time HMAC-SHA256."""
    if not sig_header or not webhook_secret:
        return False
    timestamp: int | None = None
    signatures: list[str] = []
    for part in sig_header.split(","):
        key, sep, value = part.strip().partition("=")
        if not sep:
            continue
        if key == "t":
            try:
                timestamp = int(value)
            except ValueError:
                return False
        elif key == "v1":
            signatures.append(value)
    if timestamp is None or not signatures:
        return False
    current_time = int(time.time()) if now is None else now
    if abs(current_time - timestamp) > _WEBHOOK_TOLERANCE_SECONDS:
        return False
    signed_payload = f"{timestamp}.".encode("ascii") + payload
    expected = hmac.new(
        webhook_secret.encode("utf-8"),
        signed_payload,
        hashlib.sha256,
    ).hexdigest()
    return any(hmac.compare_digest(expected, sig) for sig in signatures)


async def _stripe_request(
    method: str, path: str, data: dict[str, str], *, idempotency_key: str | None = None
) -> dict[str, Any]:
    headers = {"Idempotency-Key": idempotency_key} if idempotency_key else {}
    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            resp = await client.request(
                method, f"{_STRIPE_API_BASE}{path}",
                params=data if method == "GET" else None,
                data=data if method == "POST" else None,
                auth=(settings.stripe_secret_key, ""), headers=headers,
            )
        except httpx.RequestError as exc:
            raise HTTPException(status_code=502, detail="Stripe billing request failed") from exc
        if resp.status_code >= 400:
            if (
                method == "POST" and path == "/checkout/sessions"
                and resp.status_code in {400, 404, 422} and resp.headers.get("Stripe-Should-Retry") != "true"
            ):
                try:
                    body = resp.json()
                except ValueError:
                    body = None
                error = body.get("error") if isinstance(body, dict) else None
                if isinstance(error, dict) and error.get("code") not in {"idempotency_key_in_use", "lock_timeout"}:
                    if error.get("type") == "idempotency_error":
                        raise _CheckoutIdempotencyMismatch(status_code=502, detail="Stripe billing request failed")
                    if error.get("type") == "invalid_request_error":
                        raise _CheckoutRejected(status_code=502, detail="Stripe rejected the checkout request")
            raise HTTPException(status_code=502, detail="Stripe billing request failed")
        return resp.json()


def _plan_from_price_id(price_id: str | None) -> str | None:
    if not price_id:
        return "free"
    if price_id == settings.stripe_price_id_team:
        return "team"
    if price_id == settings.stripe_price_id_pro:
        return "pro"
    return None


async def _stripe_list(path: str, params: dict[str, str]) -> AsyncIterator[dict[str, Any]]:
    params = dict(params)
    params["limit"] = "100"
    while True:
        page = await _stripe_request("GET", path, params)
        rows = page["data"]
        for obj in rows:
            yield obj
        if not page.get("has_more"):
            return
        if not rows or rows[-1]["id"] == params.get("starting_after"):
            raise HTTPException(status_code=502, detail="Stripe returned an incomplete billing list")
        params["starting_after"] = rows[-1]["id"]


async def _current_subscription(customer_id: str) -> dict[str, Any] | None:
    fallback = None
    async for subscription in _stripe_list("/subscriptions", {"customer": customer_id, "status": "all"}):
        if subscription["status"] in {"active", "trialing"}:
            return subscription
        if fallback is None and subscription["status"] not in {"canceled", "incomplete_expired"}:
            fallback = subscription
    return fallback


@router.get("/status")
async def billing_status(request: Request) -> dict:
    if not settings.billing_enabled:
        return {
            "billing_enabled": False,
            "plan": "self_hosted",
            "status": "active",
            "seat_limit": None,
            "current_period_end": None,
        }
    org_id = _get_org_id(request)
    async with asyncio.timeout(3), tenant_connection(request.app.state.pool, org_id) as conn:
        row = await conn.fetchrow(
            """
            SELECT plan, status, seat_limit, current_period_end,
                   stripe_customer_id IS NOT NULL AS has_customer,
                   checkout_attempt
            FROM org_subscriptions
            WHERE org_id = $1
            """,
            org_id,
        )
        licensed_seats = int(
            await conn.fetchval(
                "SELECT COUNT(*) FROM seats WHERE org_id = $1 AND is_licensed = TRUE",
                org_id,
            )
            or 0
        )
    if row is None:
        return {
            "billing_enabled": True,
            "plan": "free",
            "status": "active",
            "seat_limit": _PLAN_SEAT_LIMITS["free"],
            "licensed_seats": licensed_seats,
            "current_period_end": None,
            "has_customer": False,
            "workspace_id": str(org_id),
        }
    seat_limit = resolve_effective_seat_limit(
        row["plan"],
        row["seat_limit"],
        row["status"],
    )
    return {
        "billing_enabled": True,
        "workspace_id": str(org_id),
        "plan": row["plan"],
        "status": row["status"],
        "seat_limit": seat_limit,
        "licensed_seats": licensed_seats,
        "current_period_end": row["current_period_end"].isoformat() if row["current_period_end"] else None,
        "has_customer": bool(row["has_customer"]),
        "checkout_pending": row.get("checkout_attempt") is not None,
        "checkout_attempt": str(row["checkout_attempt"]) if row.get("checkout_attempt") else None,
    }


async def _release_checkout_attempt(
    request: Request, org_id: UUID, customer_id: str, attempt: UUID, *,
    audit_cancellation: bool = False, only_unbound: bool = False,
) -> None:
    async with asyncio.timeout(5), tenant_connection(request.app.state.pool, org_id, transaction=True) as conn:
        updated = await conn.execute(
            """
            UPDATE org_subscriptions
            SET checkout_attempt = NULL, checkout_plan = NULL,
                checkout_expires_at = NULL, checkout_correlated_attempt = NULL,
                checkout_scoped_attempt = NULL, checkout_session_attempt = NULL, checkout_session_id = NULL,
                updated_at = clock_timestamp()
            WHERE org_id = $1 AND checkout_attempt = $2 AND stripe_customer_id = $3
              AND (stripe_subscription_id IS NULL OR status = 'canceled')
              AND (NOT $4 OR checkout_session_attempt IS DISTINCT FROM checkout_attempt)
            """,
            org_id, attempt, customer_id, only_unbound,
        )
        repo = getattr(request.app.state, "analytics_repo", None)
        if audit_cancellation and updated == "UPDATE 1" and repo is not None:
            await repo.record_audit_log(
                org_id=org_id, actor=get_current_actor(request), category="budget",
                action="billing.checkout_canceled", entity_type="workspace", entity_id=str(org_id),
                summary="Canceled the pending Stripe checkout", connection=conn,
            )


def _checkout_belongs_to(obj: dict[str, Any], org_id: UUID) -> bool:
    return obj.get("mode") == "subscription" and obj.get("client_reference_id") == str(org_id)


def _checkout_list_params(customer_id: str, deadline: datetime) -> dict[str, str]:
    return {
        "customer": customer_id,
        "created[gte]": str(int((deadline - _CHECKOUT_LIFETIME).timestamp())),
    }


def _matches_checkout(obj: dict[str, Any], lookup: asyncpg.Record) -> bool:
    attempt = lookup["checkout_attempt"]
    if attempt is None or not _checkout_belongs_to(obj, lookup["org_id"]):
        return False
    metadata_attempt = (obj.get("metadata") or {}).get("metis_checkout_attempt")
    if metadata_attempt is not None:
        return metadata_attempt == str(attempt)
    return (
        lookup["checkout_session_attempt"] == attempt
        and lookup["checkout_session_id"] is not None
        and obj.get("id") == lookup["checkout_session_id"]
    )


@router.post("/checkout")
async def create_checkout_session(request: Request, payload: CreateCheckoutRequest) -> dict:
    _require_billing_enabled()
    org_id = _get_org_id(request)
    pool = request.app.state.pool

    price_id = settings.stripe_price_id_pro if payload.plan == "pro" else settings.stripe_price_id_team

    # Short TX 1: verify owner access, ensure org_subscriptions row, read stripe_customer_id.
    async with asyncio.timeout(5), tenant_connection(pool, org_id, transaction=True) as conn:
        await _require_billing_owner(request, conn, org_id)
        await conn.execute(
            """
            INSERT INTO org_subscriptions (org_id, seat_limit)
            VALUES ($1, $2)
            ON CONFLICT (org_id) DO NOTHING
            """,
            org_id,
            _PLAN_SEAT_LIMITS["free"],
        )
        row = await conn.fetchrow(
            """
            SELECT stripe_customer_id, stripe_subscription_id, status
            FROM org_subscriptions
            WHERE org_id = $1
            """,
            org_id,
        )
        if (
            row is not None
            and row["stripe_subscription_id"] is not None
            and row["status"] != "canceled"
        ):
            raise HTTPException(
                status_code=409, detail="Manage the existing subscription in the billing portal"
            )
        customer_id = row["stripe_customer_id"] if row is not None else None

    # Outbound Stripe calls run outside any database connection or transaction.
    if customer_id is None:
        if not price_id:
            raise HTTPException(status_code=503, detail=f"Stripe price ID for {payload.plan} is not configured")
        customer = await _stripe_request(
            "POST",
            "/customers",
            {"metadata[org_id]": str(org_id)},
            idempotency_key=f"metis-customer-{org_id}",
        )
        customer_id = customer["id"]
    if await _current_subscription(customer_id) is not None:
        raise HTTPException(
            status_code=409, detail="Manage the existing subscription in the billing portal"
        )

    # Short TX 2: save customer ID, lock row FOR UPDATE, verify no active sub, reserve checkout.
    async with asyncio.timeout(5), tenant_connection(pool, org_id, transaction=True) as conn:
        # Deletion takes an exclusive workspace lock before inspecting billing state.
        if await conn.fetchval("SELECT id FROM organizations WHERE id = $1 FOR KEY SHARE", org_id) is None:
            raise HTTPException(status_code=404, detail="Workspace not found")
        await _require_billing_owner(request, conn, org_id)
        await conn.execute(
            """
            UPDATE org_subscriptions
            SET stripe_customer_id = COALESCE(stripe_customer_id, $2)
            WHERE org_id = $1
            """,
            org_id,
            customer_id,
        )
        row = await conn.fetchrow(
            """
            SELECT stripe_customer_id, stripe_subscription_id, status,
                   checkout_attempt, checkout_plan, checkout_expires_at, checkout_correlated_attempt, checkout_scoped_attempt,
                   checkout_session_attempt, checkout_session_id
            FROM org_subscriptions
            WHERE org_id = $1
            FOR UPDATE
            """,
            org_id,
        )
        if row is None:
            raise HTTPException(status_code=404, detail="Workspace subscription record not found")
        if row["stripe_customer_id"] is not None:
            customer_id = row["stripe_customer_id"]
        if row["stripe_subscription_id"] is not None and row["status"] != "canceled":
            raise HTTPException(
                status_code=409, detail="Manage the existing subscription in the billing portal"
            )

        now = datetime.now(UTC)
        attempt = row["checkout_attempt"]
        expires = row["checkout_expires_at"]
        reuse_attempt = attempt is not None
        if reuse_attempt and row["checkout_plan"] != payload.plan:
            raise HTTPException(status_code=409, detail="A checkout for another plan is already pending")
        bound_session_id = (
            row.get("checkout_session_id")
            if reuse_attempt and row["checkout_session_attempt"] == attempt else None
        )
        if not bound_session_id:
            if reuse_attempt and (expires is None or expires <= now):
                raise HTTPException(
                    status_code=409, detail="Resolve the previous checkout in Workspace Settings before starting another."
                )
            if not price_id:
                raise HTTPException(status_code=503, detail=f"Stripe price ID for {payload.plan} is not configured")
        scoped = not reuse_attempt or row["checkout_scoped_attempt"] == attempt
        correlated = not reuse_attempt or row["checkout_correlated_attempt"] == attempt
        if not reuse_attempt:
            attempt = uuid4()
            expires = now.replace(microsecond=0) + _CHECKOUT_LIFETIME
            await conn.execute(
                """
                UPDATE org_subscriptions
                SET checkout_attempt = $2, checkout_plan = $3, checkout_expires_at = $4,
                    checkout_correlated_attempt = $2, checkout_scoped_attempt = $2,
                    checkout_session_attempt = NULL, checkout_session_id = NULL, updated_at = clock_timestamp()
                WHERE org_id = $1
                """,
                org_id,
                attempt,
                payload.plan,
                expires,
            )

    if bound_session_id:
        session = await _stripe_request("GET", f"/checkout/sessions/{quote(bound_session_id, safe='')}", {})
        return await _checkout_response(request, org_id, customer_id, attempt, session)

    base_url = settings.public_url.rstrip("/")
    data = {
        "mode": "subscription",
        "customer": customer_id,
        "expires_at": str(int(expires.timestamp())),
        "line_items[0][price]": price_id,
        "line_items[0][quantity]": "1",
        "client_reference_id": str(org_id),
        "success_url": f"{base_url}/settings?billing=success",
        "cancel_url": f"{base_url}/settings?billing=canceled",
    }
    variants = [(scoped, correlated)]
    if scoped:
        variants.append((False, correlated))
    if correlated:
        variants.append((False, False))

    idempotency_key = f"metis-checkout-{attempt}"
    try:
        for index, (scoped, correlated) in enumerate(variants):
            request_data = dict(data)
            if scoped:
                for result, field in (("success", "success_url"), ("canceled", "cancel_url")):
                    params = urlencode({"billing": result, "billing_workspace": str(org_id)})
                    request_data[field] = f"{base_url}/settings/workspace?{params}"
            if correlated:
                request_data["metadata[metis_checkout_attempt]"] = str(attempt)
            try:
                session = await _stripe_request(
                    "POST", "/checkout/sessions", request_data, idempotency_key=idempotency_key,
                )
                break
            except _CheckoutIdempotencyMismatch:
                # An older edge may already have used this key with its own parameters.
                if index == len(variants) - 1:
                    raise
    except _CheckoutRejected:
        # A definitive rejection can follow an earlier successful request.
        # Preserve a known session or any open or completed session in this window.
        if row["checkout_session_attempt"] != attempt:
            async with asyncio.timeout(20):
                async for candidate in _stripe_list("/checkout/sessions", _checkout_list_params(customer_id, expires)):
                    if _checkout_belongs_to(candidate, org_id) and candidate.get("status") != "expired":
                        break
                else:
                    if await _current_subscription(customer_id) is None:
                        await _release_checkout_attempt(request, org_id, customer_id, attempt, only_unbound=True)
        raise

    session_id = session.get("id")
    if isinstance(session_id, str) and session_id:
        async with asyncio.timeout(5), tenant_connection(pool, org_id, transaction=True) as conn:
            saved = await conn.execute(
                """
                UPDATE org_subscriptions
                SET checkout_scoped_attempt = $4, checkout_correlated_attempt = $5,
                    checkout_session_attempt = $2, checkout_session_id = $6
                WHERE org_id = $1 AND checkout_attempt = $2 AND stripe_customer_id = $3
                """,
                org_id, attempt, customer_id, attempt if scoped else None, attempt if correlated else None, session_id,
            )
        if saved != "UPDATE 1":
            raise HTTPException(status_code=409, detail="The pending checkout has changed. Refresh Workspace Settings.")
    if reuse_attempt and session.get("status") == "open" and isinstance(session_id, str):
        # Stripe can replay a cached creation response after the session has expired.
        session = await _stripe_request("GET", f"/checkout/sessions/{quote(session_id, safe='')}", {})
    return await _checkout_response(request, org_id, customer_id, attempt, session)


async def _checkout_response(
    request: Request, org_id: UUID, customer_id: str, attempt: UUID, session: dict[str, Any],
) -> dict:
    if session.get("status") == "expired":
        if await _current_subscription(customer_id) is None:
            await _release_checkout_attempt(request, org_id, customer_id, attempt)
        raise HTTPException(status_code=409, detail="Checkout expired. Start a new checkout.")
    if not session.get("url"):
        raise HTTPException(status_code=409, detail="Checkout is complete or no longer available")
    return {"checkout_url": session["url"]}


@router.delete("/checkout")
async def cancel_checkout(request: Request, attempt: UUID | None = None) -> dict:
    _require_billing_enabled()
    org_id = _get_org_id(request)
    async with asyncio.timeout(5), tenant_connection(request.app.state.pool, org_id) as conn:
        await _require_billing_owner(request, conn, org_id)
        lookup = await conn.fetchrow(
            """
            SELECT org_id, stripe_customer_id, checkout_attempt, checkout_expires_at,
                   checkout_session_attempt, checkout_session_id
            FROM org_subscriptions WHERE org_id = $1
            """,
            org_id,
        )
    if lookup is None or lookup["checkout_attempt"] is None or lookup["checkout_expires_at"] is None:
        return {"canceled": False}

    if attempt is not None and attempt != lookup["checkout_attempt"]:
        raise HTTPException(status_code=409, detail="The pending checkout has changed. Refresh Workspace Settings.")

    customer_id = lookup["stripe_customer_id"]
    params = _checkout_list_params(customer_id, lookup["checkout_expires_at"])
    async with asyncio.timeout(20):
        session = None
        unresolved_session = False
        async for candidate in _stripe_list("/checkout/sessions", params):
            if _matches_checkout(candidate, lookup):
                session = candidate
                break
            unresolved_session |= _checkout_belongs_to(candidate, org_id) and candidate.get("status") != "expired"

        if session is None and (
            datetime.now(UTC) < lookup["checkout_expires_at"] or unresolved_session
            or lookup["checkout_session_attempt"] == lookup["checkout_attempt"]
        ):
            raise HTTPException(status_code=409, detail="Stripe has not confirmed the pending checkout. Try again shortly.")
        # After the requested deadline, an unbound attempt can be cleared only
        # after a complete Stripe scan rules out every payable checkout.
        if session is not None and session["status"] == "open":
            session_path = f"/checkout/sessions/{quote(session['id'], safe='')}"
            try:
                session = await _stripe_request("POST", f"{session_path}/expire", {})
            except HTTPException:
                # Checkout could have expired or completed since the list response.
                session = await _stripe_request("GET", session_path, {})
        if (session is not None and session["status"] != "expired") or await _current_subscription(customer_id) is not None:
            raise HTTPException(status_code=409, detail="Manage the existing checkout or subscription in Stripe.")

    await _release_checkout_attempt(request, org_id, customer_id, lookup["checkout_attempt"], audit_cancellation=True)
    return {"canceled": True}


@router.post("/portal")
async def create_billing_portal_session(request: Request) -> dict:
    _require_billing_enabled()
    org_id = _get_org_id(request)
    async with asyncio.timeout(3), tenant_connection(request.app.state.pool, org_id) as conn:
        await _require_billing_owner(request, conn, org_id)
        customer_id = await conn.fetchval(
            "SELECT stripe_customer_id FROM org_subscriptions WHERE org_id = $1",
            org_id,
        )
    if not customer_id:
        raise HTTPException(status_code=404, detail="No active billing account found for this workspace")
    portal = await _stripe_request(
        "POST", "/billing_portal/sessions",
        {
            "customer": customer_id,
            "return_url": f"{settings.public_url.rstrip('/')}/settings",
        },
    )
    return {"portal_url": portal["url"]}


@webhook_router.post("/webhook")
async def stripe_webhook(request: Request) -> dict:
    _require_billing_enabled()
    check_billing_webhook_rate_limit(request)
    raw_body = await request.body()
    sig_header = request.headers.get("stripe-signature", "")
    if not verify_stripe_signature(raw_body, sig_header, settings.stripe_webhook_secret):
        raise HTTPException(status_code=400, detail="Invalid Stripe webhook signature")

    try:
        event = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Malformed webhook payload") from exc

    event_type = event.get("type", "")
    obj = (event.get("data") or {}).get("object") or {}

    if event_type not in {
        "checkout.session.completed", "checkout.session.expired", "customer.subscription.created",
        "customer.subscription.updated", "customer.subscription.deleted",
    }:
        return {"received": True}

    customer_id = obj.get("customer")
    if not isinstance(customer_id, str) or not customer_id:
        return {"received": True}

    pool = request.app.state.pool
    async with asyncio.timeout(3), control_connection(pool) as conn:
        lookup = await conn.fetchrow(
            """
            SELECT org_id, updated_at,
                   checkout_attempt, checkout_session_attempt, checkout_session_id
            FROM org_subscriptions
            WHERE stripe_customer_id = $1
            """,
            customer_id,
        )
    if lookup is None:
        return {"received": True}
    org_id = lookup["org_id"]
    observed_version = lookup["updated_at"]

    if event_type == "checkout.session.expired":
        if (
            obj.get("status") == "expired" and _matches_checkout(obj, lookup)
            and await _current_subscription(customer_id) is None
        ):
            await _release_checkout_attempt(request, org_id, customer_id, lookup["checkout_attempt"])
        return {"received": True}

    # Fetch again after a competing write. Stripe I/O always runs outside the row lock.
    for _ in range(3):
        subscription = await _current_subscription(customer_id)
        async with asyncio.timeout(5), tenant_connection(pool, org_id, transaction=True) as conn:
            previous = await conn.fetchrow(
                """
                SELECT plan, status, seat_limit, current_period_end,
                       stripe_subscription_id, checkout_attempt, updated_at
                FROM org_subscriptions
                WHERE org_id = $1 AND stripe_customer_id = $2
                FOR UPDATE
                """,
                org_id,
                customer_id,
            )
            if previous is None:
                return {"received": True}
            if previous["updated_at"] != observed_version:
                observed_version = previous["updated_at"]
                continue

            status = "canceled"
            plan = "free"
            seat_limit: int | None = _PLAN_SEAT_LIMITS["free"]
            period_end = None
            subscription_id = None
            if subscription is not None:
                plan = previous["plan"]
                seat_limit = previous["seat_limit"]
                subscription_id = subscription["id"]
                stripe_status = subscription["status"]
                status = (
                    stripe_status
                    if stripe_status in {"active", "trialing", "past_due", "incomplete"}
                    else "past_due"
                )
                item = next(iter(subscription.get("items", {}).get("data", [])), {})
                if stripe_status in {"active", "trialing"}:
                    resolved_plan = _plan_from_price_id(item.get("price", {}).get("id"))
                    if resolved_plan is None:
                        logger.warning(
                            "Unrecognized Stripe price ID on active subscription for org %s; preserving existing plan and seat limit",
                            org_id,
                        )
                    else:
                        plan = resolved_plan
                        seat_limit = _PLAN_SEAT_LIMITS[plan]
                timestamp = item.get("current_period_end") or subscription.get("current_period_end")
                if timestamp:
                    period_end = datetime.fromtimestamp(timestamp, tz=UTC)
            updated = {
                "plan": plan,
                "status": status,
                "seat_limit": seat_limit,
                "current_period_end": period_end,
                "stripe_subscription_id": subscription_id,
            }
            clear_checkout = subscription is not None and previous["checkout_attempt"] is not None
            # Record the accepted snapshot even when the entitlement is unchanged,
            # so an overlapping older snapshot must still be reconciled again.
            await conn.execute(
                """
                UPDATE org_subscriptions
                SET plan = $2, status = $3, seat_limit = $4,
                    current_period_end = $5, stripe_subscription_id = $6, updated_at = clock_timestamp(),
                    checkout_attempt = CASE WHEN $7 THEN NULL ELSE checkout_attempt END,
                    checkout_plan = CASE WHEN $7 THEN NULL ELSE checkout_plan END,
                    checkout_expires_at = CASE WHEN $7 THEN NULL ELSE checkout_expires_at END,
                    checkout_correlated_attempt = CASE WHEN $7 THEN NULL ELSE checkout_correlated_attempt END,
                    checkout_scoped_attempt = CASE WHEN $7 THEN NULL ELSE checkout_scoped_attempt END,
                    checkout_session_attempt = CASE WHEN $7 THEN NULL ELSE checkout_session_attempt END,
                    checkout_session_id = CASE WHEN $7 THEN NULL ELSE checkout_session_id END
                WHERE org_id = $1
                """,
                org_id, plan, status, updated["seat_limit"], period_end, subscription_id, clear_checkout,
            )
            changes = {
                key: {"from": previous[key], "to": updated[key]}
                for key in ("plan", "status", "seat_limit") if previous[key] != updated[key]
            }
            repo = getattr(request.app.state, "analytics_repo", None)
            if changes and repo is not None:
                await repo.record_audit_log(
                    org_id=org_id, actor="system", category="budget", action="billing.subscription_updated",
                    entity_type="workspace", entity_id=str(org_id),
                    summary="Updated the workspace subscription", changes=changes, connection=conn,
                )
            return {"received": True}
    raise HTTPException(status_code=503, detail="Subscription reconciliation is busy", headers={"Retry-After": "5"})
