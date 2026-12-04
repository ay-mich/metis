from __future__ import annotations

import asyncio
import gzip
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from asyncpg import UndefinedTableError
from fastapi import FastAPI

from metis.auth import IngestKeyCache, IngestKeyLookupBusy, ResolvedKey
from metis.config import settings
from metis.db import get_default_org_id, hash_api_key
from metis.ingest.otlp import (
    InvalidEventTimestampError,
    InvalidGzipPayloadError,
    PayloadTooLargeError,
    UnsupportedContentEncodingError,
    decompress_body,
    parse_otlp_logs,
    parse_otlp_logs_with_observations,
)
from metis.ingest.router import SlidingWindowRateLimiter, _parse_payload, router
from metis.ingest.stream import (
    _event_signature,
    _verify_record,
    deserialize_item,
    serialize_item,
)
from metis.ingest.worker import IngestWorker
from metis.models import ApiEvent, SeatPing
from metis.platform_telemetry import sanitize_client_network, sanitize_user_agent


def _otlp_log(*attributes: tuple[str, str], timestamp: datetime | None = None):
    values = [("event.name", "claude_code.api_request"), *attributes]
    return {
        "timeUnixNano": str(int((timestamp or datetime.now(UTC)).timestamp()) * 1_000_000_000),
        "attributes": [{"key": key, "value": {"stringValue": val}} for key, val in values],
    }


def _otlp_logs(*records: dict) -> bytes:
    return json.dumps({"resourceLogs": [{"scopeLogs": [{"logRecords": records}]}]}).encode()


def test_rate_limiter_denies_beyond_bucket_capacity_and_reclaims_expired_buckets(monkeypatch):
    clock = SimpleNamespace(value=0.0)
    monkeypatch.setattr("metis.ingest.router.time", SimpleNamespace(monotonic=lambda: clock.value))
    limit = SlidingWindowRateLimiter(max_requests=1, window_seconds=5, max_buckets=2)
    assert limit.allow("first")
    assert limit.allow("second")
    assert not limit.allow("third")
    assert not limit.allow("first")
    clock.value = 5.0
    assert limit.allow("third")
    assert len(limit._buckets) == 1


async def test_unexpired_key_cache_has_bounded_revocation_window_per_replica(monkeypatch):
    clock = SimpleNamespace(value=0.0)
    monkeypatch.setattr("metis.auth.time", SimpleNamespace(monotonic=lambda: clock.value))
    key_id, org_id = uuid4(), uuid4()
    row = {
        "id": key_id,
        "org_id": org_id,
        "default_team": None,
        "remaining_seconds": 3.0,
    }

    class _Pool:
        @asynccontextmanager
        async def acquire(self):
            yield self

        async def fetchrow(self, query, _key_hash):
            assert "expires_at > statement_timestamp()" in query
            return row

    replica_a, replica_b = IngestKeyCache(_Pool()), IngestKeyCache(_Pool())
    assert await replica_a.resolve("synthetic-key") == ResolvedKey(key_id, org_id, None, 3.0)
    assert await replica_b.resolve("synthetic-key") is not None
    row = None
    replica_a.invalidate()
    assert await replica_a.resolve("synthetic-key") is None
    assert await replica_b.resolve("synthetic-key") is not None
    clock.value = 3.0
    assert await replica_b.resolve("synthetic-key") is None


async def test_full_capture_permission_is_refreshed_across_replicas():
    row = {
        "id": uuid4(), "org_id": uuid4(), "default_team": None, "remaining_seconds": 60,
        "privacy_mode": "full_capture", "capture_generation": 1,
    }

    class Pool:
        @asynccontextmanager
        async def acquire(self):
            yield self

        async def fetchrow(self, _query, _key_hash):
            return row

    cache = IngestKeyCache(Pool(), ttl_seconds=60)
    before = await cache.resolve("synthetic-key")
    assert before is not None and before.privacy_mode == "full_capture" and before.capture_generation == 1
    row.update(privacy_mode="privacy_first", capture_generation=2)
    after = await cache.resolve("synthetic-key")
    assert after is not None and after.privacy_mode == "privacy_first" and after.capture_generation == 2


def test_otlp_ignores_credential_material_in_approved_fields() -> None:
    data = _otlp_logs(
        _otlp_log(
            ("session.id", "Bearer synthetic_header"),
            ("model", "private content with spaces"),
            ("user.email", "dev@example.test"),
            ("team.name", "Platform"),
        ),
    )
    [item] = parse_otlp_logs(data, "application/json", uuid4())
    assert isinstance(item, ApiEvent)
    assert item.user_identifier == "dev@example.test"
    assert item.team_name == "Platform"
    assert item.session_id == item.model == "unknown"


def test_otlp_bounds_events_and_rejects_time_skew(monkeypatch) -> None:
    monkeypatch.setattr(settings, "ingest_max_events_per_request", 3)
    org_id, key_id = uuid4(), uuid4()
    resolved = ResolvedKey(key_id, org_id, "Scoped Team", 0.0)
    with pytest.raises(PayloadTooLargeError, match="maximum number"):
        parse_otlp_logs(_otlp_logs(_otlp_log(), _otlp_log()), "application/json", org_id)
    future = datetime.now(UTC) + timedelta(days=30)
    past = datetime.now(UTC) - timedelta(days=300)
    for timestamp in (past, future):
        data = _otlp_logs(_otlp_log(timestamp=timestamp))
        with pytest.raises(ValueError, match="timestamp"):
            _parse_payload(parse_otlp_logs, data, "application/json", None, 20_000, resolved)

    monkeypatch.setattr(settings, "ingest_lock_key_team", True)
    data = _otlp_logs(_otlp_log(("team.name", "Unverified Team")))
    [item] = _parse_payload(parse_otlp_logs, data, "application/json", None, 20_000, resolved)
    assert item.team_name == "Scoped Team"


def test_gzip_requires_one_complete_member() -> None:
    encoded = gzip.compress(b"{}")
    assert decompress_body(encoded, "gzip") == b"{}"
    with pytest.raises(ValueError, match="Incomplete or trailing"):
        decompress_body(encoded[:-1], "gzip")
    with pytest.raises(ValueError, match="Incomplete or trailing"):
        decompress_body(encoded + encoded, "gzip")
    with pytest.raises(ValueError, match="Unsupported"):
        decompress_body(encoded, "gzip, br")


def test_signed_records_bind_payload_and_org_and_support_rotation(monkeypatch) -> None:
    active, previous = "test-active-signing-phrase", "test-previous-signing-phrase"
    monkeypatch.setattr(settings, "metis_stream_signing_secret", active)
    monkeypatch.setattr(settings, "metis_stream_previous_signing_secret", previous)
    org_id = uuid4()
    item = SeatPing(org_id, datetime.now(UTC), "dev@example.test", None, "Core")
    payload = serialize_item(item)
    header = "x-metis-event-signature"
    record = SimpleNamespace(value=payload, key=str(org_id).encode(), headers=[])
    with pytest.raises(ValueError, match="authentication"):
        _verify_record(record)
    for accepted in (active, previous):
        record.headers = [(header, _event_signature(accepted, payload))]
        assert _verify_record(record) == [item]
    record.key = str(uuid4()).encode()
    with pytest.raises(ValueError, match="routing"):
        _verify_record(record)
    record.value = payload + b" "
    with pytest.raises(ValueError, match="authentication"):
        _verify_record(record)


def test_auth_telemetry_discards_full_ip_and_caller_user_agent() -> None:
    assert sanitize_client_network("198.51.100.45") == "198.51.100.0/24"
    assert sanitize_client_network("198.51.100.0/24") == "198.51.100.0/24"
    assert sanitize_client_network("::ffff:198.51.100.45") == "198.51.100.0/24"
    assert sanitize_client_network("2001:db8:abc:1234::45") == "2001:db8:abc:1200::/56"
    assert sanitize_client_network("arbitrary unvalidated text") == "unknown"
    assert sanitize_user_agent("Mozilla Chrome/140 Safari/537 secret") == "Chrome"
    assert sanitize_user_agent("Chrome") == "Chrome"
    assert sanitize_user_agent("arbitrary unvalidated text") == "Other"


async def test_worker_attributes_mixed_flush_metrics_to_each_org(monkeypatch) -> None:
    class _Pool:
        @asynccontextmanager
        async def acquire(self):
            yield self

        @asynccontextmanager
        async def transaction(self):
            yield

    samples = []

    def record(**sample):
        samples.append(sample)

    worker = IngestWorker(_Pool(), telemetry=SimpleNamespace(record_pipeline=record))

    async def write_batch(_connection, _items):
        return None

    monkeypatch.setattr(worker, "_write_batch", write_batch)
    first, second = uuid4(), uuid4()
    await worker.flush_batch(
        [SeatPing(org, datetime.now(UTC), "dev@example.test", None, "Core")
         for org in (first, second, first)]
    )
    assert {sample["org_id"]: sample["messages_consumed"] for sample in samples} == {
        first: 2,
        second: 1,
    }


async def test_ingest_key_cache_negatively_caches_invalid_tokens(monkeypatch) -> None:
    clock = SimpleNamespace(value=0.0)
    monkeypatch.setattr("metis.auth.time", SimpleNamespace(monotonic=lambda: clock.value))
    queries = 0

    class _Pool:
        @asynccontextmanager
        async def acquire(self):
            yield self

        async def fetchrow(self, _query, _key_hash):
            nonlocal queries
            queries += 1

    cache = IngestKeyCache(_Pool(), ttl_seconds=10.0)
    assert await cache.resolve("invalid-token") is None
    assert await cache.resolve("invalid-token") is None
    assert queries == 1
    clock.value = 5.0
    assert await cache.resolve("invalid-token") is None
    assert queries == 2


async def test_otlp_rejects_extra_database_lookups_while_serving_cached_results() -> None:
    active = 0
    slots_full = asyncio.Event()
    release_queries = asyncio.Event()
    blocked_keys = [f"synthetic-lookup-{index}" for index in range(4)]
    blocked_hashes = {hash_api_key(key) for key in blocked_keys}
    known_hash = hash_api_key("known-fixture")
    row = {"id": uuid4(), "org_id": uuid4(), "default_team": None, "remaining_seconds": None}
    queries = []

    class _Pool:
        @asynccontextmanager
        async def acquire(self):
            yield self

        async def fetchrow(self, _query, key_hash):
            nonlocal active
            queries.append(key_hash)
            if key_hash in blocked_hashes:
                active += 1
                if active == len(blocked_keys):
                    slots_full.set()
                await release_queries.wait()
                active -= 1
            return row if key_hash == known_hash else None

    cache = IngestKeyCache(_Pool(), ttl_seconds=60)
    assert await cache.resolve("known-fixture") is not None
    assert await cache.resolve("negative-fixture") is None
    app = FastAPI()
    app.include_router(router)
    app.state.key_cache = cache
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        async with asyncio.TaskGroup() as tasks:
            for key in blocked_keys:
                tasks.create_task(cache.resolve(key))
            try:
                await asyncio.wait_for(slots_full.wait(), timeout=1)
                response = await client.post("/v1/logs", headers={"X-Metis-Key": "extra-fixture"})
                assert response.status_code == 503
                assert response.headers["Retry-After"] == "5"
                assert await cache.resolve("known-fixture") is not None
                assert await cache.resolve("negative-fixture") is None
                assert len(queries) == 6
            finally:
                release_queries.set()

        response = await client.post("/v1/logs", headers={"X-Metis-Key": "extra-fixture"})
        assert response.status_code == 401
        assert len(queries) == 7


def test_ingest_lock_key_team_locks_unscoped_keys_to_unassigned(monkeypatch) -> None:
    monkeypatch.setattr(settings, "ingest_lock_key_team", True)
    org_id, key_id = uuid4(), uuid4()
    unscoped = ResolvedKey(key_id, org_id, None, 0.0)
    data = _otlp_logs(_otlp_log(("team.name", "Spoofed Team")))
    [item] = _parse_payload(parse_otlp_logs, data, "application/json", None, 20_000, unscoped)
    assert item.team_name == "Unassigned"


def test_otlp_status_code_and_output_token_sum_align_with_stream_bounds() -> None:
    org_id = uuid4()
    max_i32 = 2_147_483_647
    codex_log = {
        "timeUnixNano": str(int(datetime.now(UTC).timestamp()) * 1_000_000_000),
        "attributes": [
            {"key": "event.name", "value": {"stringValue": "codex.sse_event"}},
            {"key": "event.kind", "value": {"stringValue": "response.completed"}},
            {"key": "output_token_count", "value": {"intValue": str(max_i32)}},
            {"key": "reasoning_token_count", "value": {"intValue": str(max_i32)}},
            {"key": "http.response.status_code", "value": {"intValue": "0"}},
        ],
    }
    [item] = parse_otlp_logs(_otlp_logs(codex_log), "application/json", org_id)
    assert isinstance(item, ApiEvent)
    assert item.output_tokens == max_i32
    assert item.status_code is None
    roundtripped = deserialize_item(serialize_item(item))
    assert roundtripped.output_tokens == max_i32
    assert roundtripped.status_code is None


async def test_otlp_edge_rejections_record_specific_privacy_safe_error_types() -> None:
    org_id, key_id = uuid4(), uuid4()
    resolved = ResolvedKey(key_id, org_id, None, 0.0)
    recorded_dlq: list[dict] = []

    class _FakeCache:
        async def resolve(self, _token: str) -> ResolvedKey:
            return resolved

    class _FakeTelemetry:
        def record_pipeline(self, **_kwargs) -> None:
            pass

        def record_dlq_event(self, **kwargs) -> None:
            recorded_dlq.append(kwargs)

    class _FakeWorker:
        uses_stream = False

        def record_key_usage(self, _event) -> None:
            pass

        async def publish_edge_dlq(self, **_kwargs) -> bool:
            return False

    app = FastAPI()
    app.include_router(router)
    app.state.key_cache = _FakeCache()
    app.state.platform_telemetry = _FakeTelemetry()
    app.state.ingest_worker = _FakeWorker()

    secret_canary = "CANARY_PROMPT_TEXT_MUST_NOT_LEAK"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        # 1. Unsupported Content-Encoding
        r1 = await client.post(
            "/v1/logs",
            content=b'{"prompt":"' + secret_canary.encode() + b'"}',
            headers={"X-Metis-Key": "k", "Content-Type": "application/json", "Content-Encoding": "br"},
        )
        assert r1.status_code == 400

        # 2. Invalid/corrupt gzip payload
        r2 = await client.post(
            "/v1/metrics",
            content=b"not-valid-gzip-" + secret_canary.encode(),
            headers={"X-Metis-Key": "k", "Content-Type": "application/json", "Content-Encoding": "gzip"},
        )
        assert r2.status_code == 400

        # 3. Out-of-window timestamp
        stale_ts = datetime.now(UTC) - timedelta(days=300)
        stale_payload = _otlp_logs(_otlp_log(("prompt", secret_canary), timestamp=stale_ts))
        r3 = await client.post(
            "/v1/logs",
            content=stale_payload,
            headers={"X-Metis-Key": "k", "Content-Type": "application/json"},
        )
        assert r3.status_code == 400

    assert [e["error_type"] for e in recorded_dlq] == [
        UnsupportedContentEncodingError.__name__,
        InvalidGzipPayloadError.__name__,
        InvalidEventTimestampError.__name__,
    ]
    assert [e["source_topic"] for e in recorded_dlq] == ["otlp.logs", "otlp.metrics", "otlp.logs"]
    for entry in recorded_dlq:
        assert entry["payload_omitted"] is True
        assert secret_canary not in repr(entry)


async def test_mixed_valid_and_invalid_timestamps_publish_siblings_with_partial_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valid siblings in logs, metrics, and traces survive partial invalid-timestamp rejections."""
    monkeypatch.setattr(settings, "ingest_backend", "redpanda")
    org_id = uuid4()
    resolved = ResolvedKey(
        key_id=uuid4(),
        org_id=org_id,
        default_team="Core",
        expires_at=None,
        privacy_mode="full_capture",
    )
    recorded_dlq: list[dict] = []
    published_batches: list[list] = []

    class _FakeCache:
        async def resolve(self, _token: str) -> ResolvedKey:
            return resolved

    class _FakeTelemetry:
        def record_pipeline(self, **_kwargs) -> None:
            pass

        def record_dlq_event(self, **kwargs) -> None:
            recorded_dlq.append(kwargs)

    class _FakeWorker:
        uses_stream = False

        def record_key_usage(self, _event) -> None:
            pass

        def record_schema_observations(self, _obs) -> None:
            pass

        async def publish_edge_dlq(self, **_kwargs) -> bool:
            return False

        async def publish_many(self, items: list, *, encoded_items: list[bytes] | None = None) -> bool:
            assert encoded_items is not None and len(encoded_items) == len(items)
            published_batches.append(list(items))
            return True

    app = FastAPI()
    app.include_router(router)
    app.state.key_cache = _FakeCache()
    app.state.platform_telemetry = _FakeTelemetry()
    app.state.ingest_worker = _FakeWorker()

    now = datetime.now(UTC)
    stale = now - timedelta(days=300)
    now_ns = str(int(now.timestamp()) * 1_000_000_000)
    stale_ns = str(int(stale.timestamp()) * 1_000_000_000)

    mixed_logs = {
        "resourceLogs": [
            {
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "claude-code"}}]},
                "scopeLogs": [
                    {
                        "logRecords": [
                            _otlp_log(
                                ("user.email", "valid@acme.dev"),
                                ("model", "claude-sonnet-4-6"),
                                timestamp=now,
                            ),
                            _otlp_log(
                                ("user.email", "stale@acme.dev"),
                                ("prompt", "SECRET_PROMPT_DO_NOT_LEAK"),
                                timestamp=stale,
                            ),
                        ]
                    }
                ],
            }
        ]
    }
    mixed_metrics = {
        "resourceMetrics": [
            {
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "claude-code"}}]},
                "scopeMetrics": [
                    {
                        "metrics": [
                            {
                                "name": "claude_code.session.count",
                                "sum": {
                                    "aggregationTemporality": 1,
                                    "isMonotonic": True,
                                    "dataPoints": [
                                        {
                                            "timeUnixNano": now_ns,
                                            "asInt": "1",
                                            "attributes": [{"key": "user.email", "value": {"stringValue": "valid@acme.dev"}}],
                                        },
                                        {
                                            "timeUnixNano": stale_ns,
                                            "asInt": "1",
                                            "attributes": [{"key": "user.email", "value": {"stringValue": "stale@acme.dev"}}],
                                        },
                                    ],
                                },
                            }
                        ]
                    }
                ],
            }
        ]
    }
    mixed_traces = {
        "resourceSpans": [
            {
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "codex"}}]},
                "scopeSpans": [
                    {
                        "spans": [
                            {
                                "traceId": "01" * 16,
                                "spanId": "02" * 8,
                                "name": "chat",
                                "startTimeUnixNano": now_ns,
                                "endTimeUnixNano": now_ns,
                                "attributes": [
                                    {"key": "gen_ai.operation.name", "value": {"stringValue": "chat"}},
                                    {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "25"}},
                                    {"key": "user.email", "value": {"stringValue": "valid@acme.dev"}},
                                ],
                            },
                            {
                                "traceId": "03" * 16,
                                "spanId": "04" * 8,
                                "name": "chat",
                                "startTimeUnixNano": stale_ns,
                                "endTimeUnixNano": stale_ns,
                                "attributes": [
                                    {"key": "gen_ai.operation.name", "value": {"stringValue": "chat"}},
                                    {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "99"}},
                                    {"key": "user.email", "value": {"stringValue": "stale@acme.dev"}},
                                ],
                            },
                        ]
                    }
                ],
            }
        ]
    }

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        r_logs = await client.post(
            "/v1/logs",
            json=mixed_logs,
            headers={"X-Metis-Key": "k", "Content-Type": "application/json"},
        )
        assert r_logs.status_code == 200
        assert r_logs.json()["partialSuccess"]["rejectedLogRecords"] == "1"

        r_metrics = await client.post(
            "/v1/metrics",
            json=mixed_metrics,
            headers={"X-Metis-Key": "k", "Content-Type": "application/json"},
        )
        assert r_metrics.status_code == 200
        assert r_metrics.json()["partialSuccess"]["rejectedDataPoints"] == "1"

        r_traces = await client.post(
            "/v1/traces",
            json=mixed_traces,
            headers={"X-Metis-Key": "k", "Content-Type": "application/json"},
        )
        assert r_traces.status_code == 200
        assert r_traces.json()["partialSuccess"]["rejectedSpans"] == "1"

    assert len(published_batches) == 3
    assert [batch[0].user_identifier for batch in published_batches] == [
        "valid@acme.dev",
        "valid@acme.dev",
        "valid@acme.dev",
    ]
    assert [e["signal"] for e in recorded_dlq] == ["logs", "metrics", "traces"]
    assert all(e["error_type"] == InvalidEventTimestampError.__name__ for e in recorded_dlq)
    assert all(e["payload_omitted"] is True for e in recorded_dlq)
    assert "SECRET_PROMPT_DO_NOT_LEAK" not in repr(recorded_dlq)


def test_stream_validation_preserves_display_tool_names_and_valid_siblings() -> None:
    from metis.ingest.otlp import parse_otlp_traces_with_observations
    from metis.ingest.stream import deserialize_batch, serialize_batch

    resolved = ResolvedKey(uuid4(), uuid4(), None, 0)
    now_ns = str(int(datetime.now(UTC).timestamp()) * 1_000_000_000)
    entries = [{
        "traceId": "01" * 16,
        "spanId": f"{index:02x}" * 8,
        "startTimeUnixNano": now_ns,
        "endTimeUnixNano": now_ns,
        "attributes": [
            {"key": "gen_ai.operation.name", "value": {"stringValue": "execute_tool"}},
            {"key": "gen_ai.tool.name", "value": {"stringValue": name}},
        ],
    } for index, name in enumerate(("read_file", "Read File", "bad\x00name"), 1)]
    payload = {"resourceSpans": [{
        "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "copilot-chat"}}]},
        "scopeSpans": [{"spans": entries}],
    }]}
    result = _parse_payload(
        parse_otlp_traces_with_observations, json.dumps(payload).encode(), "application/json",
        None, 20_000, resolved,
    )
    assert result.rejected_data_points == 0  # Unsafe metadata is removed and the event uses the default name.
    decoded = deserialize_batch(serialize_batch(result.items, org_id=resolved.org_id))
    assert [item.tool_name for item in decoded] == ["read_file", "Read File", "unknown"]

async def test_key_lookup_coalesces_burst_despite_a_cancelled_caller(monkeypatch) -> None:
    cache = IngestKeyCache(None, ttl_seconds=0)
    started, release = asyncio.Event(), asyncio.Event()
    resolved = ResolvedKey(key_id=uuid4(), org_id=uuid4(), default_team=None, expires_at=None)
    calls = 0

    async def lookup(key_hash, _generation):
        nonlocal calls
        assert key_hash == hash_api_key("shared-key")
        calls += 1
        started.set()
        await release.wait()
        return resolved

    monkeypatch.setattr(cache, "_lookup_in_db", lookup)
    requests = [asyncio.create_task(cache.resolve("shared-key")) for _ in range(16)]
    await started.wait()
    requests[0].cancel()
    with pytest.raises(asyncio.CancelledError):
        await requests[0]
    release.set()
    assert await asyncio.gather(*requests[1:]) == [resolved] * 15
    assert calls == 1
    assert await cache.resolve("shared-key") == resolved
    assert calls == 2  # A completed TTL-zero lookup is never reused.


async def test_key_lookup_rechecks_generation_and_limits_distinct_pending_work(monkeypatch) -> None:
    cache = IngestKeyCache(None, ttl_seconds=0)
    monkeypatch.setattr(cache, "_MAX_PENDING_LOOKUPS", 2)
    release = asyncio.Event()
    starts = asyncio.Queue()
    resolved = ResolvedKey(key_id=uuid4(), org_id=uuid4(), default_team=None, expires_at=None)

    async def lookup(key_hash, generation):
        starts.put_nowait((key_hash, generation))
        await release.wait()
        return resolved if generation == 0 else None

    monkeypatch.setattr(cache, "_lookup_in_db", lookup)
    first = asyncio.create_task(cache.resolve("first"))
    second = asyncio.create_task(cache.resolve("second"))
    initial = {await starts.get(), await starts.get()}
    assert initial == {(hash_api_key(key), 0) for key in ("first", "second")}
    try:
        with pytest.raises(IngestKeyLookupBusy):
            await cache.resolve("third")
        cache.invalidate()
    finally:
        release.set()
        results = await asyncio.gather(first, second)
    assert results == [None, None]
    assert {starts.get_nowait(), starts.get_nowait()} == {(key_hash, 1) for key_hash, _ in initial}


async def test_worker_waits_for_both_schema_and_workspace(monkeypatch) -> None:
    workspace = uuid4()
    outcomes = iter((UndefinedTableError(), None, workspace))
    delays = []

    class Connection:
        async def fetchval(self, query, slug):
            assert "FROM organizations" in query
            assert slug == settings.default_org_slug
            result = next(outcomes)
            if isinstance(result, Exception):
                raise result
            return result

    @asynccontextmanager
    async def connect(_pool):
        yield Connection()

    async def pause(delay):
        delays.append(delay)

    monkeypatch.setattr("metis.db.control_connection", connect)
    monkeypatch.setattr("metis.db.asyncio.sleep", pause)
    assert await get_default_org_id(None) == workspace
    assert delays == [2, 2]


def test_memory_ingest_normalizes_without_stream_serialization(monkeypatch) -> None:
    def unexpected_serialization(_item):
        pytest.fail("Memory ingest attempted to serialize an item for Redpanda")

    monkeypatch.setattr("metis.ingest.router.prepare_stream_item", unexpected_serialization)
    resolved = ResolvedKey(key_id=uuid4(), org_id=uuid4(), default_team="Core", expires_at=None)
    result = _parse_payload(
        parse_otlp_logs_with_observations,
        _otlp_logs(_otlp_log(("user.email", "dev@acme.test"), ("model", "test-model"))),
        "application/json",
        None,
        4096,
        resolved,
        encode_for_stream=False,
    )
    assert result.encoded_items is None
    assert len(result.items) == 1
    assert result.items[0].org_id == resolved.org_id
