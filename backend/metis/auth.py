from __future__ import annotations

import hashlib
import hmac
import time
from dataclasses import dataclass
from uuid import UUID

import asyncpg
from fastapi import HTTPException, Request, status

from metis.config import settings
from metis.db import hash_api_key


@dataclass(slots=True)
class ResolvedKey:
    key_id: UUID
    org_id: UUID
    default_team: str | None
    expires_at: float


class IngestKeyCache:
    """In-memory TTL cache mapping SHA-256(token) -> org_id for fast OTLP auth."""

    def __init__(self, pool: asyncpg.Pool, ttl_seconds: float = 60.0) -> None:
        self.pool = pool
        self.ttl_seconds = ttl_seconds
        self._cache: dict[str, ResolvedKey] = {}

    def invalidate(self) -> None:
        self._cache.clear()

    async def resolve(self, raw_token: str) -> ResolvedKey | None:
        key_hash = hash_api_key(raw_token)
        now = time.monotonic()
        cached = self._cache.get(key_hash)
        if cached and cached.expires_at > now:
            return cached

        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT id, org_id, default_team
                FROM ingest_keys
                WHERE key_hash = $1 AND revoked_at IS NULL
                """,
                key_hash,
            )
            if row is None:
                self._cache.pop(key_hash, None)
                return None

        resolved = ResolvedKey(
            key_id=row["id"],
            org_id=row["org_id"],
            default_team=row["default_team"],
            expires_at=now + self.ttl_seconds,
        )
        self._cache[key_hash] = resolved
        return resolved


def extract_bearer_token(request: Request) -> str | None:
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    x_key = request.headers.get("x-metis-key", "").strip()
    if x_key:
        return x_key
    return None


def make_session_cookie(username: str = "admin") -> str:
    sig = hmac.new(
        settings.session_secret.encode("utf-8"),
        username.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{username}.{sig}"


def verify_session_cookie(cookie_value: str | None) -> bool:
    if not cookie_value or "." not in cookie_value:
        return False
    username, sig = cookie_value.split(".", 1)
    expected = make_session_cookie(username).split(".", 1)[1]
    return hmac.compare_digest(sig, expected)


def get_current_actor(request: Request) -> str:
    """Resolve the human actor name for audit logging."""
    cookie = request.cookies.get("metis_session")
    if verify_session_cookie(cookie) and cookie:
        username = cookie.split(".", 1)[0].strip()
        if username:
            return username
    header_actor = request.headers.get("x-metis-actor", "").strip()
    if header_actor:
        return header_actor[:120]
    return "admin"


def require_dashboard_auth(request: Request) -> None:
    """Enforce optional password auth when AUTH_MODE=password."""
    if settings.auth_mode.lower() != "password":
        return
    cookie = request.cookies.get("metis_session")
    if not verify_session_cookie(cookie):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
