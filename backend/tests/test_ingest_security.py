from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from starlette.requests import Request

from metis.config import settings
from metis.db import safe_key_prefix
from metis.ingest.router import _client_ip
from metis.ingest.worker import IngestWorker
from metis.main import _resolve_spa_file
from metis.models import ActivityMetric, ApiEvent


def _make_request(peer_host: str | None, xff: str | None = None) -> Request:
    headers: list[tuple[bytes, bytes]] = []
    if xff is not None:
        headers.append((b"x-forwarded-for", xff.encode("latin-1")))
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/v1/logs",
        "headers": headers,
        "client": (peer_host, 12345) if peer_host is not None else None,
    }
    return Request(scope)


def test_resolve_spa_file_blocks_path_traversal_and_symlinks(tmp_path: Path) -> None:
    static_dir = tmp_path / "dist"
    static_dir.mkdir()
    index_html = static_dir / "index.html"
    index_html.write_text("<html>index</html>")
    app_js = static_dir / "app.js"
    app_js.write_text("console.log('ok');")
    sub_dir = static_dir / "sub"
    sub_dir.mkdir()
    nested_js = sub_dir / "nested.js"
    nested_js.write_text("console.log('nested');")

    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    outside_nested = outside_dir / "secret.txt"
    outside_nested.write_text("TOP_SECRET_NESTED")
    outside_secret = tmp_path / "secret.txt"
    outside_secret.write_text("TOP_SECRET")
    symlink_escape = static_dir / "leak.txt"
    symlink_escape.symlink_to(outside_secret)
    symlink_dir_escape = static_dir / "escaped_dir"
    symlink_dir_escape.symlink_to(outside_dir)

    # Normal static asset (root and nested) is served
    assert _resolve_spa_file(static_dir, "app.js") == app_js.resolve()
    assert _resolve_spa_file(static_dir, "sub/nested.js") == nested_js.resolve()
    # SPA client route, empty path, and directories fall back to index.html
    assert _resolve_spa_file(static_dir, "") == index_html.resolve()
    assert _resolve_spa_file(static_dir, "sub") == index_html.resolve()
    assert _resolve_spa_file(static_dir, "settings/keys") == index_html.resolve()
    # Parent directory traversal falls back to index.html
    assert _resolve_spa_file(static_dir, "../secret.txt") == index_html.resolve()
    assert _resolve_spa_file(static_dir, "assets/../../secret.txt") == index_html.resolve()
    # Trailing slashes, backslashes, and null bytes fall back to index.html
    assert _resolve_spa_file(static_dir, "app.js/") == index_html.resolve()
    assert _resolve_spa_file(static_dir, "sub\\nested.js") == index_html.resolve()
    assert _resolve_spa_file(static_dir, "app.js\x00") == index_html.resolve()
    # Absolute path traversal falls back to index.html
    assert _resolve_spa_file(static_dir, str(outside_secret)) == index_html.resolve()
    # Symlinks (file and directory) pointing outside static_dir fall back to index.html
    assert _resolve_spa_file(static_dir, "leak.txt") == index_html.resolve()
    assert _resolve_spa_file(static_dir, "escaped_dir/secret.txt") == index_html.resolve()


def test_safe_key_prefix_masks_short_initial_ingest_keys() -> None:
    long_key = "mt_live_1234567890abcdef12345678"
    assert safe_key_prefix(long_key) == long_key[:14]

    short_12 = "secret123456"
    assert safe_key_prefix(short_12) == "secr"
    assert safe_key_prefix(short_12) != short_12

    short_23 = "a" * 23
    assert len(safe_key_prefix(short_23)) == 6

    short_3 = "abc"
    assert safe_key_prefix(short_3) == "a"

    short_2 = "ab"
    assert safe_key_prefix(short_2) == "a"


def test_client_ip_enforces_trusted_proxy_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    private_peer = _make_request("10.0.0.5", "1.2.3.4")
    assert _client_ip(private_peer) == "10.0.0.5"
    monkeypatch.setattr(settings, "trusted_proxy_cidrs", "10.0.0.0/24,127.0.0.1/32")
    assert _client_ip(_make_request("93.184.216.34", "1.2.3.4")) == "93.184.216.34"
    assert _client_ip(_make_request("10.0.0.5", "1.2.3.4, 8.8.4.4")) == "8.8.4.4"
    assert _client_ip(_make_request("127.0.0.1", "1.1.1.1, 10.0.0.2")) == "1.1.1.1"
    assert _client_ip(_make_request("10.0.0.5", "1.2.3.4, 10.1.0.1")) == "10.1.0.1"
    assert _client_ip(_make_request("127.0.0.1", "1.2.3.4, junk")) == "127.0.0.1"
    assert _client_ip(_make_request("172.17.0.1", "junk, nope")) == "172.17.0.1"
    assert _client_ip(_make_request("::ffff:93.184.216.34", "8.8.8.8")) == "93.184.216.34"
    assert _client_ip(_make_request("::ffff:127.0.0.1", "::ffff:8.8.8.8")) == "8.8.8.8"
    assert _client_ip(_make_request("127.0.0.1")) == "127.0.0.1"
    assert _client_ip(_make_request(None)) == "unknown"


class _FakeConn:
    def __init__(self) -> None:
        self.batch_calls: list[tuple[str, list[tuple]]] = []
        self.copy_calls: list[tuple[str, list[tuple]]] = []
        self.pricing_fetched = 0

    @asynccontextmanager
    async def transaction(self):
        yield

    async def execute(self, query: str, *args):
        if "pg_advisory_xact_lock" not in query:
            self.batch_calls.append((query, list(zip(*args, strict=True))))

    async def fetch(self, query: str, *args):
        if "WHERE NOT EXISTS" in query and "FROM seats" in query:
            return [{"org_id": org_id, "user_identifier": uid} for org_id, uid in zip(*args, strict=True)]
        if "INSERT INTO seats" in query:
            self.batch_calls.append((query, list(zip(*args, strict=True))))
            return [{"org_id": org_id, "user_identifier": uid} for org_id, uid in zip(*args[:2], strict=True)]
        if "FROM model_pricing" in query:
            self.pricing_fetched += 1
            return [
                {
                    "org_id": args[0][0], "agent_type": args[1][0], "model": args[2][0],
                    "billing_mode": "per_token",
                    "input_per_1m": Decimal("3.0"),
                    "output_per_1m": Decimal("15.0"),
                    "cache_write_per_1m": Decimal("3.75"),
                    "cache_read_per_1m": Decimal("0.30"),
                }
            ]
        return []

    async def copy_records_to_table(self, table_name: str, *, records, columns):
        self.copy_calls.append((table_name, list(records)))

class _FakePool:
    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn

    @asynccontextmanager
    async def acquire(self):
        yield self._conn


@pytest.mark.asyncio
async def test_ingest_worker_batched_pricing_sorted_upserts_and_clamping() -> None:
    conn = _FakeConn()
    pool = _FakePool(conn)
    worker = IngestWorker(pool)  # type: ignore[arg-type]

    org_b = UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
    org_a = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
    now = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)

    batch = [
        # Unsorted seats/orgs and missing cost_usd (should trigger lazy pricing refresh)
        ApiEvent(
            org_id=org_b,
            occurred_at=now,
            session_id="s1",
            user_identifier="zoe@acme.dev",
            account_uuid=None,
            team_name="Core",
            agent_type="claude_code",
            client_surface="cli",
            client_version=None,
            model="claude-sonnet-4",
            event_type="api_request",
            input_tokens=1_000_000,
            output_tokens=0,
            cache_read_tokens=0,
            cache_creation_tokens=0,
            cost_usd=None,
            duration_ms=100,
        ),
        ApiEvent(
            org_id=org_a,
            occurred_at=now,
            session_id="s2",
            user_identifier="alice@acme.dev",
            account_uuid=None,
            team_name="Core",
            agent_type="claude_code",
            client_surface="cli",
            client_version=None,
            model="claude-sonnet-4",
            event_type="api_request",
            input_tokens=100,
            output_tokens=50,
            cache_read_tokens=0,
            cache_creation_tokens=0,
            cost_usd=Decimal("999999.000000"),
            duration_ms=100,
        ),
        ApiEvent(
            org_id=org_a,
            occurred_at=now,
            session_id="s3",
            user_identifier="alice@acme.dev",
            account_uuid=None,
            team_name="Core",
            agent_type="claude_code",
            client_surface="cli",
            client_version=None,
            model="claude-sonnet-4",
            event_type="api_request",
            input_tokens=100,
            output_tokens=50,
            cache_read_tokens=0,
            cache_creation_tokens=0,
            cost_usd=Decimal("999999.000000"),
            duration_ms=100,
        ),
        ActivityMetric(
            org_id=org_a,
            occurred_at=now,
            session_id="s2",
            user_identifier="alice@acme.dev",
            account_uuid=None,
            team_name="Core",
            agent_type="claude_code",
            client_surface="cli",
            metric_name="sessions",
            value=3_000_000_000.0,
        ),
        ActivityMetric(
            org_id=org_a,
            occurred_at=now,
            session_id="s2",
            user_identifier="alice@acme.dev",
            account_uuid=None,
            team_name="Core",
            agent_type="claude_code",
            client_surface="cli",
            metric_name="active_time_sec",
            value=float("inf"),
        ),
    ]

    await worker.flush_batch(batch)

    # 1. Pricing rules loaded once per batch and estimated cost for zoe@acme.dev
    assert conn.pricing_fetched == 1
    api_table, api_rows = conn.copy_calls[0]
    assert api_table == "api_events"
    zoe_row = next(r for r in api_rows if r[3] == "zoe@acme.dev")
    assert zoe_row[14] == Decimal("3.000000")
    assert zoe_row[19] == "estimated"

    # 2. Seat upsert records are deterministically sorted by (org_id, user_identifier)
    seat_records = next(recs for q, recs in conn.batch_calls if "INSERT INTO seats" in q)
    seat_keys = [(r[0], r[1]) for r in seat_records]
    assert seat_keys == sorted(seat_keys)

    # 3. Daily stats records are deterministically sorted and numerically guarded
    daily_records = next(
        recs for q, recs in conn.batch_calls if "INSERT INTO daily_user_stats" in q
    )
    daily_keys = [(r[0], r[1], r[2], r[4], r[5], r[6]) for r in daily_records]
    assert daily_keys == sorted(daily_keys)

    alice_api_daily = next(r for r in daily_records if r[2] == "alice@acme.dev" and r[5] == "claude-sonnet-4")
    assert alice_api_daily[14] < Decimal("999999.999999")

    alice_metric_daily = next(r for r in daily_records if r[2] == "alice@acme.dev" and r[5] == "")
    assert alice_metric_daily[9] == 2_147_483_647
    assert alice_metric_daily[15] == 0.0


@pytest.mark.asyncio
async def test_agent_config_enforces_rate_limit_once() -> None:
    import httpx
    from fastapi import FastAPI

    from metis.auth import ResolvedKey
    from metis.ingest.router import SlidingWindowRateLimiter
    from metis.ingest.router import router as ingest_router

    org_id = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")

    class _CfgConn:
        async def fetchrow(self, query: str, *args):
            return {"enabled_agents": ["claude_code"], "privacy_mode": "privacy_first"}

        @asynccontextmanager
        async def transaction(self):
            yield

        async def execute(self, query: str, *args):
            return "SET"

    class _CfgPool:
        @asynccontextmanager
        async def acquire(self):
            yield _CfgConn()

    class _KeyCache:
        async def resolve(self, raw_token: str) -> ResolvedKey | None:
            if raw_token == "mt_live_rate_limit_check":
                return ResolvedKey(
                    key_id=UUID("11111111-1111-1111-1111-111111111111"),
                    org_id=org_id,
                    default_team="Core",
                    expires_at=9e9,
                )
            return None

    app = FastAPI()
    app.include_router(ingest_router)
    app.state.pool = _CfgPool()
    app.state.key_cache = _KeyCache()
    app.state.ingest_rate_limiter = SlidingWindowRateLimiter(1)

    headers = {"Authorization": "Bearer mt_live_rate_limit_check"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        first = await client.get("/v1/agent-config", headers=headers)
        assert first.status_code == 200
        assert first.json()["enabled_agents"] == ["claude_code"]

        second = await client.get("/v1/agent-config", headers=headers)
        assert second.status_code == 429
