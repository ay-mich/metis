from __future__ import annotations

import asyncio
import hashlib
import hmac
import re
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal
from uuid import UUID

import asyncpg
from fastapi import Request

from metis.config import settings
from metis.db import hash_api_key
from metis.tenant import control_connection


class IngestKeyLookupBusy(Exception):
    """The edge is already using its database allowance for uncached keys."""


@dataclass(slots=True)
class ResolvedKey:
    key_id: UUID
    org_id: UUID
    default_team: str | None
    expires_at: float
    privacy_mode: Literal["privacy_first", "full_capture"] = "privacy_first"
    capture_generation: int = 0


class IngestKeyCache:
    """In-memory TTL cache mapping SHA-256(token) -> org_id for fast OTLP auth."""

    _MAX_PENDING_LOOKUPS = 16
    _LOOKUP_WAIT_SECONDS = 0.25

    def __init__(self, pool: asyncpg.Pool, ttl_seconds: float | None = None) -> None:
        self.pool = pool
        ttl = settings.ingest_key_cache_ttl_seconds if ttl_seconds is None else ttl_seconds
        self.ttl_seconds = max(0.0, min(ttl, 60.0))
        self._cache: OrderedDict[str, ResolvedKey] = OrderedDict()
        self._negative_cache: OrderedDict[str, float] = OrderedDict()
        self._generation = 0
        # Leave most of the shared runtime pool available to dashboard and worker queries.
        self._lookup_slots = asyncio.Semaphore(4)
        self._pending: dict[tuple[int, str], asyncio.Task[ResolvedKey | None]] = {}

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

        for _ in range(2):
            generation = self._generation
            pending_key = (generation, key_hash)
            lookup = self._pending.get(pending_key)
            if lookup is not None and lookup.done():
                self._pending.pop(pending_key)
                lookup = None
            if lookup is None:
                if len(self._pending) >= self._MAX_PENDING_LOOKUPS:
                    raise IngestKeyLookupBusy
                lookup = asyncio.create_task(self._lookup(key_hash, generation))
                self._pending[pending_key] = lookup
                lookup.add_done_callback(lambda task, key=pending_key: self._finish_lookup(key, task))
            # A disconnected caller must not cancel the lookup for its siblings.
            resolved = await asyncio.shield(lookup)
            if generation == self._generation:
                return resolved
        raise IngestKeyLookupBusy

    def _finish_lookup(self, key: tuple[int, str], task: asyncio.Task[ResolvedKey | None]) -> None:
        if self._pending.get(key) is task:
            self._pending.pop(key)
        if not task.cancelled():
            task.exception()

    async def _lookup(self, key_hash: str, generation: int) -> ResolvedKey | None:
        try:
            async with asyncio.timeout(self._LOOKUP_WAIT_SECONDS):
                await self._lookup_slots.acquire()
        except TimeoutError as exc:
            raise IngestKeyLookupBusy from exc
        try:
            return await self._lookup_in_db(key_hash, generation)
        finally:
            self._lookup_slots.release()

    async def _lookup_in_db(self, key_hash: str, generation: int) -> ResolvedKey | None:
        now = time.monotonic()
        async with asyncio.timeout(3), control_connection(self.pool) as conn:
            row = await conn.fetchrow(
                """
                SELECT k.id, k.org_id, k.default_team, o.privacy_mode, o.capture_generation,
                       EXTRACT(EPOCH FROM k.expires_at - statement_timestamp()) AS remaining_seconds
                FROM ingest_keys k JOIN organizations o ON o.id = k.org_id
                WHERE k.key_hash = $1 AND k.revoked_at IS NULL AND o.slug <> 'demo'
                AND (k.expires_at IS NULL OR k.expires_at > statement_timestamp())
                """,
                key_hash,
            )
            if row is None:
                if generation == self._generation:
                    self._cache.pop(key_hash, None)
                    neg_ttl = min(self.ttl_seconds, 5.0)
                    if neg_ttl > 0:
                        self._negative_cache[key_hash] = now + neg_ttl
                        self._negative_cache.move_to_end(key_hash)
                        if len(self._negative_cache) > 4096:
                            self._negative_cache.popitem(last=False)
                return None

        if generation == self._generation:
            self._negative_cache.pop(key_hash, None)

        remaining = row["remaining_seconds"]
        if remaining is not None and now + float(remaining) <= time.monotonic():
            return None
        ttl = self.ttl_seconds if remaining is None else min(self.ttl_seconds, float(remaining))
        raw_privacy = row.get("privacy_mode", "privacy_first")
        privacy_mode: Literal["privacy_first", "full_capture"] = (
            "full_capture" if raw_privacy == "full_capture" else "privacy_first"
        )
        resolved = ResolvedKey(
            key_id=row["id"],
            org_id=row["org_id"],
            default_team=row["default_team"],
            expires_at=now + ttl,
            privacy_mode=privacy_mode,
            capture_generation=int(row.get("capture_generation", 0)),
        )
        # An expired opt-in must never authorize new content on another edge.
        if privacy_mode == "privacy_first" and ttl > 0 and generation == self._generation:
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
WorkspaceRole = Literal["owner", "admin", "viewer"]
DASHBOARD_SESSION_COOKIE = "metis_session"
_SESSION_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}\Z")


@dataclass(slots=True)
class DashboardPrincipal:
    role: DashboardRole
    auth_method: Literal["none", "password", "oidc"]
    user_id: UUID | None = None
    email: str | None = None
    display_name: str | None = None


def _session_hash(request: Request) -> str | None:
    cookie = request.cookies.get(DASHBOARD_SESSION_COOKIE)
    return hash_api_key(cookie) if cookie and _SESSION_TOKEN.fullmatch(cookie) else None


_SESSION_GENERATION_PBKDF2_ITERATIONS = 600_000


@lru_cache(maxsize=16)
def _derive_session_generation(session_secret: str, role: DashboardRole, password: str) -> str:
    salt = f"{session_secret}\0{role}".encode()
    return hashlib.pbkdf2_hmac(
        "sha256",
        password.encode(),
        salt,
        _SESSION_GENERATION_PBKDF2_ITERATIONS,
        dklen=32,
    ).hex()


def _session_generation(role: DashboardRole) -> str:
    password = settings.admin_password if role == "admin" else settings.dashboard_viewer_password
    return _derive_session_generation(settings.session_secret, role, password)


def _user_session_generation(user_id: UUID) -> str:
    return hmac.digest(settings.session_secret.encode(), f"oidc\0{user_id}".encode(), "sha256").hex()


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


async def resolve_dashboard_principal(request: Request) -> DashboardPrincipal | None:
    if settings.auth_mode == "none" and settings.deployment_mode == "local":
        return DashboardPrincipal(role="admin", auth_method="none")
    if settings.auth_mode not in ("password", "oidc", "hybrid"):
        return None

    token_hash = _session_hash(request)
    if token_hash is None:
        return None
    async with asyncio.timeout(3), request.app.state.pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT ds.role, ds.credential_generation, ds.user_id, ds.auth_method,
                   u.email, u.display_name
            FROM dashboard_sessions ds
            LEFT JOIN users u ON u.id = ds.user_id
            WHERE ds.org_id = $1 AND ds.token_hash = $2 AND ds.expires_at > NOW()
            """,
            request.app.state.default_org_id,
            token_hash,
        )
    if row is None:
        return None
    role = row["role"]
    user_id = row.get("user_id") if hasattr(row, "get") else None
    auth_method = (row.get("auth_method") if hasattr(row, "get") else None) or "password"
    if user_id is not None and auth_method == "oidc":
        if settings.auth_mode not in ("oidc", "hybrid"):
            return None
        if not hmac.compare_digest(row["credential_generation"], _user_session_generation(user_id)):
            return None
        return DashboardPrincipal(
            role=role,
            auth_method="oidc",
            user_id=user_id,
            email=row.get("email"),
            display_name=row.get("display_name") or row.get("email"),
        )
    if settings.auth_mode not in ("password", "hybrid"):
        return None
    if not hmac.compare_digest(row["credential_generation"], _session_generation(role)):
        return None
    return DashboardPrincipal(role=role, auth_method="password")


async def resolve_dashboard_role(request: Request) -> DashboardRole | None:
    principal = await resolve_dashboard_principal(request)
    request.state.dashboard_principal = principal
    return principal.role if principal is not None else None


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


async def create_user_dashboard_session(
    request: Request, user_id: UUID, role: DashboardRole = "admin"
) -> str:
    token = secrets.token_urlsafe(32)
    async with asyncio.timeout(3), request.app.state.pool.acquire() as conn:
        await conn.execute(
            """
            WITH expired AS (
                DELETE FROM dashboard_sessions
                WHERE org_id = $1 AND (expires_at <= NOW() OR token_hash = $2)
            )
            INSERT INTO dashboard_sessions (
                org_id, token_hash, role, credential_generation, expires_at, user_id, auth_method
            )
            VALUES ($1, $3, $4, $5, NOW() + make_interval(secs => $6::int), $7, 'oidc')
            """,
            request.app.state.default_org_id,
            _session_hash(request),
            hash_api_key(token),
            role,
            _user_session_generation(user_id),
            settings.dashboard_session_ttl_seconds,
            user_id,
        )
    return token


async def revoke_dashboard_session(request: Request) -> None:
    token_hash = _session_hash(request)
    if token_hash is None or settings.auth_mode == "none":
        return
    async with asyncio.timeout(3), request.app.state.pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM dashboard_sessions WHERE org_id = $1 AND token_hash = $2",
            request.app.state.default_org_id,
            token_hash,
        )


def get_current_principal(request: Request) -> DashboardPrincipal | None:
    return getattr(request.state, "dashboard_principal", None)


def get_current_actor(request: Request) -> str:
    principal = get_current_principal(request)
    if principal is not None and principal.email:
        return principal.email
    return getattr(request.state, "dashboard_role", None) or "anonymous"
