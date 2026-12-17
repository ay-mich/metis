"""End-to-end outage buffering, replay, timestamp preservation, and deduplication tests."""
from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
)
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import (
    ExportMetricsServiceRequest,
)
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)
from opentelemetry.proto.common.v1.common_pb2 import (
    AnyValue,
    InstrumentationScope,
    KeyValue,
)
from opentelemetry.proto.logs.v1.logs_pb2 import LogRecord, ResourceLogs, ScopeLogs
from opentelemetry.proto.metrics.v1.metrics_pb2 import (
    AggregationTemporality,
    Metric,
    NumberDataPoint,
    ResourceMetrics,
    ScopeMetrics,
    Sum,
)
from opentelemetry.proto.resource.v1.resource_pb2 import Resource
from opentelemetry.proto.trace.v1.trace_pb2 import (
    ResourceSpans,
    ScopeSpans,
    Span,
    Status,
)

from metis.auth import IngestKeyCache, ResolvedKey
from metis.collector.config import CollectorConfig
from metis.collector.forwarder import CollectorForwarder
from metis.collector.server import create_collector_app
from metis.collector.storage import EncryptedDiskQueue
from metis.config import settings
from metis.ingest.router import router as otlp_router
from metis.ingest.worker import IngestWorker


class _FakeClock:
    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


class _InMemoryUpstreamDB:
    """In-memory PostgreSQL stand-in for testing real otlp_router + IngestWorker."""

    def __init__(self, org_id: UUID, key_id: UUID, *, key_prefix: str = "mt_live_e2e") -> None:
        self.org_id = org_id
        self.key_id = key_id
        self.key_prefix = key_prefix
        self.claimed_identities: set[tuple[UUID, bytes]] = set()
        self.collectors: dict[tuple[UUID, str], dict[str, Any]] = {}
        self.written_items: list[Any] = []
        self.pipeline_samples: list[dict[str, Any]] = []
        self.audit_logs: list[dict[str, Any]] = []

    @asynccontextmanager
    async def acquire(self):
        yield self

    @asynccontextmanager
    async def transaction(self):
        yield

    async def execute(self, _query: str, *_args) -> str:
        return "SET"

    async def fetch(self, query: str, *args):
        if "INSERT INTO ingest_event_identities" in query:
            orgs, event_ids = args[0], args[1]
            claimed = []
            for oid, eid in zip(orgs, event_ids, strict=True):
                ident = (oid, eid)
                if ident not in self.claimed_identities:
                    self.claimed_identities.add(ident)
                    claimed.append({"org_id": oid, "event_id": eid})
            return claimed
        return []

    async def fetchrow(self, query: str, *args):
        if "INSERT INTO collectors" in query:
            (
                org_id,
                collector_id,
                hostname,
                dev_id,
                version,
                os_platform,
                deployment_mode,
                status,
                pending_events,
                pending_bytes,
                max_buffer_bytes,
                dropped_events,
                rejected_events,
                oldest_pending,
                last_delivery,
                key_prefix,
            ) = args
            key = (org_id, collector_id)
            inserted = key not in self.collectors
            self.collectors[key] = {
                "org_id": org_id,
                "collector_id": collector_id,
                "hostname": hostname,
                "developer_identifier": dev_id,
                "collector_version": version,
                "os_platform": os_platform,
                "deployment_mode": deployment_mode,
                "status": status,
                "pending_events": pending_events,
                "pending_bytes": pending_bytes,
                "max_buffer_bytes": max_buffer_bytes,
                "dropped_events": dropped_events,
                "rejected_events": rejected_events,
                "oldest_pending_event_at": oldest_pending,
                "last_successful_delivery_at": last_delivery,
                "key_prefix": key_prefix,
            }
            return {"inserted": inserted}
        return None


def _build_upstream_app(
    db: _InMemoryUpstreamDB,
    *,
    ingest_key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[FastAPI, IngestWorker]:
    monkeypatch.setattr(settings, "ingest_backend", "memory")

    class _Telemetry:
        def record_pipeline(self, **sample: Any) -> None:
            db.pipeline_samples.append(sample)

        def record_dlq_event(self, **_kwargs: Any) -> None:
            pass

    class _Repo:
        async def record_audit_log(self, **kwargs: Any) -> None:
            db.audit_logs.append(kwargs)

    class _KeyCache(IngestKeyCache):
        def __init__(self) -> None:
            super().__init__(db)  # type: ignore[arg-type]

        async def resolve(self, raw_key: str) -> ResolvedKey | None:
            if raw_key == ingest_key:
                return ResolvedKey(
                    key_id=db.key_id,
                    org_id=db.org_id,
                    default_team="Platform",
                    expires_at=10_000_000_000.0,
                    privacy_mode="privacy_first",
                )
            return None

    worker = IngestWorker(db, telemetry=_Telemetry())  # type: ignore[arg-type]

    async def _capture_write(_conn: Any, batch: list[Any]) -> None:
        db.written_items.extend(batch)

    monkeypatch.setattr(worker, "_write_batch", _capture_write)

    app = FastAPI()
    app.include_router(otlp_router)
    app.state.pool = db
    app.state.key_cache = _KeyCache()
    app.state.ingest_worker = worker
    app.state.platform_telemetry = _Telemetry()
    app.state.analytics_repo = _Repo()
    return app, worker


def _drain_worker_queue(worker: IngestWorker) -> list[Any]:
    items = []
    while not worker.queue.empty():
        items.append(worker.queue.get_nowait())
    return items


def _kv(key: str, value: str | float) -> KeyValue:
    av = AnyValue()
    if isinstance(value, int):
        av.int_value = value
    elif isinstance(value, float):
        av.double_value = value
    else:
        av.string_value = value
    return KeyValue(key=key, value=av)


def _sample_logs_pb(ts: datetime, *, uid: str | None = None, secret: str = "SECRET_PROMPT_XYZ") -> bytes:
    attrs = [
        _kv("event.name", "claude_code.api_request"),
        _kv("model", "claude-sonnet-4-5"),
        _kv("input_tokens", 120),
        _kv("output_tokens", 45),
        _kv("cost_usd", 0.015),
        _kv("prompt", secret),
    ]
    if uid is not None:
        attrs.append(_kv("log.record.uid", uid))
    req = ExportLogsServiceRequest(
        resource_logs=[
            ResourceLogs(
                resource=Resource(
                    attributes=[
                        _kv("service.name", "claude-code"),
                        _kv("user.email", "alice@acme.dev"),
                    ]
                ),
                scope_logs=[
                    ScopeLogs(
                        scope=InstrumentationScope(name="claude_code", version="1.0.0"),
                        log_records=[
                            LogRecord(
                                time_unix_nano=int(ts.timestamp() * 1_000_000_000),
                                body=AnyValue(string_value=secret),
                                attributes=attrs,
                            )
                        ],
                    )
                ],
            )
        ]
    )
    return req.SerializeToString()


def _sample_metrics_pb(ts: datetime) -> bytes:
    ns = int(ts.timestamp() * 1_000_000_000)
    req = ExportMetricsServiceRequest(
        resource_metrics=[
            ResourceMetrics(
                resource=Resource(
                    attributes=[
                        _kv("service.name", "claude-code"),
                        _kv("user.email", "alice@acme.dev"),
                    ]
                ),
                scope_metrics=[
                    ScopeMetrics(
                        metrics=[
                            Metric(
                                name="claude_code.active_time.total",
                                sum=Sum(
                                    aggregation_temporality=AggregationTemporality.AGGREGATION_TEMPORALITY_DELTA,
                                    is_monotonic=True,
                                    data_points=[
                                        NumberDataPoint(
                                            time_unix_nano=ns,
                                            as_double=42.0,
                                            attributes=[_kv("type", "cli")],
                                        )
                                    ],
                                ),
                            )
                        ]
                    )
                ],
            )
        ]
    )
    return req.SerializeToString()


def _sample_traces_pb(ts: datetime) -> bytes:
    start_ns = int(ts.timestamp() * 1_000_000_000)
    end_ns = start_ns + 500_000_000
    req = ExportTraceServiceRequest(
        resource_spans=[
            ResourceSpans(
                resource=Resource(
                    attributes=[
                        _kv("service.name", "openrouter"),
                        _kv("user.email", "alice@acme.dev"),
                    ]
                ),
                scope_spans=[
                    ScopeSpans(
                        spans=[
                            Span(
                                trace_id=b"1" * 16,
                                span_id=b"2" * 8,
                                name="gen_ai.chat",
                                start_time_unix_nano=start_ns,
                                end_time_unix_nano=end_ns,
                                status=Status(code=Status.STATUS_CODE_OK),
                                attributes=[
                                    _kv("gen_ai.system", "openrouter"),
                                    _kv("gen_ai.request.model", "anthropic/claude-sonnet-4"),
                                    _kv("gen_ai.usage.input_tokens", 80),
                                    _kv("gen_ai.usage.output_tokens", 20),
                                    _kv("gen_ai.prompt", "SECRET_TRACE_PROMPT"),
                                ],
                            )
                        ]
                    )
                ],
            )
        ]
    )
    return req.SerializeToString()


@pytest.mark.asyncio
async def test_end_to_end_outage_buffering_replay_timestamps_and_dedup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org_id = uuid4()
    key_id = uuid4()
    ingest_key = "mt_live_" + "e2e" * 8
    control_token = "e2e-control-token"

    db = _InMemoryUpstreamDB(org_id, key_id)
    upstream_app, worker = _build_upstream_app(db, ingest_key=ingest_key, monkeypatch=monkeypatch)
    asgi_transport = httpx.ASGITransport(app=upstream_app)

    state = {"online": False, "simulate_ambiguous_timeout_once": False}
    upstream_traffic_classes: list[tuple[str, str | None]] = []
    upstream_trace_headers: list[str | None] = []

    async def upstream_handler(request: httpx.Request) -> httpx.Response:
        if not state["online"]:
            raise httpx.ConnectError("Docker / Metis offline", request=request)
        if request.url.path.startswith("/v1/") and request.url.path != "/v1/collectors/heartbeat":
            upstream_traffic_classes.append(
                (request.url.path, request.headers.get("x-metis-traffic-class"))
            )
        if request.url.path == "/v1/traces":
            upstream_trace_headers.append(request.headers.get("x-metis-codex-timing"))
        resp = await asgi_transport.handle_async_request(request)
        if (
            state["simulate_ambiguous_timeout_once"]
            and request.url.path == "/v1/logs"
        ):
            state["simulate_ambiguous_timeout_once"] = False
            raise httpx.ReadTimeout("Simulated response timeout after server accepted", request=request)
        return resp

    clock = _FakeClock(start=datetime.now(UTC).timestamp())
    cfg = CollectorConfig(
        collector_id="col-e2e-01",
        upstream_url="https://metis.example.com",
        data_dir=tmp_path,
        degraded_failure_threshold=2,
        initial_retry_delay_sec=0.05,
        max_retry_delay_sec=0.1,
        degraded_probe_interval_sec=0.1,
        recovery_jitter_max_sec=0.0,
        replay_max_batches_per_sec=100.0,
        hostname="dev-laptop-01",
        developer_identifier="alice@acme.dev",
    )
    queue = EncryptedDiskQueue(tmp_path, os.urandom(32))
    http_client = httpx.AsyncClient(
        transport=httpx.MockTransport(upstream_handler),
        base_url="https://metis.example.com",
    )
    forwarder = CollectorForwarder(
        cfg,
        queue,
        ingest_key,
        http_client=http_client,
        clock=clock,
        sleep_fn=clock.sleep,
    )
    collector_app = create_collector_app(
        cfg,
        ingest_key=ingest_key,
        control_token=control_token,
        storage=queue,
        forwarder=forwarder,
    )

    historical_ts = (datetime.now(UTC) - timedelta(days=2)).replace(microsecond=0)
    logs_explicit = _sample_logs_pb(historical_ts, uid="uid-e2e-1", secret="OUTAGE_SECRET_ALPHA")
    logs_no_uid = _sample_logs_pb(historical_ts + timedelta(seconds=10), secret="OUTAGE_SECRET_BETA")
    metrics_pb = _sample_metrics_pb(historical_ts + timedelta(seconds=20))
    traces_pb = _sample_traces_pb(historical_ts + timedelta(seconds=30))

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=collector_app),
        base_url="http://127.0.0.1:4318",
    ) as client:
        # 1. Upstream is offline: coding agents still get 200 OK from the local collector.
        for path, payload, extra_hdrs in (
            ("/v1/logs", logs_explicit, {}),
            ("/v1/logs", logs_no_uid, {}),
            ("/v1/logs", logs_no_uid, {}),  # exporter retries before a local ACK
            ("/v1/metrics", metrics_pb, {}),
            ("/v1/traces", traces_pb, {}),
            ("/v1/traces", traces_pb, {"X-Metis-Codex-Timing": "1"}),
        ):
            r = await client.post(
                path,
                content=payload,
                headers={"Content-Type": "application/x-protobuf", **extra_hdrs},
            )
            assert r.status_code == 200

        # Trigger two delivery attempts so collector crosses degraded_failure_threshold=2.
        await forwarder.flush_now(timeout_sec=1.0)
        assert forwarder.state == "retrying"
        await forwarder.flush_now(timeout_sec=1.0)
        assert forwarder.state == "degraded"
        assert queue.stats(now=clock()).queued_events >= 4
        assert len(db.written_items) == 0

        # Ensure prompts/bodies were stripped BEFORE encryption and never hit disk.
        raw_db_bytes = (tmp_path / "queue.db").read_bytes()
        wal_path = tmp_path / "queue.db-wal"
        if wal_path.exists():
            raw_db_bytes += wal_path.read_bytes()
        for secret in (b"OUTAGE_SECRET_ALPHA", b"OUTAGE_SECRET_BETA", b"SECRET_TRACE_PROMPT"):
            assert secret not in raw_db_bytes

        # 2. Upstream recovers with an ambiguous timeout on the first log batch:
        # the server processes the batch, the collector retries it, and IngestWorker must dedup!
        state["online"] = True
        state["simulate_ambiguous_timeout_once"] = True
        await forwarder.flush_now(timeout_sec=2.0)  # hits simulated timeout on 1st batch
        await forwarder.flush_now(timeout_sec=2.0)  # retries 1st batch & drains remaining backlog

        # Drain worker queue into DB and verify recovery completed.
        queued_on_server = _drain_worker_queue(worker)
        assert len(queued_on_server) >= 4
        await worker.flush_batch(queued_on_server)

        assert forwarder.state == "healthy"
        assert queue.stats(now=clock()).queued_events == 0
        assert queue.stats(now=clock()).total_delivered_events >= 4

        # Replay header and X-Metis-Codex-Timing were preserved for backfilled events.
        assert any(tc == "replay" for _path, tc in upstream_traffic_classes)
        assert upstream_trace_headers == [None, "1"]

        # Verify original historical timestamps were preserved.
        api_events = [item for item in db.written_items if getattr(item, "event_type", None) == "api_request"]
        assert len(api_events) == 3  # 2 logs + 1 openrouter trace span (duplicate retry was deduped!)
        assert all(ev.occurred_at.date() == historical_ts.date() for ev in api_events)

        # Verify deduplication telemetry recorded the retried batch after the ambiguous timeout.
        assert sum(s.get("messages_deduplicated", 0) for s in db.pipeline_samples) >= 1

        # 3. Direct duplicate replay of the same explicit-UID OTLP log is also deduplicated.
        before_count = len(db.written_items)
        r_dup = await client.post(
            "/v1/logs",
            content=logs_explicit,
            headers={"Content-Type": "application/x-protobuf"},
        )
        assert r_dup.status_code == 200
        await forwarder.flush_now(timeout_sec=1.0)
        dup_items = _drain_worker_queue(worker)
        assert len(dup_items) == 1
        await worker.flush_batch(dup_items)
        assert len(db.written_items) == before_count
        assert db.pipeline_samples[-1]["messages_deduplicated"] == 1

        # 4. Collector heartbeat registered the collector on the server cleanly without secrets.
        await forwarder.send_heartbeat_once()
        assert (org_id, cfg.collector_id) in db.collectors
        col_row = db.collectors[(org_id, cfg.collector_id)]
        assert col_row["hostname"] == "dev-laptop-01"
        assert col_row["developer_identifier"] == "alice@acme.dev"
        assert col_row["status"] == "healthy"
        assert col_row["key_prefix"].startswith("mt_live_e2e")
        assert ingest_key not in json.dumps(col_row, default=str)
        assert any(a["action"] == "collector.registered" for a in db.audit_logs)

    await http_client.aclose()
    queue.close()
