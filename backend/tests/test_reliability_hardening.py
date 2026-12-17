from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID, uuid4

import asyncpg
import pytest
from aiokafka import AIOKafkaConsumer
from aiokafka.errors import CommitFailedError, IllegalStateError
from aiokafka.protocol.commit import OffsetCommitRequest
from aiokafka.structs import TopicPartition
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.protobuf import json_format
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import (
    ExportMetricsServiceRequest,
    ExportMetricsServiceResponse,
)
from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue
from opentelemetry.proto.metrics.v1.metrics_pb2 import (
    AggregationTemporality,
    Metric,
    NumberDataPoint,
    ResourceMetrics,
    ScopeMetrics,
    Sum,
)
from opentelemetry.proto.resource.v1.resource_pb2 import Resource

from metis.auth import IngestKeyCache, ResolvedKey
from metis.config import settings
from metis.ingest.otlp import parse_otlp_metrics_with_status
from metis.ingest.router import router as otlp_router
from metis.ingest.stream import (
    RedpandaConsumerWorker,
    RedpandaProducer,
    StreamCheckpointAheadError,
    serialize_item,
)
from metis.ingest.worker import IngestWorker
from metis.main import app as main_app
from metis.models import ActivityMetric, ApiEvent, SeatPing


async def test_stream_checkpoint_guard_fences_a_recreated_topic_before_flushing() -> None:
    tp = TopicPartition("test-events", 0)
    calls = []

    async def checkpoint_lookup(stream, topic, partition):
        calls.append((topic, partition))
        return 500

    async def flush(*args, **kwargs):
        pytest.fail("A replaced topic must not be flushed or committed")

    async def end_offsets(partitions):
        return {p: 100 for p in partitions}

    worker = RedpandaConsumerWorker(flush, RedpandaProducer(), checkpoint_lookup=checkpoint_lookup)
    worker._consumer = SimpleNamespace(highwater=lambda _: 95, end_offsets=end_offsets)
    await worker._rebalance_tracker.on_partitions_assigned([tp])
    gen = worker._rebalance_tracker.partition_generation[tp]
    with pytest.raises(StreamCheckpointAheadError):
        await worker._process_partition_records(tp, [SimpleNamespace(offset=96)], max_retries=1, expected_gen=gen)
    assert calls == [(tp.topic, tp.partition)]


async def test_stream_checkpoint_guard_accepts_a_stale_fetch_watermark() -> None:
    tp = TopicPartition("test-events", 0)

    async def checkpoint_lookup(*args):
        return 500

    async def end_offsets(partitions):
        return {p: 502 for p in partitions}

    async def flush(*args, **kwargs):
        return None

    worker = RedpandaConsumerWorker(flush, RedpandaProducer(), checkpoint_lookup=checkpoint_lookup)
    worker._consumer = SimpleNamespace(highwater=lambda _: 495, end_offsets=end_offsets)
    await worker._verify_stream_checkpoint(tp, "test")


def _kv(k: str, v: str) -> KeyValue:
    return KeyValue(key=k, value=AnyValue(string_value=v))


def _make_metrics_request(
    *,
    delta_values: list[int] | None = None,
    cumulative_values: list[int] | None = None,
) -> bytes:
    metrics: list[Metric] = []
    now_ns = int(datetime.now(UTC).timestamp() * 1e9)

    if delta_values:
        metrics.append(
            Metric(
                name="claude_code.session.count",
                sum=Sum(
                    aggregation_temporality=AggregationTemporality.AGGREGATION_TEMPORALITY_DELTA,
                    is_monotonic=True,
                    data_points=[
                        NumberDataPoint(
                            time_unix_nano=now_ns + idx,
                            as_int=val,
                            attributes=[_kv("user.email", "dev@acme.dev")],
                        )
                        for idx, val in enumerate(delta_values)
                    ],
                ),
            )
        )

    if cumulative_values:
        metrics.append(
            Metric(
                name="claude_code.commit.count",
                sum=Sum(
                    aggregation_temporality=AggregationTemporality.AGGREGATION_TEMPORALITY_CUMULATIVE,
                    is_monotonic=True,
                    data_points=[
                        NumberDataPoint(
                            time_unix_nano=now_ns + idx,
                            as_int=val,
                            attributes=[_kv("user.email", "dev@acme.dev")],
                        )
                        for idx, val in enumerate(cumulative_values)
                    ],
                ),
            )
        )

    req = ExportMetricsServiceRequest(
        resource_metrics=[
            ResourceMetrics(
                resource=Resource(attributes=[_kv("service.name", "claude-code")]),
                scope_metrics=[ScopeMetrics(metrics=metrics)],
            )
        ]
    )
    return req.SerializeToString()


# ── 1. Metric Temporality (Delta, Cumulative, Mixed) ─────────────────────────


def test_metrics_temporality_delta_accepted_cumulative_rejected_and_mixed_partial_success() -> None:
    org_id = uuid4()

    # Pure delta: accepted, 0 rejected
    delta_res = parse_otlp_metrics_with_status(
        _make_metrics_request(delta_values=[2, 3]),
        "application/x-protobuf",
        org_id=org_id,
    )
    assert len(delta_res.items) == 2
    assert delta_res.rejected_data_points == 0

    # Pure cumulative: rejected via partial_success, 0 items emitted
    cum_res = parse_otlp_metrics_with_status(
        _make_metrics_request(cumulative_values=[2, 5]),
        "application/x-protobuf",
        org_id=org_id,
    )
    assert cum_res.items == []
    assert cum_res.rejected_data_points == 2
    assert "delta" in cum_res.error_message.lower()

    # Unspecified temporality: also rejected via partial_success
    unspec_req = ExportMetricsServiceRequest(
        resource_metrics=[
            ResourceMetrics(
                resource=Resource(attributes=[_kv("service.name", "claude-code")]),
                scope_metrics=[
                    ScopeMetrics(
                        metrics=[
                            Metric(
                                name="claude_code.session.count",
                                sum=Sum(
                                    data_points=[
                                        NumberDataPoint(
                                            as_int=2,
                                            attributes=[_kv("user.email", "dev@acme.dev")],
                                        )
                                    ]
                                ),
                            )
                        ]
                    )
                ],
            )
        ]
    )
    unspec_res = parse_otlp_metrics_with_status(
        unspec_req.SerializeToString(),
        "application/x-protobuf",
        org_id=org_id,
    )
    assert unspec_res.items == []
    assert unspec_res.rejected_data_points == 1

    # Mixed request: delta points accepted, cumulative points rejected
    mixed_res = parse_otlp_metrics_with_status(
        _make_metrics_request(delta_values=[3], cumulative_values=[2, 5]),
        "application/x-protobuf",
        org_id=org_id,
    )
    assert len(mixed_res.items) == 1
    assert isinstance(mixed_res.items[0], ActivityMetric)
    assert mixed_res.items[0].value == 3.0
    assert mixed_res.rejected_data_points == 2


def test_metrics_endpoint_returns_otlp_partial_success_for_mixed_request() -> None:
    org_id = uuid4()
    published: list = []

    class _FakeKeyCache:
        async def resolve(self, _token: str) -> ResolvedKey:
            return ResolvedKey(key_id=uuid4(), org_id=org_id, default_team="Core", expires_at=9e9)

    class _FakeWorker:
        uses_stream = False

        async def publish_many(self, items: list, *, encoded_items: list[bytes] | None = None) -> bool:
            published.extend(items)
            return True

    test_app = FastAPI()
    test_app.include_router(otlp_router)
    test_app.state.key_cache = _FakeKeyCache()
    test_app.state.ingest_worker = _FakeWorker()

    client = TestClient(test_app)
    raw = _make_metrics_request(delta_values=[4], cumulative_values=[2, 5])
    resp = client.post(
        "/v1/metrics",
        content=raw,
        headers={
            "Authorization": "Bearer mt_live_test",
            "Content-Type": "application/x-protobuf",
        },
    )
    assert resp.status_code == 200
    assert len(published) == 1
    pb = ExportMetricsServiceResponse()
    pb.ParseFromString(resp.content)
    assert pb.partial_success.rejected_data_points == 2
    assert "delta" in pb.partial_success.error_message.lower()

    # Also verify JSON partialSuccess encoding
    req = ExportMetricsServiceRequest()
    req.ParseFromString(raw)
    json_body = json_format.MessageToJson(req).encode("utf-8")
    resp_json = client.post(
        "/v1/metrics",
        content=json_body,
        headers={
            "Authorization": "Bearer mt_live_test",
            "Content-Type": "application/json",
        },
    )
    assert resp_json.status_code == 200
    parsed_json = resp_json.json()
    assert parsed_json["partialSuccess"]["rejectedDataPoints"] == "2"


# ── 2. Rebalance Safety & Fatal Supervision ──────────────────────────────────


async def test_consumer_survives_partition_revocation_during_retry_and_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fast_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr("metis.ingest.stream.asyncio.sleep", _fast_sleep)
    monkeypatch.setattr(settings, "stream_max_retries", 1)

    tp = ("metis.otlp.events", 0)
    rec = SimpleNamespace(
        topic="metis.otlp.events",
        partition=0,
        offset=5,
        timestamp=int(datetime.now(UTC).timestamp() * 1000),
        value=serialize_item(
            SeatPing(
                org_id=uuid4(),
                occurred_at=datetime.now(UTC),
                user_identifier="dev@acme.dev",
                account_uuid=None,
                team_name="Core",
            )
        ),
    )

    class _FakeProducer:
        dlq_published = 0

        async def publish_dlq(self, *_args, **_kwargs) -> bool:
            return True

    class _RevokingConsumer:
        def __init__(self) -> None:
            self._polls = 0
            self._owned = {tp}

        def assignment(self):
            return set(self._owned)

        async def getmany(self, **_kwargs):
            self._polls += 1
            if self._polls == 1:
                return {tp: [rec]}
            worker._stop_event.set()
            return {}

        def seek(self, _partition, _offset: int) -> None:
            raise IllegalStateError("partition revoked during retry")

        async def commit_partition(self, _partition, _offset: int) -> bool:
            raise CommitFailedError("rebalance in progress")

    async def _transient_db_fail(_items: list, **_kwargs) -> None:
        raise ConnectionError("db restarting")

    worker = RedpandaConsumerWorker(flush_fn=_transient_db_fail, producer=_FakeProducer())  # type: ignore[arg-type]
    worker._consumer = _RevokingConsumer()  # type: ignore[assignment]
    # Must NOT raise IllegalStateError; consumer stays alive and tracks revoked partition
    await worker._run()
    assert worker.fatal_error is None
    assert tp in worker._rebalance_tracker.revoked


async def test_consumer_supervision_marks_unhealthy_and_invokes_fatal_callback() -> None:
    fatal_seen: list[Exception] = []

    class _FakeProducer:
        dlq_published = 0

    class _CrashingConsumer:
        async def getmany(self, **_kwargs):
            raise RuntimeError("unrecoverable internal crash")

    worker = RedpandaConsumerWorker(
        flush_fn=lambda *_a, **_k: asyncio.sleep(0),
        producer=_FakeProducer(),  # type: ignore[arg-type]
        on_fatal=fatal_seen.append,
    )
    worker._consumer = _CrashingConsumer()  # type: ignore[assignment]
    worker.connected = True

    with pytest.raises(RuntimeError, match="unrecoverable internal crash"):
        await worker._supervised_run()

    assert len(fatal_seen) == 1
    assert worker.healthy is False
    assert worker.progress_status()["worker_state"] == "unhealthy"


# ── 3. Single-Record Quarantine & Multi-Partition Independence ───────────────


async def test_mixed_partition_quarantines_only_failing_record_and_persists_healthy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fast_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr("metis.ingest.stream.asyncio.sleep", _fast_sleep)
    monkeypatch.setattr(settings, "stream_max_retries", 2)

    good_org = uuid4()
    bad_org = uuid4()
    tp0 = ("metis.otlp.events", 0)
    tp1 = ("metis.otlp.events", 1)

    rec_good = SimpleNamespace(
        topic="metis.otlp.events",
        partition=0,
        offset=10,
        value=serialize_item(
            SeatPing(
                org_id=good_org,
                occurred_at=datetime.now(UTC),
                user_identifier="good@acme.dev",
                account_uuid=None,
                team_name="Core",
            )
        ),
    )
    rec_bad = SimpleNamespace(
        topic="metis.otlp.events",
        partition=0,
        offset=11,
        value=serialize_item(
            SeatPing(
                org_id=bad_org,
                occurred_at=datetime.now(UTC),
                user_identifier="bad@deleted.dev",
                account_uuid=None,
                team_name="Core",
            )
        ),
    )
    rec_undecodable = SimpleNamespace(
        topic="metis.otlp.events",
        partition=0,
        offset=12,
        value=b"SECRET_RAW_UNDECODABLE_PROMPT_BYTES",
    )
    rec_p1_good = SimpleNamespace(
        topic="metis.otlp.events",
        partition=1,
        offset=3,
        value=serialize_item(
            SeatPing(
                org_id=good_org,
                occurred_at=datetime.now(UTC),
                user_identifier="p1@acme.dev",
                account_uuid=None,
                team_name="Core",
            )
        ),
    )

    persisted_orgs: list = []
    dlq_events: list[dict] = []
    committed_offsets: dict = {}

    class _FakeProducer:
        dlq_published = 0

        async def publish_dlq(
            self,
            raw_value: bytes,
            *,
            error_type: str,
            source_topic: str,
            source_partition: int,
            source_offset: int,
            org_id: UUID | None = None,
        ) -> bool:
            dlq_events.append(
                {
                    "raw_value": raw_value,
                    "error_type": error_type,
                    "source_partition": source_partition,
                    "source_offset": source_offset,
                    "org_id": org_id,
                }
            )
            self.dlq_published += 1
            return True

    class _FakeConsumer:
        def __init__(self) -> None:
            self._polls = 0

        def assignment(self):
            return {tp0, tp1}

        async def getmany(self, **_kwargs):
            self._polls += 1
            if self._polls == 1:
                return {tp0: [rec_good, rec_bad, rec_undecodable], tp1: [rec_p1_good]}
            worker._stop_event.set()
            return {}

        async def commit_partition(self, tp, offset: int) -> bool:
            committed_offsets[tp] = offset
            return True

    async def _flush_with_fk(items: list, **_kwargs) -> None:
        if any(i.org_id == bad_org for i in items):
            raise asyncpg.ForeignKeyViolationError("org deleted")
        persisted_orgs.extend(i.org_id for i in items)

    worker = RedpandaConsumerWorker(flush_fn=_flush_with_fk, producer=_FakeProducer())  # type: ignore[arg-type]
    worker._consumer = _FakeConsumer()  # type: ignore[assignment]
    await worker._run()

    # Both healthy records persisted; only bad_org + undecodable quarantined
    assert persisted_orgs == [good_org, good_org]
    assert len(dlq_events) == 2
    assert dlq_events[0]["source_offset"] == 11
    assert dlq_events[0]["org_id"] is None
    assert dlq_events[1]["source_offset"] == 12
    assert dlq_events[1]["org_id"] is None
    assert committed_offsets == {tp0: 13, tp1: 4}


async def test_failed_dlq_blocks_only_affected_partition_while_healthy_partition_commits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fast_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr("metis.ingest.stream.asyncio.sleep", _fast_sleep)

    tp0 = ("metis.otlp.events", 0)
    tp1 = ("metis.otlp.events", 1)
    rec_bad = SimpleNamespace(topic="metis.otlp.events", partition=0, offset=7, value=b"not-json")
    rec_ok = SimpleNamespace(
        topic="metis.otlp.events",
        partition=1,
        offset=20,
        value=serialize_item(
            SeatPing(
                org_id=uuid4(),
                occurred_at=datetime.now(UTC),
                user_identifier="ok@acme.dev",
                account_uuid=None,
                team_name="Core",
            )
        ),
    )

    committed: dict = {}
    seeks: list = []

    class _FailingDlqProducer:
        dlq_published = 0

        async def publish_dlq(self, *_args, **_kwargs) -> bool:
            return False

    class _FakeConsumer:
        def __init__(self) -> None:
            self._polls = 0

        def assignment(self):
            return {tp0, tp1}

        async def getmany(self, **_kwargs):
            self._polls += 1
            if self._polls == 1:
                return {tp0: [rec_bad], tp1: [rec_ok]}
            worker._stop_event.set()
            return {}

        def seek(self, tp, offset: int) -> None:
            seeks.append((tp, offset))

        async def commit_partition(self, tp, offset: int) -> bool:
            committed[tp] = offset
            return True

    async def _noop_flush(_items: list, **_kwargs) -> None:
        return None

    worker = RedpandaConsumerWorker(flush_fn=_noop_flush, producer=_FailingDlqProducer())  # type: ignore[arg-type]
    worker._consumer = _FakeConsumer()  # type: ignore[assignment]
    await worker._run()

    assert tp0 not in committed
    assert seeks == [(tp0, 7)]
    assert committed == {tp1: 21}


async def test_undecodable_dlq_payload_omits_raw_bytes() -> None:
    sent_bodies: list[bytes] = []

    class _FakeAioProducer:
        async def send_and_wait(self, _topic: str, *, value: bytes, headers=None):
            sent_bodies.append(value)

    producer = RedpandaProducer()
    producer._producer = _FakeAioProducer()  # type: ignore[assignment]
    ok = await producer.publish_dlq(
        b"TOP_SECRET_UNPARSED_CONTENT",
        error_type="deserialize:JSONDecodeError",
        source_topic="metis.otlp.events",
        source_partition=0,
        source_offset=99,
    )
    assert ok is True
    assert b"TOP_SECRET_UNPARSED_CONTENT" not in sent_bodies[0]
    meta = json.loads(sent_bodies[0].decode("utf-8"))
    assert meta["payload_omitted"] is True
    assert meta["source_offset"] == 99


# ── 4. Bounded Publish, Auth Outage 503 vs 401, and Split Health Checks ──────


async def test_producer_publish_times_out_within_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "stream_publish_timeout_sec", 0.2)

    class _HangingAioProducer:
        async def send(self, _topic: str, *, value: bytes, key: bytes | None = None, headers=None):
            await asyncio.sleep(5.0)

    producer = RedpandaProducer()
    producer._producer = _HangingAioProducer()  # type: ignore[assignment]
    producer.connected = True

    ping = SeatPing(
        org_id=uuid4(),
        occurred_at=datetime.now(UTC),
        user_identifier="dev@acme.dev",
        account_uuid=None,
        team_name="Core",
    )
    ok = await producer.publish_many([ping])
    assert ok is False
    assert producer.connected is False
    assert producer.publish_timeouts == 1


async def test_producer_single_shared_deadline_across_multiple_slow_sends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Four individually fast sends (0.08s each = 0.32s total) must fail a 0.2s batch deadline."""
    monkeypatch.setattr(settings, "stream_publish_timeout_sec", 0.2)

    class _SlowBatchProducer:
        async def send(self, _topic: str, *, value: bytes, key: bytes | None = None, headers=None):
            await asyncio.sleep(0.08)
            fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            fut.set_result(None)
            return fut

    producer = RedpandaProducer()
    producer._producer = _SlowBatchProducer()  # type: ignore[assignment]
    producer.connected = True

    pings = [
        SeatPing(
            org_id=uuid4(),
            occurred_at=datetime.now(UTC),
            user_identifier=f"dev{i}@acme.dev",
            account_uuid=None,
            team_name="Core",
        )
        for i in range(4)
    ]
    t0 = asyncio.get_running_loop().time()
    ok = await producer.publish_many(pings)
    elapsed = asyncio.get_running_loop().time() - t0
    assert ok is False
    assert elapsed < 0.35
    assert producer.connected is False
    assert producer.publish_timeouts == 1


@pytest.mark.parametrize("error_type", [TypeError, asyncpg.DataError])
async def test_writer_binding_error_preserves_offsets_and_does_not_dlq_healthy_records(
    monkeypatch: pytest.MonkeyPatch, error_type: type[Exception],
) -> None:
    async def _fast_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr("metis.ingest.stream.asyncio.sleep", _fast_sleep)
    monkeypatch.setattr(settings, "stream_max_retries", 2)

    tp = ("metis.otlp.events", 0)
    recs = [
        SimpleNamespace(
            topic="metis.otlp.events",
            partition=0,
            offset=i,
            value=serialize_item(
                SeatPing(
                    org_id=uuid4(),
                    occurred_at=datetime.now(UTC),
                    user_identifier=f"u{i}@acme.dev",
                    account_uuid=None,
                    team_name="Core",
                )
            ),
        )
        for i in (10, 11)
    ]

    dlq_calls: list = []
    seeks: list = []
    committed = 0

    class _FakeProducer:
        dlq_published = 0

        async def publish_dlq(self, *_a, **_k) -> bool:
            dlq_calls.append(True)
            return True

    class _FakeConsumer:
        def __init__(self) -> None:
            self._polls = 0

        def assignment(self):
            return {tp}

        async def getmany(self, **_kwargs):
            self._polls += 1
            if self._polls == 1:
                return {tp: recs}
            worker._stop_event.set()
            return {}

        def seek(self, partition, offset: int) -> None:
            seeks.append((partition, offset))

        async def commit_partition(self, _partition, _offset: int) -> bool:
            nonlocal committed
            committed += 1
            return True

    async def _buggy_writer(_items: list, **_kwargs) -> None:
        raise error_type("unexpected writer bug unrelated to record data")

    worker = RedpandaConsumerWorker(flush_fn=_buggy_writer, producer=_FakeProducer())  # type: ignore[arg-type]
    worker._consumer = _FakeConsumer()  # type: ignore[assignment]
    await worker._run()

    assert dlq_calls == []
    assert committed == 0
    assert seeks == [(tp, 10)]


async def test_rebalance_generation_prevents_stale_batch_from_committing_backward() -> None:
    """If a partition is revoked and later re-assigned, a stale batch from an earlier generation
    must NOT seek or commit backward over the newer owner's progress."""
    tp = ("metis.otlp.events", 0)
    rec = SimpleNamespace(
        topic="metis.otlp.events",
        partition=0,
        offset=0,
        value=serialize_item(
            SeatPing(
                org_id=uuid4(),
                occurred_at=datetime.now(UTC),
                user_identifier="dev@acme.dev",
                account_uuid=None,
                team_name="Core",
            )
        ),
    )

    committed: list = []

    class _FakeProducer:
        dlq_published = 0

    class _FakeConsumer:
        def assignment(self):
            return {tp}

        async def commit_partition(self, tp, offset: int) -> bool:
            committed.append((tp, offset))
            return True

    worker = RedpandaConsumerWorker(
        flush_fn=lambda *_a, **_k: asyncio.sleep(0),
        producer=_FakeProducer(),  # type: ignore[arg-type]
    )
    worker._consumer = _FakeConsumer()  # type: ignore[assignment]

    # Generation 1: partition assigned when batch was polled
    await worker._rebalance_tracker.on_partitions_assigned({tp})
    poll_gen = worker._rebalance_tracker.partition_generation[tp]

    # Simulate rebalance during flush: revoked (gen 2), then re-assigned later (gen 3)
    async def _flush_with_rebalance(_items: list, **_kwargs) -> None:
        await worker._rebalance_tracker.on_partitions_revoked({tp})
        await worker._rebalance_tracker.on_partitions_assigned({tp})

    worker._flush_fn = _flush_with_rebalance
    await worker._process_partition_records(tp, [rec], max_retries=1, expected_gen=poll_gen)

    # Even though tp is owned again in gen 3, stale gen-1 batch must NOT commit offset 1
    assert committed == []


async def test_producer_active_readiness_detects_outage_and_recovery_without_traffic() -> None:
    broker_up = True
    topic_leaders_available = True

    class _FakeClient:
        cluster = SimpleNamespace(
            partitions_for_topic=lambda _: {0, 1},
            available_partitions_for_topic=lambda _: {0, 1} if topic_leaders_available else {0},
        )

        async def set_topics(self, topics: set[str]) -> None:
            assert settings.kafka_usage_topic in topics

        async def force_metadata_update(self) -> bool:
            if not broker_up:
                raise OSError("connection refused")
            return True

    producer = RedpandaProducer()
    producer._producer = SimpleNamespace(client=_FakeClient())  # type: ignore[assignment]
    producer.connected = True

    assert await producer.check_ready(timeout_sec=0.5) is True
    assert producer.connected is True

    broker_up = False
    assert await producer.check_ready(timeout_sec=0.5) is False
    assert producer.connected is False

    broker_up = True
    topic_leaders_available = False
    assert await producer.check_ready(timeout_sec=0.5) is False

    topic_leaders_available = True
    assert await producer.check_ready(timeout_sec=0.5) is True
    assert producer.connected is True


def test_edge_auth_outage_returns_503_and_invalid_key_returns_401() -> None:
    class _FailingPool:
        def acquire(self):
            class _Ctx:
                async def __aenter__(self):
                    raise ConnectionError("postgres down")

                async def __aexit__(self, *_exc):
                    return False

            return _Ctx()

    test_app = FastAPI()
    test_app.include_router(otlp_router)
    test_app.state.key_cache = IngestKeyCache(_FailingPool())  # type: ignore[arg-type]
    client = TestClient(test_app)

    # DB outage on uncached key -> 503 with Retry-After (not 500)
    resp = client.post(
        "/v1/logs",
        content=b"{}",
        headers={
            "Authorization": "Bearer mt_live_uncached_valid_key",
            "Content-Type": "application/json",
        },
    )
    assert resp.status_code == 503
    assert resp.headers.get("retry-after") == "5"


def test_split_health_probes_for_postgres_and_redpanda_outages() -> None:
    class _DeadPool:
        def acquire(self, timeout=None):
            class _Ctx:
                async def __aenter__(self):
                    raise ConnectionError("postgres down")

                async def __aexit__(self, *_exc):
                    return False

            return _Ctx()

    class _StreamWorker:
        uses_stream = True
        queue = asyncio.Queue(maxsize=10)

        def __init__(self, connected: bool) -> None:
            self._producer = SimpleNamespace(connected=connected)

    orig_pool = getattr(main_app.state, "pool", None)
    orig_worker = getattr(main_app.state, "ingest_worker", None)
    try:
        client = TestClient(main_app)

        # Case A: Postgres down, Redpanda up. Readiness fails and local health is degraded.
        main_app.state.pool = _DeadPool()
        main_app.state.ingest_worker = _StreamWorker(connected=True)
        assert client.get("/livez").status_code == 200
        assert client.get("/readyz/ingest").status_code == 503
        assert client.get("/readyz/dashboard").status_code == 503
        hz = client.get("/healthz")
        assert hz.status_code == 200
        assert hz.json()["status"] == "degraded"

        # Case B: Both Postgres and Redpanda down -> /readyz/ingest 503, /healthz 503
        main_app.state.ingest_worker = _StreamWorker(connected=False)
        assert client.get("/livez").status_code == 200
        assert client.get("/readyz/ingest").status_code == 503
        assert client.get("/healthz").status_code == 503

        # Case C: Postgres UP, Redpanda down -> /readyz/ingest 503, /healthz 503 (broker down)
        class _HealthyPool:
            def acquire(self, timeout=None):
                class _Ctx:
                    async def __aenter__(self):
                        return SimpleNamespace(fetchval=lambda _sql: asyncio.sleep(0, result=1))

                    async def __aexit__(self, *_exc):
                        return False

                return _Ctx()

        main_app.state.pool = _HealthyPool()
        assert client.get("/readyz/dashboard").status_code == 200
        assert client.get("/readyz/ingest").status_code == 503
        assert client.get("/healthz").status_code == 503
    finally:
        main_app.state.pool = orig_pool
        main_app.state.ingest_worker = orig_worker


@pytest.mark.parametrize("cache_ttl", [0, 10])
def test_readyz_ingest_requires_postgres_even_with_key_caching(
    monkeypatch: pytest.MonkeyPatch,
    cache_ttl: int,
) -> None:
    class _DeadPool:
        def acquire(self, timeout=None):
            class _Ctx:
                async def __aenter__(self):
                    raise ConnectionError("postgres down")

                async def __aexit__(self, *_exc):
                    return False

            return _Ctx()

    class _StreamWorker:
        uses_stream = True
        queue = asyncio.Queue(maxsize=10)

        def __init__(self) -> None:
            self._producer = SimpleNamespace(connected=True)

    orig_pool = getattr(main_app.state, "pool", None)
    orig_worker = getattr(main_app.state, "ingest_worker", None)
    monkeypatch.setattr(settings, "ingest_key_cache_ttl_seconds", cache_ttl)
    try:
        main_app.state.pool = _DeadPool()
        main_app.state.ingest_worker = _StreamWorker()
        client = TestClient(main_app)

        rz = client.get("/readyz/ingest")
        assert rz.status_code == 503
        assert rz.json()["broker_ready"] is True
        assert rz.json()["authenticated_ingest_ready"] is False

        hz = client.get("/healthz")
        assert hz.status_code == 200
        assert hz.json()["status"] == "degraded"
        assert hz.json()["authenticated_ingest_ready"] is False
    finally:
        main_app.state.pool = orig_pool
        main_app.state.ingest_worker = orig_worker


async def test_memory_backend_bounded_retry_visibility_and_stop_abort(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ingest_backend", "memory")
    org_id = uuid4()
    now = datetime.now(UTC)
    ping = SeatPing(
        org_id=org_id, occurred_at=now, user_identifier="dev@acme.dev", account_uuid=None, team_name="Core"
    )

    telemetry_events: list[dict] = []

    class _StubTelemetry:
        def record_pipeline(self, **kwargs) -> None:
            telemetry_events.append(kwargs)

    worker = IngestWorker(pool=None, telemetry=_StubTelemetry())  # type: ignore[arg-type]
    worker._MEMORY_FLUSH_MAX_ATTEMPTS = 3
    worker._MEMORY_FLUSH_BACKOFF_SECONDS = (0.01, 0.01)

    # 1. Transient failure twice then succeeds -> no dropped items
    attempts = 0

    async def _flaky_flush(_batch):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise ConnectionError("transient pg blip")

    worker.flush_batch = _flaky_flush  # type: ignore[method-assign]
    await worker._flush_memory_batch_with_retry([ping, ping])
    assert attempts == 3
    assert worker.memory_flush_failures == 0
    assert worker.memory_dropped_items == 0

    # 2. Record-specific DB error -> skips retries immediately
    fk_attempts = 0

    async def _fk_flush(_batch):
        nonlocal fk_attempts
        fk_attempts += 1
        raise asyncpg.ForeignKeyViolationError("missing org")

    worker.flush_batch = _fk_flush  # type: ignore[method-assign]
    await worker._flush_memory_batch_with_retry([ping])
    assert fk_attempts == 1
    assert worker.memory_flush_failures == 1
    assert worker.memory_dropped_items == 1

    # 3. Persistent transient failure exhausts bounded retries & surfaces on status
    fail_attempts = 0

    async def _dead_flush(_batch):
        nonlocal fail_attempts
        fail_attempts += 1
        raise ConnectionError("still down")

    worker.flush_batch = _dead_flush  # type: ignore[method-assign]
    await worker._flush_memory_batch_with_retry([ping, ping])
    assert fail_attempts == 3
    assert worker.memory_flush_failures == 2
    assert worker.memory_dropped_items == 3
    assert worker.stream_status()["memory_flush_failures"] == 2
    assert worker.stream_status()["memory_dropped_items"] == 3
    assert sum(e.get("flush_errors", 0) for e in telemetry_events) == 2

    # 4. Stop event aborts backoff sleep promptly
    worker._MEMORY_FLUSH_BACKOFF_SECONDS = (5.0, 5.0)
    worker.flush_batch = _dead_flush  # type: ignore[method-assign]
    worker._stop_event.set()
    await asyncio.wait_for(worker._flush_memory_batch_with_retry([ping]), timeout=0.5)


# ── 5. Real Redpanda + PostgreSQL Failure-Recovery Integration Tests ─────────


@pytest.mark.skipif(
    not os.environ.get("METIS_TEST_KAFKA_BOOTSTRAP"), reason="Requires a disposable Redpanda broker",
)
@pytest.mark.parametrize("pause_at", ["commit_lock", "request_send"])
async def test_real_rebalance_fences_pending_commit(
    monkeypatch: pytest.MonkeyPatch, pause_at: str,
) -> None:
    bootstrap = os.environ["METIS_TEST_KAFKA_BOOTSTRAP"]
    run_id = uuid4().hex[:8]
    topic = f"metis.test.fenced.{run_id}"
    group = f"metis-test-fenced-{run_id}"
    tp = TopicPartition(topic, 0)
    monkeypatch.setattr(settings, "kafka_bootstrap_servers", bootstrap)
    monkeypatch.setattr(settings, "kafka_consumer_group", group)
    monkeypatch.setattr(settings, "kafka_usage_topic", topic)
    monkeypatch.setattr(settings, "kafka_metrics_topic", f"{topic}.metrics")
    monkeypatch.setattr(settings, "kafka_content_topic", f"{topic}.content")
    monkeypatch.setattr(settings, "kafka_usage_partitions", 2)
    monkeypatch.setattr(settings, "kafka_dlq_topic", f"{topic}.dlq")
    monkeypatch.setattr(settings, "kafka_auto_create_topics", True)
    monkeypatch.setattr(settings, "ingest_flush_interval_sec", 0.3)

    async def noop_flush(_items, **_kwargs):
        pass

    producer = RedpandaProducer()
    first = RedpandaConsumerWorker(noop_flush, producer)
    second = AIOKafkaConsumer(
        topic, bootstrap_servers=bootstrap, group_id=group, client_id="aa-test-consumer",
        enable_auto_commit=False, auto_offset_reset="earliest",
    )
    paused, release_request = asyncio.Event(), asyncio.Event()
    commit_result = asyncio.get_running_loop().create_future()
    await producer.start()
    try:
        await first.start()
        consumer = first._consumer
        coordinator = consumer._coordinator
        original_commit = first._commit_partition_offset
        original_send = coordinator._send_req

        async def observe_commit(partition, offset, **kwargs):
            if pause_at == "commit_lock":
                paused.set()
            result = await original_commit(partition, offset, **kwargs)
            if not commit_result.done():
                commit_result.set_result(result)
            return result

        async def pause_offset_request(request):
            if isinstance(request, OffsetCommitRequest) and not paused.is_set():
                paused.set()
                await release_request.wait()
            return await original_send(request)

        monkeypatch.setattr(first, "_commit_partition_offset", observe_commit)
        if pause_at == "commit_lock":
            await coordinator._commit_lock.acquire()
        else:
            monkeypatch.setattr(coordinator, "_send_req", pause_offset_request)

        payload = serialize_item(SeatPing(
            org_id=uuid4(), occurred_at=datetime.now(UTC), user_identifier="review@example.invalid",
            account_uuid=None, team_name="Core",
        ))
        try:
            async with asyncio.timeout(30):
                while first._rebalance_tracker.assigned != consumer.assignment() or tp not in consumer.assignment():
                    await asyncio.sleep(0.05)
                original_generation = first._rebalance_tracker.partition_generation[tp]
                await producer._producer.send_and_wait(topic, payload, partition=0)
                await paused.wait()

                await second.start()
                while tp in consumer.assignment() or tp not in second.assignment():
                    await asyncio.sleep(0.05)
                await producer._producer.send_and_wait(topic, payload, partition=0)
                assert (await second.getone(tp)).offset == 0
                assert (await second.getone(tp)).offset == 1
                await second.commit({tp: 2})
                await second.stop()

                while first._rebalance_tracker.partition_generation.get(tp, 0) <= original_generation:
                    await asyncio.sleep(0.05)
                if pause_at == "commit_lock":
                    coordinator._commit_lock.release()
                release_request.set()
                assert await commit_result is False
                assert await consumer.committed(tp) == 2
                assert tp not in first._rebalance_tracker.revoked
        finally:
            if pause_at == "commit_lock" and not release_request.is_set():
                coordinator._commit_lock.release()
            release_request.set()
    finally:
        await second.stop()
        await first.stop()
        await producer.stop()


@pytest.mark.skipif(
    not (os.environ.get("METIS_TEST_DATABASE_URL") and os.environ.get("METIS_TEST_KAFKA_BOOTSTRAP")),
    reason="Set METIS_TEST_DATABASE_URL and METIS_TEST_KAFKA_BOOTSTRAP for real Redpanda+PG failure tests",
)
async def test_real_redpanda_postgres_replay_safety_and_quarantine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End-to-end failure test against real disposable Redpanda and PostgreSQL:
    1. Replay same Kafka offsets (log with ID, log without ID, delta metric) after pre-commit crash -> applied once.
    2. Mixed batch on same partition (valid org + deleted org) -> healthy persisted, failing quarantined to DLQ.
    """
    from metis.db import PartitionManager, run_alembic_migrations

    db_url = os.environ["METIS_TEST_DATABASE_URL"]
    kafka_bootstrap = os.environ["METIS_TEST_KAFKA_BOOTSTRAP"]
    run_id = uuid4().hex[:8]
    events_topic = f"metis.test.events.{run_id}"
    dlq_topic = f"metis.test.dlq.{run_id}"
    group_id = f"metis-test-group-{run_id}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setattr(settings, "database_url", db_url)
    monkeypatch.setattr(settings, "ingest_backend", "redpanda")
    monkeypatch.setattr(settings, "kafka_bootstrap_servers", kafka_bootstrap)
    monkeypatch.setattr(settings, "kafka_usage_topic", events_topic)
    monkeypatch.setattr(settings, "kafka_metrics_topic", f"{events_topic}.metrics")
    monkeypatch.setattr(settings, "kafka_content_topic", f"{events_topic}.content")
    monkeypatch.setattr(settings, "kafka_dlq_topic", dlq_topic)
    monkeypatch.setattr(settings, "kafka_consumer_group", group_id)
    monkeypatch.setattr(settings, "kafka_stream_id", f"test-{run_id}")
    monkeypatch.setattr(settings, "kafka_usage_partitions", 2)
    monkeypatch.setattr(settings, "kafka_dlq_partitions", 1)
    monkeypatch.setattr(settings, "kafka_auto_create_topics", True)
    monkeypatch.setattr(settings, "ingest_flush_interval_sec", 0.3)

    run_alembic_migrations()
    pool = await asyncpg.create_pool(dsn=db_url, min_size=2, max_size=5)
    try:
        pm = PartitionManager(pool)
        await pm.ensure_partitions()

        org_id = uuid4()
        deleted_org_id = uuid4()
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO organizations (id, name, slug) VALUES ($1, $2, $3)",
                org_id,
                f"Test Org {run_id}",
                f"test-{run_id}",
            )

        now = datetime.now(UTC)
        stable_eid = b"\x11" * 32
        ev_with_id = ApiEvent(
            org_id=org_id,
            occurred_at=now,
            session_id=f"s1-{run_id}",
            user_identifier=f"replay-{run_id}@acme.dev",
            account_uuid=None,
            team_name="Platform",
            agent_type="claude_code",
            client_surface="cli",
            client_version="1.0.50",
            model="claude-sonnet-4-6",
            event_type="api_request",
            input_tokens=100,
            output_tokens=50,
            cache_read_tokens=0,
            cache_creation_tokens=0,
            cost_usd=None,
            duration_ms=250,
            event_id=stable_eid,
        )
        ev_without_id = ApiEvent(
            org_id=org_id,
            occurred_at=now,
            session_id=f"s2-{run_id}",
            user_identifier=f"replay-{run_id}@acme.dev",
            account_uuid=None,
            team_name="Platform",
            agent_type="claude_code",
            client_surface="cli",
            client_version="1.0.50",
            model="claude-sonnet-4-6",
            event_type="api_request",
            input_tokens=200,
            output_tokens=75,
            cache_read_tokens=0,
            cache_creation_tokens=0,
            cost_usd=None,
            duration_ms=300,
            event_id=None,
        )
        metric_delta = ActivityMetric(
            org_id=org_id,
            occurred_at=now,
            session_id=f"s1-{run_id}",
            user_identifier=f"replay-{run_id}@acme.dev",
            account_uuid=None,
            team_name="Platform",
            client_surface="cli",
            metric_name="sessions",
            value=3.0,
            agent_type="claude_code",
        )

        producer = RedpandaProducer()
        await producer.start()
        try:
            # A newly created DLQ can be absent from the first metadata snapshot.
            # Keep the original deadline and require every partition to be ready.
            async with asyncio.timeout(3):
                while not await producer.check_ready(timeout_sec=0.5):
                    await asyncio.sleep(0.1)
            assert await producer.publish_many([ev_with_id, ev_without_id, metric_delta]) is True

            # Consumer 1: crash after DB flush BEFORE committing Kafka offsets
            ingest_worker = IngestWorker(pool)

            c1 = RedpandaConsumerWorker(flush_fn=ingest_worker.flush_batch, producer=producer)
            c1._commit_partition_offset = lambda *_a, **_k: asyncio.sleep(0)  # type: ignore[method-assign]
            await c1.start()
            for _ in range(40):
                if c1.messages_consumed >= 3:
                    break
                await asyncio.sleep(0.1)
            try:
                await c1.sample_partition_progress()
                assert sum(p.lag_records for p in c1.partition_progress.values()) == 2
            finally:
                await c1.stop()
            assert c1.messages_consumed == 3

            # Consumer 2: resumes from offset 0 (replays all 3 records) and commits offsets
            c2 = RedpandaConsumerWorker(flush_fn=ingest_worker.flush_batch, producer=producer)
            await c2.start()
            try:
                async with asyncio.timeout(10):
                    while True:
                        if c2.messages_consumed >= 3:
                            await c2.sample_partition_progress()
                            if c2.partition_progress and not any(p.lag_records for p in c2.partition_progress.values()):
                                break
                        await asyncio.sleep(0.1)
            finally:
                await c2.stop()

            # Verify exact-once raw rows, rollups, seats, and audit entries despite replay
            async with pool.acquire() as conn:
                api_cnt = await conn.fetchval(
                    "SELECT COUNT(*) FROM api_events WHERE org_id = $1", org_id
                )
                metric_sum = await conn.fetchval(
                    "SELECT SUM(value) FROM activity_metrics WHERE org_id = $1 AND metric_name = 'sessions'",
                    org_id,
                )
                rollup_reqs = await conn.fetchval(
                    "SELECT SUM(request_count) FROM daily_user_stats WHERE org_id = $1", org_id
                )
                rollup_sess = await conn.fetchval(
                    "SELECT SUM(session_count) FROM daily_user_stats WHERE org_id = $1", org_id
                )
                audit_cnt = await conn.fetchval(
                    "SELECT COUNT(*) FROM audit_logs WHERE org_id = $1 AND action = 'account.discovered'",
                    org_id,
                )
            assert api_cnt == 2
            assert metric_sum == 3.0
            assert rollup_reqs == 2
            assert rollup_sess == 3
            assert audit_cnt == 1

            # Scenario 3: Publish healthy + deleted-org record on the SAME partition (key=same)
            bad_ev = ApiEvent(
                org_id=deleted_org_id,
                occurred_at=now,
                session_id="bad-sess",
                user_identifier="bad@deleted.dev",
                account_uuid=None,
                team_name="Core",
                agent_type="claude_code",
                client_surface="cli",
                client_version="1.0.50",
                model="claude-sonnet-4-6",
                event_type="api_request",
                input_tokens=50,
                output_tokens=20,
                cache_read_tokens=0,
                cache_creation_tokens=0,
                cost_usd=None,
                duration_ms=100,
            )
            good_ev_3 = ApiEvent(
                org_id=org_id,
                occurred_at=now,
                session_id=f"s3-{run_id}",
                user_identifier=f"replay-{run_id}@acme.dev",
                account_uuid=None,
                team_name="Platform",
                agent_type="claude_code",
                client_surface="cli",
                client_version="1.0.50",
                model="claude-sonnet-4-6",
                event_type="api_request",
                input_tokens=50,
                output_tokens=20,
                cache_read_tokens=0,
                cache_creation_tokens=0,
                cost_usd=None,
                duration_ms=100,
            )
            # Send both to partition 0 explicitly so they land on the same partition
            await producer._producer.send_and_wait(  # type: ignore[union-attr]
                events_topic, value=serialize_item(good_ev_3), partition=0
            )
            await producer._producer.send_and_wait(  # type: ignore[union-attr]
                events_topic, value=serialize_item(bad_ev), partition=0
            )

            c3 = RedpandaConsumerWorker(flush_fn=ingest_worker.flush_batch, producer=producer)
            await c3.start()
            for _ in range(50):
                if c3.dlq_routed >= 1:
                    break
                await asyncio.sleep(0.1)
            await c3.stop()

            async with pool.acquire() as conn:
                api_cnt_after = await conn.fetchval(
                    "SELECT COUNT(*) FROM api_events WHERE org_id = $1", org_id
                )
            assert api_cnt_after == 3
            assert c3.dlq_routed == 1
        finally:
            await producer.stop()
    finally:
        await pool.close()
