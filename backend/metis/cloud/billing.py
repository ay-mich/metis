from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import time
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from metis.analytics.router import _get_org_id
from metis.config import settings
from metis.dashboard_security import require_dashboard_access
from metis.tenant import control_connection, tenant_connection

router = APIRouter(
    prefix="/api/v1/billing",
    tags=["billing"],
    dependencies=[Depends(require_dashboard_access)],
)
webhook_router = APIRouter(prefix="/api/v1/billing", tags=["billing"])

_STRIPE_API_BASE = "https://api.stripe.com/v1"
_WEBHOOK_TOLERANCE_SECONDS = 300
_PLAN_SEAT_LIMITS: dict[str, int | None] = {
    "free": 5,
    "pro": 50,
    "team": 250,
    "enterprise": None,
}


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
            raise HTTPException(status_code=502, detail="Stripe billing request failed")
        return resp.json()


def _plan_from_price_id(price_id: str | None) -> str:
    if price_id and price_id == settings.stripe_price_id_team:
        return "team"
    if price_id and price_id == settings.stripe_price_id_pro:
        return "pro"
    return "free"


async def _current_subscription(customer_id: str) -> dict[str, Any] | None:
    response = await _stripe_request(
        "GET", "/subscriptions", {"customer": customer_id, "status": "all", "limit": "100"}
    )
    return next(
        (subscription for subscription in response["data"]
         if subscription["status"] not in ("canceled", "incomplete_expired")),
        None,
    )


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
                   stripe_customer_id IS NOT NULL AS has_customer
            FROM org_subscriptions
            WHERE org_id = $1
            """,
            org_id,
        )
    if row is None:
        return {
            "billing_enabled": True,
            "plan": "free",
            "status": "active",
            "seat_limit": _PLAN_SEAT_LIMITS["free"],
            "current_period_end": None,
            "has_customer": False,
        }
    return {
        "billing_enabled": True,
        "plan": row["plan"],
        "status": row["status"],
        "seat_limit": row["seat_limit"],
        "current_period_end": row["current_period_end"].isoformat() if row["current_period_end"] else None,
        "has_customer": bool(row["has_customer"]),
    }


@router.post("/checkout")
async def create_checkout_session(request: Request, payload: CreateCheckoutRequest) -> dict:
    _require_billing_enabled()
    price_id = (
        settings.stripe_price_id_pro if payload.plan == "pro" else settings.stripe_price_id_team
    )
    if not price_id:
        raise HTTPException(status_code=503, detail=f"Stripe price ID for {payload.plan} is not configured")
    org_id = _get_org_id(request)
    async with asyncio.timeout(50), tenant_connection(
        request.app.state.pool, org_id, transaction=True
    ) as conn:
        await conn.execute(
            "INSERT INTO org_subscriptions (org_id) VALUES ($1) ON CONFLICT (org_id) DO NOTHING", org_id
        )
        row = await conn.fetchrow(
            """
            SELECT stripe_customer_id, checkout_attempt, checkout_plan, checkout_expires_at
            FROM org_subscriptions WHERE org_id = $1 FOR UPDATE
            """,
            org_id,
        )
        customer_id = row["stripe_customer_id"]
        if customer_id is None:
            customer = await _stripe_request(
                "POST", "/customers", {"metadata[org_id]": str(org_id)},
                idempotency_key=f"metis-customer-{org_id}",
            )
            customer_id = customer["id"]
            await conn.execute(
                "UPDATE org_subscriptions SET stripe_customer_id = $2 WHERE org_id = $1", org_id, customer_id
            )
        if await _current_subscription(customer_id) is not None:
            raise HTTPException(status_code=409, detail="Manage the existing subscription in the billing portal")

        now = datetime.now(UTC)
        attempt = row["checkout_attempt"]
        expires = row["checkout_expires_at"]
        if attempt is None or expires is None or expires <= now:
            attempt = uuid4()
            expires = now + timedelta(hours=23)
            await conn.execute(
                """
                UPDATE org_subscriptions
                SET checkout_attempt = $2, checkout_plan = $3, checkout_expires_at = $4
                WHERE org_id = $1
                """,
                org_id, attempt, payload.plan, expires,
            )
        elif row["checkout_plan"] != payload.plan:
            raise HTTPException(status_code=409, detail="A checkout for another plan is already pending")

    base_url = settings.public_url.rstrip("/")
    session = await _stripe_request(
        "POST", "/checkout/sessions",
        {
            "mode": "subscription",
            "customer": customer_id,
            "expires_at": str(int(expires.timestamp())),
            "line_items[0][price]": price_id,
            "line_items[0][quantity]": "1",
            "client_reference_id": str(org_id),
            "success_url": f"{base_url}/settings?billing=success",
            "cancel_url": f"{base_url}/settings?billing=canceled",
        },
        idempotency_key=f"metis-checkout-{attempt}",
    )
    if not session.get("url"):
        raise HTTPException(status_code=409, detail="Checkout is complete or no longer available")
    return {"checkout_url": session["url"]}


@router.post("/portal")
async def create_billing_portal_session(request: Request) -> dict:
    _require_billing_enabled()
    org_id = _get_org_id(request)
    async with asyncio.timeout(3), tenant_connection(request.app.state.pool, org_id) as conn:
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
        "checkout.session.completed", "customer.subscription.created",
        "customer.subscription.updated", "customer.subscription.deleted",
    }:
        return {"received": True}

    customer_id = obj.get("customer")
    if not isinstance(customer_id, str) or not customer_id:
        return {"received": True}

    pool = request.app.state.pool
    async with asyncio.timeout(3), control_connection(pool) as conn:
        org_id = await conn.fetchval(
            "SELECT org_id FROM org_subscriptions WHERE stripe_customer_id = $1", customer_id
        )
    if org_id is None:
        return {"received": True}

    # Hold the row lock while fetching current state, so concurrent deliveries
    # cannot apply an older view obtained before another request committed.
    async with asyncio.timeout(25), tenant_connection(pool, org_id, transaction=True) as conn:
        previous = await conn.fetchrow(
            """
            SELECT plan, status, seat_limit, current_period_end, stripe_subscription_id, checkout_attempt
            FROM org_subscriptions WHERE org_id = $1 AND stripe_customer_id = $2 FOR UPDATE
            """,
            org_id, customer_id,
        )
        if previous is None:
            return {"received": True}
        subscription = await _current_subscription(customer_id)
        status = "canceled"
        plan = "free"
        period_end = None
        subscription_id = None
        if subscription is not None:
            subscription_id = subscription["id"]
            stripe_status = subscription["status"]
            status = stripe_status if stripe_status in {"active", "trialing", "past_due", "incomplete"} else "past_due"
            item = next(iter(subscription.get("items", {}).get("data", [])), {})
            plan = _plan_from_price_id(item.get("price", {}).get("id"))
            timestamp = item.get("current_period_end") or subscription.get("current_period_end")
            if timestamp:
                period_end = datetime.fromtimestamp(timestamp, tz=UTC)
        updated = {
            "plan": plan,
            "status": status,
            "seat_limit": _PLAN_SEAT_LIMITS[plan],
            "current_period_end": period_end,
            "stripe_subscription_id": subscription_id,
        }
        clear_checkout = subscription is not None and previous["checkout_attempt"] is not None
        if clear_checkout or any(previous[key] != value for key, value in updated.items()):
            await conn.execute(
                """
                UPDATE org_subscriptions
                SET plan = $2, status = $3, seat_limit = $4,
                    current_period_end = $5, stripe_subscription_id = $6, updated_at = NOW(),
                    checkout_attempt = CASE WHEN $7 THEN NULL ELSE checkout_attempt END,
                    checkout_plan = CASE WHEN $7 THEN NULL ELSE checkout_plan END,
                    checkout_expires_at = CASE WHEN $7 THEN NULL ELSE checkout_expires_at END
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
