from __future__ import annotations

import asyncio
import hmac
import re
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

import asyncpg
from fastapi import Request

from metis.config import settings
from metis.db import hash_api_key


class IngestKeyLookupBusy(Exception):
    """The edge is already using its database allowance for uncached keys."""


@dataclass(slots=True)
class ResolvedKey:
    key_id: UUID
    org_id: UUID
    default_team: str | None
    expires_at: float


class IngestKeyCache:
    """In-memory TTL cache mapping SHA-256(token) -> org_id for fast OTLP auth."""

    def __init__(self, pool: asyncpg.Pool, ttl_seconds: float | None = None) -> None:
        self.pool = pool
        ttl = settings.ingest_key_cache_ttl_seconds if ttl_seconds is None else ttl_seconds
        self.ttl_seconds = max(0.0, min(ttl, 60.0))
        self._cache: OrderedDict[str, ResolvedKey] = OrderedDict()
        self._negative_cache: OrderedDict[str, float] = OrderedDict()
        self._generation = 0
        # Leave most of the shared runtime pool available to dashboard and worker queries.
        self._lookup_slots = asyncio.Semaphore(4)

    def invalidate(self) -> None:
        self._generation += 1
        self._cache.clear()
        self._negative_cache.clear()

    async def resolve(self, raw_token: str) -> ResolvedKey | None:
        if not raw_token or len(raw_token) > 512:
            return None
        key_hash = hash_api_key(raw_token)
        now = time.monotonic()
        cached = self._cache.get(key_hash)
        if cached and cached.expires_at > now:
            self._cache.move_to_end(key_hash)
            return cached
        neg_until = self._negative_cache.get(key_hash)
        if neg_until is not None:
            if neg_until > now:
                self._negative_cache.move_to_end(key_hash)
                return None
            self._negative_cache.pop(key_hash, None)

        if self._lookup_slots.locked():
            raise IngestKeyLookupBusy

        generation = self._generation
        async with self._lookup_slots, asyncio.timeout(3), self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT id, org_id, default_team,
                       EXTRACT(EPOCH FROM expires_at - statement_timestamp()) AS remaining_seconds
                FROM ingest_keys
                WHERE key_hash = $1 AND revoked_at IS NULL
                AND (expires_at IS NULL OR expires_at > statement_timestamp())
                """,
                key_hash,
            )
            if row is None:
                self._cache.pop(key_hash, None)
                neg_ttl = min(self.ttl_seconds, 5.0)
                if neg_ttl > 0 and generation == self._generation:
                    self._negative_cache[key_hash] = now + neg_ttl
                    self._negative_cache.move_to_end(key_hash)
                    if len(self._negative_cache) > 4096:
                        self._negative_cache.popitem(last=False)
                return None

        self._negative_cache.pop(key_hash, None)

        remaining = row["remaining_seconds"]
        if remaining is not None and now + float(remaining) <= time.monotonic():
            return None
        ttl = self.ttl_seconds if remaining is None else min(self.ttl_seconds, float(remaining))
        resolved = ResolvedKey(
            key_id=row["id"],
            org_id=row["org_id"],
            default_team=row["default_team"],
            expires_at=now + ttl,
        )
        if ttl > 0 and generation == self._generation:
            self._cache[key_hash] = resolved
            self._cache.move_to_end(key_hash)
            if len(self._cache) > 4096:
                self._cache.popitem(last=False)
        return resolved


def extract_bearer_token(request: Request) -> str | None:
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    x_key = request.headers.get("x-metis-key", "").strip()
    if x_key:
        return x_key
    return None


DashboardRole = Literal["admin", "viewer"]
DASHBOARD_SESSION_COOKIE = "metis_session"
_SESSION_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}\Z")


def _session_hash(request: Request) -> str | None:
    cookie = request.cookies.get(DASHBOARD_SESSION_COOKIE)
    return hash_api_key(cookie) if cookie and _SESSION_TOKEN.fullmatch(cookie) else None


def _session_generation(role: DashboardRole) -> str:
    password = settings.admin_password if role == "admin" else settings.dashboard_viewer_password
    return hmac.digest(settings.session_secret.encode(), f"{role}\0{password}".encode(), "sha256").hex()


def check_dashboard_password(password: str) -> DashboardRole | None:
    submitted = password.encode()
    admin = settings.admin_password.encode()
    viewer = settings.dashboard_viewer_password.encode()
    admin_matches = hmac.compare_digest(submitted, admin)
    viewer_matches = hmac.compare_digest(submitted, viewer)
    if admin and admin_matches:
        return "admin"
    if viewer and viewer_matches:
        return "viewer"
    return None


async def resolve_dashboard_role(request: Request) -> DashboardRole | None:
    if settings.auth_mode == "none" and settings.deployment_mode == "local":
        return "admin"
    if settings.auth_mode != "password":
        return None

    token_hash = _session_hash(request)
    if token_hash is None:
        return None
    async with asyncio.timeout(3), request.app.state.pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT role, credential_generation
            FROM dashboard_sessions
            WHERE org_id = $1 AND token_hash = $2 AND expires_at > NOW()
            """,
            request.app.state.default_org_id,
            token_hash,
        )
    if row is None:
        return None
    role = row["role"]
    return role if hmac.compare_digest(row["credential_generation"], _session_generation(role)) else None


async def create_dashboard_session(request: Request, role: DashboardRole) -> str:
    token = secrets.token_urlsafe(32)
    async with asyncio.timeout(3), request.app.state.pool.acquire() as conn:
        await conn.execute(
            """
            WITH expired AS (
                DELETE FROM dashboard_sessions
                WHERE org_id = $1 AND (expires_at <= NOW() OR token_hash = $2)
            )
            INSERT INTO dashboard_sessions (org_id, token_hash, role, credential_generation, expires_at)
            VALUES ($1, $3, $4, $5, NOW() + make_interval(secs => $6::int))
            """,
            request.app.state.default_org_id,
            _session_hash(request),
            hash_api_key(token),
            role,
            _session_generation(role),
            settings.dashboard_session_ttl_seconds,
        )
    return token


async def revoke_dashboard_session(request: Request) -> None:
    token_hash = _session_hash(request)
    if token_hash is None or settings.auth_mode != "password":
        return
    async with asyncio.timeout(3), request.app.state.pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM dashboard_sessions WHERE org_id = $1 AND token_hash = $2",
            request.app.state.default_org_id,
            token_hash,
        )


def get_current_actor(request: Request) -> str:
    return getattr(request.state, "dashboard_role", None) or "anonymous"
