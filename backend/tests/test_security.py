from __future__ import annotations

import gzip
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
import pytest

from metis.auth import ResolvedKey
from metis.ingest.allowlist import ALLOWED_EVENT_ATTRS, ALLOWED_RESOURCE_ATTRS
from metis.ingest.otlp import PayloadTooLargeError, decompress_body
from metis.ingest.router import SlidingWindowRateLimiter
from metis.main import app


class _FakeKeyCache:
    def __init__(self, valid_token: str) -> None:
        self.valid_token = valid_token
        self.org_id = uuid4()

    async def resolve(self, raw_token: str) -> ResolvedKey | None:
        if raw_token == self.valid_token:
            return ResolvedKey(
                key_id=uuid4(),
                org_id=self.org_id,
                default_team="Platform",
                expires_at=9_999_999_999.0,
            )
        return None


class _FakeWorker:
    def __init__(self) -> None:
        self.items: list = []

    def enqueue_many(self, items: list) -> bool:
        self.items.extend(items)
        return True


class _FakeConn:
    def __init__(self, should_fail: bool = False) -> None:
        self.should_fail = should_fail

    async def fetchval(self, query: str) -> int:
        if self.should_fail:
            raise ConnectionError("Postgres unreachable")
        return 1


class _FakePool:
    def __init__(self, should_fail: bool = False) -> None:
        self.should_fail = should_fail

    @asynccontextmanager
    async def acquire(self, timeout: float | None = None):
        if self.should_fail:
            raise ConnectionError("Postgres unreachable")
        yield _FakeConn(should_fail=self.should_fail)


def test_allowlist_explicitly_excludes_sensitive_keys() -> None:
    forbidden = {
        "prompt",
        "user_prompt",
        "assistant_response",
        "response",
        "tool_parameters",
        "tool_input",
        "tool_output",
        "raw_body",
        "body",
        "file_content",
        "command",
    }
    assert ALLOWED_EVENT_ATTRS.isdisjoint(forbidden)
    assert ALLOWED_RESOURCE_ATTRS.isdisjoint(forbidden)


def test_decompress_body_blocks_gzip_bomb() -> None:
    # 3 MB of zeros compresses to ~3 KB, testing anti-gzip-bomb protection
    three_mb = b"A" * (3 * 1024 * 1024)
    compressed = gzip.compress(three_mb)
    assert len(compressed) < 50_000

    with pytest.raises(PayloadTooLargeError):
        decompress_body(compressed, "gzip", max_bytes=2 * 1024 * 1024)


@pytest.mark.asyncio
async def test_write_only_ingest_keys_rejected_on_api_routes() -> None:
    token = "mt_live_secret_write_only_token"
    app.state.key_cache = _FakeKeyCache(token)
    app.state.ingest_worker = _FakeWorker()
    app.state.ingest_rate_limiter = SlidingWindowRateLimiter(max_requests=100)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        for path in ("/api/v1/seats", "/api/v1/spend", "/api/v1/setup", "/api/v1/auth/status"):
            r1 = await client.get(path, headers={"Authorization": f"Bearer {token}"})
            assert r1.status_code == 403, f"Expected 403 on {path} with Bearer token"

            r2 = await client.get(path, headers={"X-Metis-Key": token})
            assert r2.status_code == 403, f"Expected 403 on {path} with X-Metis-Key"

        # Same token IS accepted on /v1/logs
        ok = await client.post(
            "/v1/logs",
            content=b"{}",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
        )
        assert ok.status_code == 200


@pytest.mark.asyncio
async def test_ingest_rejects_oversized_raw_and_gzip_bomb_with_413() -> None:
    token = "mt_live_size_test_token"
    app.state.key_cache = _FakeKeyCache(token)
    app.state.ingest_worker = _FakeWorker()
    app.state.ingest_rate_limiter = SlidingWindowRateLimiter(max_requests=100)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        # 1. Raw body > 2 MB
        oversized = b"x" * (2 * 1024 * 1024 + 10)
        r_raw = await client.post(
            "/v1/logs",
            content=oversized,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
        )
        assert r_raw.status_code == 413

        # 2. Gzip bomb (small wire size, > 2 MB decompressed)
        bomb = gzip.compress(b"0" * (2 * 1024 * 1024 + 1024))
        r_gzip = await client.post(
            "/v1/metrics",
            content=bomb,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Content-Encoding": "gzip",
            },
        )
        assert r_gzip.status_code == 413


@pytest.mark.asyncio
async def test_ingest_per_ip_rate_limiting_returns_429() -> None:
    token = "mt_live_rate_limit_token"
    app.state.key_cache = _FakeKeyCache(token)
    app.state.ingest_worker = _FakeWorker()
    app.state.ingest_rate_limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=60.0)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "X-Forwarded-For": "10.0.0.42",
        }
        assert (await client.post("/v1/logs", content=b"{}", headers=headers)).status_code == 200
        assert (await client.post("/v1/metrics", content=b"{}", headers=headers)).status_code == 200

        blocked = await client.post("/v1/logs", content=b"{}", headers=headers)
        assert blocked.status_code == 429
        assert blocked.headers.get("retry-after") == "60"


@pytest.mark.asyncio
async def test_healthz_returns_200_when_db_ok_and_503_when_unreachable() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        app.state.pool = _FakePool(should_fail=False)
        r_ok = await client.get("/healthz")
        assert r_ok.status_code == 200
        assert r_ok.json()["status"] == "ok"

        app.state.pool = _FakePool(should_fail=True)
        r_fail = await client.get("/healthz")
        assert r_fail.status_code == 503
        assert r_fail.json()["status"] == "unhealthy"
