from __future__ import annotations

import asyncio
import json
import ssl
import zlib
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import asyncpg
import pytest
from aiokafka.errors import KafkaError
from aiokafka.structs import TopicPartition

from metis.config import settings
from metis.ingest.stream import (
    _BATCH_MAGIC,
    _MAX_STREAM_BATCH_BYTES,
    RedpandaConsumerWorker,
    RedpandaProducer,
    StreamRecordTooLargeError,
    StreamTopicIdentityError,
    _kafka_security_kwargs,
    _verify_record,
    deserialize_batch,
    deserialize_item,
    prepare_stream_item,
    serialize_batch,
    serialize_item,
    topic_for_item,
)
from metis.ingest.worker import IngestWorker
from metis.models import (
    ActivityMetric,
    ApiEvent,
    ContentCapture,
    GenAiMetricPoint,
    SeatPing,
    StreamSource,
    ToolEvent,
)


def test_stream_roundtrip_all_ingest_item_types() -> None:
    org_id = uuid4()
    ts = datetime(2026, 11, 29, 10, 0, 0, tzinfo=UTC)
    items = [
        ApiEvent(
            org_id=org_id,
            occurred_at=ts,
            session_id="sess-1",
            user_identifier="dev@acme.dev",
            account_uuid="acct-1",
            team_name="Platform",
            agent_type="claude_code",
            client_surface="cli",
            client_version="1.0.50",
            model="claude-opus-4-6",
            event_type="api_request",
            input_tokens=1200,
            output_tokens=600,
            cache_read_tokens=4000,
            cache_creation_tokens=500,
            cost_usd=Decimal("0.042500"),
            duration_ms=1850,
            status_code=200,
            error_type=None,
            reasoning_tokens=280,
            event_id=b"\x01" * 32,
        ),
        ToolEvent(
            org_id=org_id,
            occurred_at=ts,
            session_id="sess-1",
            user_identifier="dev@acme.dev",
            account_uuid="acct-1",
            team_name="Platform",
            client_surface="cli",
            tool_name="MCP:github",
            decision="accept",
            success=True,
            duration_ms=210,
            agent_type="claude_code",
            event_id=b"\xaa" * 32,
        ),
        ActivityMetric(
            org_id=org_id,
            occurred_at=ts,
            session_id="sess-1",
            user_identifier="dev@acme.dev",
            account_uuid="acct-1",
            team_name="Platform",
            client_surface="cli",
            metric_name="loc_added",
            value=84.0,
            agent_type="claude_code",
            event_id=None,
        ),
        SeatPing(
            org_id=org_id,
            occurred_at=ts,
            user_identifier="dev@acme.dev",
            account_uuid=None,
            team_name="Platform",
            event_id=None,
        ),
    ]

    for original in items:
        encoded = serialize_item(original)
        assert b"prompt" not in encoded
        assert b"response" not in encoded
        decoded = deserialize_item(encoded)
        assert decoded == original


def test_deserialize_rejects_unknown_kind() -> None:
    with pytest.raises(ValueError, match="Unknown stream event kind"):
        deserialize_item(
            b'{"kind":"bogus","org_id":"11111111-1111-1111-1111-111111111111","occurred_at":"2026-11-29T00:00:00+00:00"}'
        )


async def test_redpanda_producer_partitions_by_org_id_and_publishes_dlq() -> None:
    sent: list[tuple[str, bytes, bytes | None]] = []
    dlq_sent: list[tuple[str, bytes, list[tuple[str, bytes]]]] = []

    class _FakeAioProducer:
        async def send(self, topic: str, *, value: bytes, key: bytes | None = None, headers=None):
            sent.append((topic, value, key))
            fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            fut.set_result(None)
            return fut

        async def send_and_wait(self, topic: str, *, value: bytes, headers=None):
            dlq_sent.append((topic, value, list(headers or [])))

    producer = RedpandaProducer()
    producer._producer = _FakeAioProducer()  # type: ignore[assignment]
    producer.connected = True

    org_id = uuid4()
    ping = SeatPing(
        org_id=org_id,
        occurred_at=datetime.now(UTC),
        user_identifier="dev@acme.dev",
        account_uuid=None,
        team_name="Core",
    )
    ok = await producer.publish_many([ping])
    assert ok is True
    assert producer.messages_published == 1
    assert len(sent) == 1
    assert sent[0][2] == str(org_id).encode("utf-8")

    await producer.publish_dlq(
        b"bad-payload",
        error_type="deserialize:JSONDecodeError",
        source_topic="metis.otlp.events",
        source_partition=0,
        source_offset=42,
    )
    assert producer.dlq_published == 1
    assert b"bad-payload" not in dlq_sent[0][1]
    assert json.loads(dlq_sent[0][1])["payload_omitted"] is True


async def test_redpanda_consumer_routes_malformed_and_commits_valid() -> None:
    org_id = uuid4()
    valid_bytes = serialize_item(
        SeatPing(
            org_id=org_id,
            occurred_at=datetime.now(UTC),
            user_identifier="dev@acme.dev",
            account_uuid=None,
            team_name="Platform",
        )
    )
    rec_valid = SimpleNamespace(
        topic="metis.otlp.events", partition=0, offset=1, value=valid_bytes
    )
    rec_bad = SimpleNamespace(
        topic="metis.otlp.events", partition=0, offset=2, value=b"{not-json"
    )

    flushed_batches: list[list] = []
    committed = 0
    dlq_calls: list[tuple[bytes, str]] = []

    class _FakeProducer:
        async def publish_dlq(self, raw_value: bytes, *, error_type: str, **_kwargs) -> bool:
            dlq_calls.append((raw_value, error_type))
            return True

    class _FakeConsumer:
        def __init__(self) -> None:
            self._polled = False

        async def getmany(self, **_kwargs):
            if not self._polled:
                self._polled = True
                return {("metis.otlp.events", 0): [rec_valid, rec_bad]}
            worker._stop_event.set()
            return {}

        async def commit_partition(self, _partition, _offset: int) -> bool:
            nonlocal committed
            committed += 1
            return True

    async def _flush(items: list) -> None:
        flushed_batches.append(list(items))

    worker = RedpandaConsumerWorker(flush_fn=_flush, producer=_FakeProducer())  # type: ignore[arg-type]
    worker._consumer = _FakeConsumer()  # type: ignore[assignment]
    await worker._run()

    assert len(flushed_batches) == 1
    assert len(flushed_batches[0]) == 1
    assert worker.messages_consumed == 1
    assert worker.dlq_routed == 1
    assert len(dlq_calls) == 1
    assert dlq_calls[0][1].startswith("deserialize:")
    assert committed == 1


def _base_api_payload(**overrides: object) -> bytes:
    payload: dict[str, object] = {
        "kind": "api_event",
        "org_id": str(uuid4()),
        "occurred_at": "2026-11-29T10:00:00+00:00",
        "session_id": "sess-1",
        "user_identifier": "dev@acme.dev",
        "account_uuid": "acct-1",
        "team_name": "Platform",
        "agent_type": "claude_code",
        "client_surface": "cli",
        "client_version": "1.0.50",
        "model": "claude-opus-4-6",
        "event_type": "api_request",
        "input_tokens": 100,
        "output_tokens": 50,
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
        "cost_usd": "0.01",
        "duration_ms": 500,
        "status_code": 200,
        "error_type": None,
        "reasoning_tokens": 0,
        "event_id": (b"\x01" * 32).hex(),
    }
    payload.update(overrides)
    return json.dumps(payload).encode("utf-8")


def test_deserialize_validation_rejects_malformed_fields() -> None:
    # 4-byte event_id (must be 32 bytes)
    with pytest.raises(ValueError, match="event_id"):
        deserialize_item(_base_api_payload(event_id="01020304"))

    # Negative tokens
    with pytest.raises(ValueError, match="input_tokens"):
        deserialize_item(_base_api_payload(input_tokens=-1))

    # Negative cost
    with pytest.raises(ValueError, match="cost_usd"):
        deserialize_item(_base_api_payload(cost_usd="-0.05"))

    # Bool tokens rejected
    with pytest.raises(TypeError, match="input_tokens"):
        deserialize_item(_base_api_payload(input_tokens=True))

    # NaN and Infinity metric values rejected
    for bad_val in ("NaN", "Infinity", "-Infinity"):
        raw = (
            '{"kind":"activity_metric","org_id":"11111111-1111-1111-1111-111111111111",'
            '"occurred_at":"2026-11-29T10:00:00+00:00","session_id":"s1",'
            '"user_identifier":"dev@acme.dev","team_name":"Core","client_surface":"cli",'
            f'"metric_name":"loc_added","value":{bad_val},"agent_type":"claude_code"}}'
        ).encode()
        with pytest.raises(ValueError, match="ActivityMetric.value"):
            deserialize_item(raw)


async def test_consumer_transient_db_error_preserves_records_and_seeks_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fast_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr("metis.ingest.stream.asyncio.sleep", _fast_sleep)
    monkeypatch.setattr(settings, "stream_max_retries", 2)

    valid_bytes = serialize_item(
        SeatPing(
            org_id=uuid4(),
            occurred_at=datetime.now(UTC),
            user_identifier="dev@acme.dev",
            account_uuid=None,
            team_name="Platform",
        )
    )
    tp = ("metis.otlp.events", 0)
    rec = SimpleNamespace(topic="metis.otlp.events", partition=0, offset=10, value=valid_bytes)

    dlq_calls: list[bytes] = []
    seeks: list[tuple[object, int]] = []
    committed = 0
    flush_attempts = 0

    class _FakeProducer:
        async def publish_dlq(self, raw_value: bytes, **_kwargs) -> bool:
            dlq_calls.append(raw_value)
            return True

    class _FakeConsumer:
        def __init__(self) -> None:
            self._polls = 0

        async def getmany(self, **_kwargs):
            self._polls += 1
            if self._polls == 1:
                return {tp: [rec]}
            worker._stop_event.set()
            return {}

        def seek(self, partition: object, offset: int) -> None:
            seeks.append((partition, offset))

        async def commit_partition(self, _partition, _offset: int) -> bool:
            nonlocal committed
            committed += 1
            return True

    async def _failing_flush(_items: list) -> None:
        nonlocal flush_attempts
        flush_attempts += 1
        raise ConnectionError("db unreachable")

    worker = RedpandaConsumerWorker(flush_fn=_failing_flush, producer=_FakeProducer())  # type: ignore[arg-type]
    worker._consumer = _FakeConsumer()  # type: ignore[assignment]
    await worker._run()

    assert flush_attempts == 2
    assert dlq_calls == []
    assert worker.dlq_routed == 0
    assert committed == 0
    assert seeks == [(tp, 10)]


@pytest.mark.parametrize("dlq_ok", [True, False])
async def test_consumer_permanent_db_error_dlq_and_commit_behavior(
    monkeypatch: pytest.MonkeyPatch,
    dlq_ok: bool,
) -> None:
    async def _fast_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr("metis.ingest.stream.asyncio.sleep", _fast_sleep)
    monkeypatch.setattr(settings, "stream_max_retries", 2)

    valid_bytes = serialize_item(
        SeatPing(
            org_id=uuid4(),
            occurred_at=datetime.now(UTC),
            user_identifier="dev@acme.dev",
            account_uuid=None,
            team_name="Platform",
        )
    )
    tp = ("metis.otlp.events", 0)
    rec = SimpleNamespace(topic="metis.otlp.events", partition=0, offset=25, value=valid_bytes)

    dlq_calls: list[tuple[bytes, str]] = []
    seeks: list[tuple[object, int]] = []
    committed = 0
    flush_attempts = 0

    class _FakeProducer:
        async def publish_dlq(self, raw_value: bytes, *, error_type: str, **_kwargs) -> bool:
            dlq_calls.append((raw_value, error_type))
            return dlq_ok

    class _FakeConsumer:
        def __init__(self) -> None:
            self._polls = 0

        async def getmany(self, **_kwargs):
            self._polls += 1
            if self._polls == 1:
                return {tp: [rec]}
            worker._stop_event.set()
            return {}

        def seek(self, partition: object, offset: int) -> None:
            seeks.append((partition, offset))

        async def commit_partition(self, _partition, _offset: int) -> bool:
            nonlocal committed
            committed += 1
            return True

    async def _permanent_fail(_items: list) -> None:
        nonlocal flush_attempts
        flush_attempts += 1
        raise asyncpg.CheckViolationError("constraint violation")

    worker = RedpandaConsumerWorker(flush_fn=_permanent_fail, producer=_FakeProducer())  # type: ignore[arg-type]
    worker._consumer = _FakeConsumer()  # type: ignore[assignment]
    await worker._run()

    assert flush_attempts == 1
    assert len(dlq_calls) == 1
    assert dlq_calls[0][1] == "flush:CheckViolationError"
    if dlq_ok:
        assert worker.dlq_routed == 1
        assert committed == 1
        assert seeks == []
    else:
        assert worker.dlq_routed == 0
        assert committed == 0
        assert seeks == [(tp, 25)]


async def test_ingest_worker_stream_status_dlq_count_and_publish_no_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ingest_backend", "redpanda")
    monkeypatch.setattr(settings, "metis_run_mode", "all")

    worker = IngestWorker(pool=None)  # type: ignore[arg-type]
    assert worker.uses_stream is True

    # When uses_stream=True and _producer is None, publish_many returns False (no memory fallback)
    ping = SeatPing(
        org_id=uuid4(),
        occurred_at=datetime.now(UTC),
        user_identifier="dev@acme.dev",
        account_uuid=None,
        team_name="Core",
    )
    assert await worker.publish_many([ping]) is False
    assert worker.queue.qsize() == 0

    # stream_status reports exact dlq_count from producer without double-counting consumer.dlq_routed
    fake_producer = RedpandaProducer()
    fake_producer.connected = True
    fake_producer.dlq_published = 3
    fake_consumer = RedpandaConsumerWorker(
        flush_fn=worker.flush_batch,
        producer=fake_producer,
    )
    fake_consumer.connected = True
    fake_consumer.dlq_routed = 3
    worker._producer = fake_producer
    worker._consumer = fake_consumer

    status = worker.stream_status()
    assert status["dlq_count"] == 3


def test_kafka_security_kwargs_protocols(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "kafka_security_protocol", "PLAINTEXT")
    monkeypatch.setattr(settings, "kafka_sasl_mechanism", "")
    assert _kafka_security_kwargs() == {}

    monkeypatch.setattr(settings, "kafka_security_protocol", "SSL")
    ssl_kwargs = _kafka_security_kwargs()
    assert ssl_kwargs["security_protocol"] == "SSL"
    assert isinstance(ssl_kwargs["ssl_context"], ssl.SSLContext)
    assert "sasl_mechanism" not in ssl_kwargs

    monkeypatch.setattr(settings, "kafka_security_protocol", "SASL_SSL")
    monkeypatch.setattr(settings, "kafka_sasl_mechanism", "SCRAM-SHA-256")
    monkeypatch.setattr(settings, "kafka_sasl_username", "metis-user")
    monkeypatch.setattr(settings, "kafka_sasl_password", "s3cr3t")
    sasl_kwargs = _kafka_security_kwargs()
    assert sasl_kwargs["security_protocol"] == "SASL_SSL"
    assert isinstance(sasl_kwargs["ssl_context"], ssl.SSLContext)
    assert sasl_kwargs["sasl_mechanism"] == "SCRAM-SHA-256"
    assert sasl_kwargs["sasl_plain_username"] == "metis-user"
    assert sasl_kwargs["sasl_plain_password"] == "s3cr3t"


async def test_redpanda_producer_connected_flag_flips_on_error_and_recovery() -> None:
    should_fail = True

    class _FlakyAioProducer:
        async def send(self, _topic: str, *, value: bytes, key: bytes | None = None, headers=None):
            if should_fail:
                raise KafkaError("broker unavailable")
            fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            fut.set_result(None)
            return fut

    producer = RedpandaProducer()
    producer._producer = _FlakyAioProducer()  # type: ignore[assignment]
    producer.connected = True

    ping = SeatPing(
        org_id=uuid4(),
        occurred_at=datetime.now(UTC),
        user_identifier="dev@acme.dev",
        account_uuid=None,
        team_name="Core",
    )

    assert await producer.publish_many([ping]) is False
    assert producer.connected is False

    should_fail = False
    assert await producer.publish_many([ping]) is True
    assert producer.connected is True
    assert producer.messages_published == 1


async def test_consumer_mixed_batch_transient_db_error_does_not_spam_dlq(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fast_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr("metis.ingest.stream.asyncio.sleep", _fast_sleep)
    monkeypatch.setattr(settings, "stream_max_retries", 2)

    valid_bytes = serialize_item(
        SeatPing(
            org_id=uuid4(),
            occurred_at=datetime.now(UTC),
            user_identifier="dev@acme.dev",
            account_uuid=None,
            team_name="Platform",
        )
    )
    tp = ("metis.otlp.events", 0)
    rec_bad = SimpleNamespace(topic="metis.otlp.events", partition=0, offset=1, value=b"{bad-json")
    rec_good = SimpleNamespace(topic="metis.otlp.events", partition=0, offset=2, value=valid_bytes)

    dlq_calls: list[bytes] = []
    seeks: list[tuple[object, int]] = []

    class _FakeProducer:
        async def publish_dlq(self, raw_value: bytes, **_kwargs) -> bool:
            dlq_calls.append(raw_value)
            return True

    class _FakeConsumer:
        def __init__(self) -> None:
            self._polls = 0

        async def getmany(self, **_kwargs):
            self._polls += 1
            if self._polls == 1:
                return {tp: [rec_bad, rec_good]}
            worker._stop_event.set()
            return {}

        def seek(self, partition: object, offset: int) -> None:
            seeks.append((partition, offset))

        async def commit_partition(self, _partition, _offset: int) -> bool:
            raise AssertionError("commit must not be called on transient DB error")

    async def _transient_db_fail(_items: list) -> None:
        raise ConnectionError("postgres restarting")

    worker = RedpandaConsumerWorker(flush_fn=_transient_db_fail, producer=_FakeProducer())  # type: ignore[arg-type]
    worker._consumer = _FakeConsumer()  # type: ignore[assignment]
    await worker._run()

    assert dlq_calls == []
    assert seeks == [(tp, 1)]


def test_ingest_rejection_status_distinguishes_stream_503_from_memory_429() -> None:
    from metis.ingest.router import _ingest_rejection

    stream_status, _, stream_headers = _ingest_rejection(SimpleNamespace(uses_stream=True))  # type: ignore[arg-type]
    memory_status, _, memory_headers = _ingest_rejection(SimpleNamespace(uses_stream=False))  # type: ignore[arg-type]
    assert stream_status == 503
    assert stream_headers.get("Retry-After") == "5"
    assert memory_status == 429
    assert memory_headers.get("Retry-After") == "5"


def test_topic_for_item_and_batch_envelope_roundtrip(monkeypatch: pytest.MonkeyPatch) -> None:
    org_id = uuid4()
    ts = datetime.now(UTC)
    ping = SeatPing(org_id=org_id, occurred_at=ts, user_identifier="dev@acme.dev", account_uuid=None, team_name="Core")
    tool = ToolEvent(
        org_id=org_id, occurred_at=ts, session_id="s1", user_identifier="dev@acme.dev",
        account_uuid=None, team_name="Core", client_surface="cli", tool_name="bash",
        decision="accept", success=True, duration_ms=10, agent_type="claude_code",
    )
    metric = ActivityMetric(
        org_id=org_id, occurred_at=ts, session_id="s1", user_identifier="dev@acme.dev",
        account_uuid=None, team_name="Core", client_surface="cli", metric_name="loc_added",
        value=12.0, agent_type="claude_code",
    )
    genai_pt = GenAiMetricPoint(
        org_id=org_id, occurred_at=ts, started_at=ts, series_id=b"\x01" * 32,
        agent_type="codex", team_name="Core", model="gpt-5", metric_name="latency_turn",
        source_metric="codex.turn.e2e_duration_ms", cumulative=False, total=100.0,
        bounds=(50.0, 200.0), bucket_counts=(0, 1, 0), event_id=b"\x02" * 32,
    )

    assert topic_for_item(ping) == settings.kafka_usage_topic
    assert topic_for_item(tool) == settings.kafka_usage_topic
    assert topic_for_item(metric) == settings.kafka_metrics_topic
    assert topic_for_item(genai_pt) == settings.kafka_metrics_topic

    # v2 batch envelope is plain UTF-8 JSON (Kafka gzip handles wire compression) and round-trips
    encoded_batch = serialize_batch([ping, tool], org_id=org_id)
    decoded_json = json.loads(encoded_batch.decode("utf-8"))
    assert decoded_json["v"] == 2
    assert decoded_json["kind"] == "batch"
    assert deserialize_batch(encoded_batch) == [ping, tool]

    # Legacy MTB2 zlib-compressed batch envelope still deserializes cleanly
    legacy_mtb2 = _BATCH_MAGIC + zlib.compress(encoded_batch)
    assert deserialize_batch(legacy_mtb2) == [ping, tool]

    # Legacy v1 single-item JSON still deserializes cleanly via deserialize_batch
    assert deserialize_batch(serialize_item(ping)) == [ping]

    monkeypatch.setattr(settings, "stream_batch_max_items", 2)
    assert settings.stream_batch_max_items == 2


async def test_redpanda_producer_routes_domain_topics_and_chunks_batches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "stream_batch_max_items", 2)
    sent: list[tuple[str, bytes, bytes | None, list[tuple[str, bytes]]]] = []

    class _FakeAioProducer:
        async def send(self, topic: str, *, value: bytes, key: bytes | None = None, headers=None):
            sent.append((topic, value, key, list(headers or [])))
            fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            fut.set_result(None)
            return fut

    producer = RedpandaProducer()
    producer._producer = _FakeAioProducer()  # type: ignore[assignment]
    producer.connected = True

    org_id = uuid4()
    ts = datetime.now(UTC)
    usage_items = [
        SeatPing(org_id=org_id, occurred_at=ts, user_identifier=f"u{i}@acme.dev", account_uuid=None, team_name="Core")
        for i in range(3)
    ]
    metric_items = [
        ActivityMetric(
            org_id=org_id, occurred_at=ts, session_id="s1", user_identifier="u0@acme.dev",
            account_uuid=None, team_name="Core", client_surface="cli", metric_name="loc_added",
            value=float(i + 1), agent_type="claude_code",
        )
        for i in range(2)
    ]
    assert await producer.publish_many([*usage_items, *metric_items]) is True
    assert producer.messages_published == 5
    # 3 usage items chunked with max=2 -> 2 records; 2 metric items -> 1 record
    assert producer.batches_published == 3
    assert len(sent) == 3
    usage_msgs = [m for m in sent if m[0] == settings.kafka_usage_topic]
    metric_msgs = [m for m in sent if m[0] == settings.kafka_metrics_topic]
    assert len(usage_msgs) == 2
    assert len(metric_msgs) == 1
    assert deserialize_batch(usage_msgs[0][1]) + deserialize_batch(usage_msgs[1][1]) == usage_items
    assert deserialize_batch(metric_msgs[0][1]) == metric_items

    items = usage_items + metric_items
    encoded_items = [prepare_stream_item(item)[1] for item in items]
    original_envelopes = [entry[1] for entry in sent]
    sent.clear()

    def fail_reencoding(_data):
        pytest.fail("Prepared stream items must be reused by the publisher")

    monkeypatch.setattr("metis.ingest.stream._encode_stream_item", fail_reencoding)
    assert await producer.publish_many(items, encoded_items=encoded_items) is True
    assert [entry[1] for entry in sent] == original_envelopes


async def test_partition_progress_uses_committed_offsets_and_measures_catchup(monkeypatch):
    partition = TopicPartition("metis.metrics.points", 1)
    worker = RedpandaConsumerWorker(lambda *_args: asyncio.sleep(0), RedpandaProducer())
    await worker._rebalance_tracker.on_partitions_assigned({partition})
    now, committed, log_end = 0, 11, 31
    monkeypatch.setattr("metis.ingest.stream.time", SimpleNamespace(monotonic=lambda: now))

    class Consumer:
        async def committed_offsets(self, partitions):
            assert partitions == [partition]
            return {partition: committed}

        async def beginning_offsets(self, _partitions):
            return {partition: 2}

        async def end_offsets(self, _partitions):
            return {partition: log_end}

    worker._consumer = Consumer()  # type: ignore[assignment]
    await worker.sample_partition_progress()
    assert worker.partition_progress[partition].lag_records == 20
    now = 30
    await worker.sample_partition_progress()
    assert worker.partition_progress[partition].stalled_seconds == 30
    assert worker.partition_progress[partition].estimated_drain_seconds is None

    now, committed, log_end = 60, 22, 32
    await worker.sample_partition_progress()
    assert worker.partition_progress[partition].lag_records == 10
    assert worker.partition_progress[partition].stalled_seconds == 0
    assert worker.partition_progress[partition].estimated_drain_seconds == 30

    await worker._rebalance_tracker.on_partitions_revoked({partition})
    await worker.sample_partition_progress()
    assert worker.partition_progress == {}


async def test_flush_batch_persists_and_dedups_multi_item_batch_sharing_offset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from contextlib import asynccontextmanager

    org_id = uuid4()
    ts = datetime.now(UTC)
    items = [
        SeatPing(org_id=org_id, occurred_at=ts, user_identifier="a@acme.dev", account_uuid=None, team_name="Core"),
        SeatPing(org_id=org_id, occurred_at=ts, user_identifier="b@acme.dev", account_uuid=None, team_name="Core"),
        SeatPing(org_id=org_id, occurred_at=ts, user_identifier="c@acme.dev", account_uuid=None, team_name="Core"),
    ]
    shared_source = StreamSource(stream_id="default", topic="metis.usage.events", partition=0, offset=99)
    claimed_offsets: set[tuple[str, str, int, int]] = set()
    written_batches: list[list[str]] = []
    pipeline_calls: list[dict] = []

    class _Telemetry:
        def record_pipeline(self, **sample) -> None:
            pipeline_calls.append(sample)

    class _FakeConn:
        @asynccontextmanager
        async def transaction(self):
            yield

        async def fetch(self, query: str, *args):
            if "INSERT INTO ingest_stream_offsets" in query:
                rows = []
                for sid, topic, part, off in zip(args[0], args[1], args[2], args[3], strict=True):
                    key = (sid, topic, part, off)
                    if key not in claimed_offsets:
                        claimed_offsets.add(key)
                        rows.append({"stream_id": sid, "topic": topic, "partition_id": part, "record_offset": off})
                return rows
            return []

    fake_conn = _FakeConn()

    class _Pool:
        @asynccontextmanager
        async def acquire(self):
            yield fake_conn

    worker = IngestWorker(_Pool(), telemetry=_Telemetry())  # type: ignore[arg-type]

    async def _capture_write(_conn, batch) -> None:
        written_batches.append([item.user_identifier for item in batch])

    monkeypatch.setattr(worker, "_write_batch", _capture_write)

    # First flush claims offset 99 and must persist ALL 3 users sharing that StreamSource
    await worker.flush_batch(items, stream_sources=[shared_source] * 3)
    assert written_batches == [["a@acme.dev", "b@acme.dev", "c@acme.dev"]]

    # Replay at same offset 99 skips ALL 3 items without duplicating
    written_batches.clear()
    await worker.flush_batch(items, stream_sources=[shared_source] * 3)
    assert written_batches == []
    assert pipeline_calls[-1]["messages_deduplicated"] == len(items)
    assert pipeline_calls[-1]["messages_consumed"] == 0


async def test_publish_edge_dlq_routes_to_dlq_topic_without_double_counting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ingest_backend", "redpanda")
    dlq_sent: list[tuple[str, bytes, list[tuple[str, bytes]]]] = []
    pipeline_calls: list[dict] = []
    dlq_events: list[dict] = []

    class _FakeAioProducer:
        async def send_and_wait(self, topic: str, *, value: bytes, headers=None):
            dlq_sent.append((topic, value, list(headers or [])))

    class _FakeTelemetry:
        def record_pipeline(self, **kwargs) -> None:
            pipeline_calls.append(kwargs)

        def record_dlq_event(self, **kwargs) -> None:
            dlq_events.append(kwargs)

    worker = IngestWorker(pool=None, telemetry=_FakeTelemetry())  # type: ignore[arg-type]
    producer = RedpandaProducer(on_dlq=worker._on_stream_dlq)
    producer._producer = _FakeAioProducer()  # type: ignore[assignment]
    producer.connected = True
    worker._producer = producer

    org_id = uuid4()
    ok = await worker.publish_edge_dlq(
        org_id=org_id,
        signal="metrics",
        error_type="InvalidEventTimestampError",
        payload_bytes=5483,
    )
    assert ok is True
    assert len(dlq_sent) == 1
    assert dlq_sent[0][0] == settings.kafka_dlq_topic
    body = json.loads(dlq_sent[0][1])
    assert body["stage"] == "edge"
    assert body["signal"] == "metrics"
    assert body["source_topic"] == "otlp.metrics"
    assert body["reason"] == "InvalidEventTimestampError"
    assert body["payload_bytes"] == 5483
    assert body["payload_omitted"] is True
    # Single telemetry emission via _on_stream_dlq
    assert len(pipeline_calls) == 1
    assert pipeline_calls[0]["dlq_count"] == 1
    assert len(dlq_events) == 1
    assert dlq_events[0]["signal"] == "metrics"


async def test_content_capture_routes_to_content_topic_and_roundtrips() -> None:
    sent: list[tuple[str, bytes, bytes | None]] = []

    class _FakeAioProducer:
        async def send(self, topic: str, *, value: bytes, key: bytes | None = None, headers=None):
            sent.append((topic, value, key))
            fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            fut.set_result(None)
            return fut

    producer = RedpandaProducer()
    producer._producer = _FakeAioProducer()  # type: ignore[assignment]
    producer.connected = True

    org_id = uuid4()
    ts = datetime.now(UTC)
    ping = SeatPing(
        org_id=org_id, occurred_at=ts, user_identifier="dev@acme.dev", account_uuid=None, team_name="Core"
    )
    capture = ContentCapture(
        org_id=org_id,
        occurred_at=ts,
        session_id="sess-1",
        user_identifier="dev@acme.dev",
        team_name="Core",
        agent_type="claude_code",
        model="claude-sonnet-4-6",
        capture_type="exchange",
        tool_name=None,
        prompt_text="Line 1\nLine 2: explain this",
        response_text="Here is the explanation.",
        tool_arguments=None,
        content_bytes=48,
        event_id=b"\x07" * 32,
    )
    assert topic_for_item(capture) == settings.kafka_content_topic
    assert await producer.publish_many([ping, capture]) is True
    assert len(sent) == 2
    by_topic = {topic: deserialize_batch(val) for topic, val, _key in sent}
    assert by_topic[settings.kafka_usage_topic] == [ping]
    assert by_topic[settings.kafka_content_topic] == [capture]


async def test_unicode_capture_envelope_fits_and_oversized_single_item_raises() -> None:
    from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
        ExportLogsServiceRequest,
    )
    from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue
    from opentelemetry.proto.logs.v1.logs_pb2 import LogRecord, ResourceLogs, ScopeLogs
    from opentelemetry.proto.resource.v1.resource_pb2 import Resource

    from metis.ingest.otlp import parse_otlp_logs

    org_id = uuid4()
    ts = datetime.now(UTC)
    four_byte_emojis = "😀" * 20_000
    req = ExportLogsServiceRequest(
        resource_logs=[
            ResourceLogs(
                resource=Resource(attributes=[KeyValue(key="service.name", value=AnyValue(string_value="claude-code"))]),
                scope_logs=[
                    ScopeLogs(
                        log_records=[
                            LogRecord(
                                time_unix_nano=int(ts.timestamp() * 1_000_000_000),
                                attributes=[
                                    KeyValue(key="event.name", value=AnyValue(string_value="claude_code.user_prompt")),
                                    KeyValue(key="user.email", value=AnyValue(string_value="dev@acme.dev")),
                                    KeyValue(key="prompt", value=AnyValue(string_value=four_byte_emojis)),
                                    KeyValue(key="assistant_response", value=AnyValue(string_value=four_byte_emojis)),
                                    KeyValue(key="tool_parameters", value=AnyValue(string_value=four_byte_emojis)),
                                ],
                            )
                        ]
                    )
                ],
            )
        ]
    )
    items = parse_otlp_logs(
        req.SerializeToString(), "application/x-protobuf", org_id=org_id, capture_content=True
    )
    captures = [item for item in items if isinstance(item, ContentCapture)]
    assert len(captures) == 1
    cap = captures[0]
    assert prepare_stream_item(cap)[0] == cap
    encoded = serialize_batch([cap], org_id=org_id)
    assert len(encoded) < _MAX_STREAM_BATCH_BYTES
    verified = _verify_record(
        SimpleNamespace(
            value=encoded,
            headers=(),
            key=str(org_id).encode("ascii"),
        )
    )
    assert verified == [cap]

    # Single normalized record exceeding _MAX_STREAM_BATCH_BYTES fails closed before publish
    oversized = ContentCapture(
        org_id=org_id,
        occurred_at=ts,
        session_id="sess-big",
        user_identifier="dev@acme.dev",
        team_name="Core",
        agent_type="claude_code",
        model="claude-sonnet-4-6",
        capture_type="prompt",
        tool_name=None,
        prompt_text="x" * (_MAX_STREAM_BATCH_BYTES + 1000),
        response_text=None,
        tool_arguments=None,
        content_bytes=_MAX_STREAM_BATCH_BYTES + 1000,
    )
    with pytest.raises(StreamRecordTooLargeError):
        prepare_stream_item(oversized)

    class _FakeAioProducer:
        async def send(self, topic: str, *, value: bytes, key: bytes | None = None, headers=None):
            raise AssertionError("Oversized single item must never be sent to broker")

    producer = RedpandaProducer()
    producer._producer = _FakeAioProducer()  # type: ignore[assignment]
    producer.connected = True
    with pytest.raises(StreamRecordTooLargeError):
        await producer.publish_many([cap, oversized])


async def test_retention_gap_report_survives_catchup_and_ignores_uncommitted_groups(monkeypatch):
    partition = TopicPartition("metis.usage.events", 0)
    worker = RedpandaConsumerWorker(lambda *_args: asyncio.sleep(0), RedpandaProducer())
    await worker._rebalance_tracker.on_partitions_assigned({partition})
    committed = None
    cloudwatch = []
    monkeypatch.setattr(
        "metis.ingest.stream.emit_cloudwatch_metrics",
        lambda metrics, **dimensions: cloudwatch.append((metrics, dimensions)),
    )

    class Consumer:
        async def committed_offsets(self, _partitions):
            return {partition: committed} if committed is not None else {}

        async def beginning_offsets(self, _partitions):
            return {partition: 20}

        async def end_offsets(self, _partitions):
            return {partition: 20}

    worker._consumer = Consumer()  # type: ignore[assignment]
    await worker.sample_partition_progress()
    assert not worker.progress_status()["retention_gap_detected"]

    committed = 12
    await worker.sample_partition_progress()
    await worker.sample_partition_progress()
    committed = 20
    await worker.sample_partition_progress()
    assert worker.partition_progress[partition].lag_records == 0
    assert worker.progress_status()["retention_gap_detected"] is True
    assert cloudwatch == [
        ({"WorkerRetentionGapDetected": 1}, {}),
        ({"WorkerUnavailableOffsets": 8}, {"Topic": partition.topic, "Partition": "0"}),
    ]
    worker._verified_partitions[partition] = worker._rebalance_tracker.partition_generation[partition]
    worker._expected_offsets[partition] = 20
    worker._partition_unprocessed_since[partition] = 1
    await worker._rebalance_tracker.on_partitions_revoked({partition})
    assert not worker.partition_progress
    assert not worker._verified_partitions
    assert not worker._expected_offsets
    assert not worker._last_retention_gap_end
    assert not worker._partition_unprocessed_since
    assert worker.retention_gap_detected


async def test_broker_topic_identity_is_checked_before_flushing_an_active_partition():
    partition = TopicPartition("metis.usage.events", 0)

    async def unexpected(*_args, **_kwargs):
        pytest.fail("A replacement topic must be fenced before any database writes or commits")

    worker = RedpandaConsumerWorker(unexpected, RedpandaProducer(), bind_topic_identities=unexpected)
    worker._topic_identities[partition.topic] = ("cluster", uuid4())
    await worker._rebalance_tracker.on_partitions_assigned({partition})

    class Consumer:
        async def getmany(self, **_kwargs):
            return {partition: [SimpleNamespace(offset=10)]}

        async def topic_identities(self, topics):
            assert topics == {partition.topic}
            return {partition.topic: ("cluster", uuid4())}

    worker._consumer = Consumer()  # type: ignore[assignment]
    with pytest.raises(StreamTopicIdentityError, match="identity changed"):
        await worker._run()
