from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from starlette.requests import Request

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

    outside_secret = tmp_path / "secret.txt"
    outside_secret.write_text("TOP_SECRET")
    symlink_escape = static_dir / "leak.txt"
    symlink_escape.symlink_to(outside_secret)

    # Normal static asset is served
    assert _resolve_spa_file(static_dir, "app.js") == app_js.resolve()
    # SPA client route falls back to index.html
    assert _resolve_spa_file(static_dir, "settings/keys") == index_html.resolve()
    # Parent directory traversal falls back to index.html
    assert _resolve_spa_file(static_dir, "../secret.txt") == index_html.resolve()
    assert _resolve_spa_file(static_dir, "assets/../../secret.txt") == index_html.resolve()
    # Absolute path traversal falls back to index.html
    assert _resolve_spa_file(static_dir, str(outside_secret)) == index_html.resolve()
    # Symlink pointing outside static_dir falls back to index.html
    assert _resolve_spa_file(static_dir, "leak.txt") == index_html.resolve()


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


def test_client_ip_enforces_trusted_proxy_rules() -> None:
    # External client cannot spoof X-Forwarded-For
    req_ext = _make_request("93.184.216.34", "1.2.3.4")
    assert _client_ip(req_ext) == "93.184.216.34"

    # Trusted private proxy: uses rightmost non-private hop (prevents leftmost spoof)
    req_priv = _make_request("10.0.0.5", "1.2.3.4, 8.8.4.4")
    assert _client_ip(req_priv) == "8.8.4.4"

    # Trusted loopback proxy with private hop at end: picks rightmost public hop
    req_chain = _make_request("127.0.0.1", "1.1.1.1, 10.1.2.3")
    assert _client_ip(req_chain) == "1.1.1.1"

    # Trusted proxy with only private hops: uses rightmost valid hop (not attacker-controlled leftmost)
    req_internal = _make_request("172.17.0.1", "10.0.0.42, 10.0.0.1")
    assert _client_ip(req_internal) == "10.0.0.1"

    # Trusted proxy with malformed leftmost token and private hop: ignores garbage token
    req_garbage = _make_request("172.17.0.1", "random-token-123, 10.0.0.50")
    assert _client_ip(req_garbage) == "10.0.0.50"

    # Trusted proxy with only malformed XFF tokens: falls back to peer address
    req_only_garbage = _make_request("172.17.0.1", "not-an-ip")
    assert _client_ip(req_only_garbage) == "172.17.0.1"

    # IPv4-mapped IPv6 public client on dual-stack socket must NOT be treated as trusted proxy
    req_v4mapped_public = _make_request("::ffff:93.184.216.34", "1.2.3.4")
    assert _client_ip(req_v4mapped_public) == "93.184.216.34"

    # Trusted proxy with IPv4-mapped IPv6 public client in XFF unwraps to public IPv4
    req_v4mapped_xff = _make_request("127.0.0.1", "::ffff:8.8.8.8, 10.0.0.1")
    assert _client_ip(req_v4mapped_xff) == "8.8.8.8"

    # Trusted proxy with no XFF header: uses peer address
    req_no_xff = _make_request("127.0.0.1")
    assert _client_ip(req_no_xff) == "127.0.0.1"

    # Missing client info
    req_none = _make_request(None, "1.2.3.4")
    assert _client_ip(req_none) == "unknown"


class _FakeConn:
    def __init__(self) -> None:
        self.executemany_calls: list[tuple[str, list[tuple]]] = []
        self.copy_calls: list[tuple[str, list[tuple]]] = []
        self.pricing_fetched = 0

    @asynccontextmanager
    async def transaction(self):
        yield

    async def fetch(self, query: str, *args):
        if "FROM model_pricing" in query:
            self.pricing_fetched += 1
            return [
                {
                    "model_pattern": "claude-sonnet%",
                    "input_per_1m": Decimal("3.0"),
                    "output_per_1m": Decimal("15.0"),
                    "cache_write_per_1m": Decimal("3.75"),
                    "cache_read_per_1m": Decimal("0.30"),
                }
            ]
        return []

    async def copy_records_to_table(self, table_name: str, *, records, columns):
        self.copy_calls.append((table_name, list(records)))

    async def executemany(self, query: str, records):
        self.executemany_calls.append((query, list(records)))


class _FakePool:
    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn

    @asynccontextmanager
    async def acquire(self):
        yield self._conn


@pytest.mark.asyncio
async def test_ingest_worker_lazy_pricing_sorted_upserts_and_clamping() -> None:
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

    # 1. Lazy pricing cache loaded once and estimated cost for zoe@acme.dev
    assert conn.pricing_fetched == 1
    api_table, api_rows = conn.copy_calls[0]
    assert api_table == "api_events"
    zoe_row = next(r for r in api_rows if r[3] == "zoe@acme.dev")
    assert zoe_row[14] == Decimal("3.000000")
    assert zoe_row[19] == "estimated"

    # 2. Seat upsert records are deterministically sorted by (org_id, user_identifier)
    seat_records = next(recs for q, recs in conn.executemany_calls if "INSERT INTO seats" in q)
    seat_keys = [(r[0], r[1]) for r in seat_records]
    assert seat_keys == sorted(seat_keys)

    # 3. Daily stats records are deterministically sorted and numerically guarded
    daily_records = next(
        recs for q, recs in conn.executemany_calls if "INSERT INTO daily_user_stats" in q
    )
    daily_keys = [(r[0], r[1], r[2], r[4], r[5], r[6]) for r in daily_records]
    assert daily_keys == sorted(daily_keys)

    alice_api_daily = next(r for r in daily_records if r[2] == "alice@acme.dev" and r[5] == "claude-sonnet-4")
    assert alice_api_daily[14] < Decimal("999999.999999")

    alice_metric_daily = next(r for r in daily_records if r[2] == "alice@acme.dev" and r[5] == "")
    assert alice_metric_daily[9] == 2_147_483_647
    assert alice_metric_daily[15] == 0.0
