from __future__ import annotations

import asyncio
import logging
import math
import time
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

import asyncpg

from metis.analytics.repository import DEFAULT_APP_SETTINGS, AnalyticsRepository
from metis.config import settings
from metis.ingest.kafka_metadata import TopicIdentity
from metis.ingest.otlp import clean_capture_field
from metis.ingest.stream import (
    RedpandaConsumerWorker,
    RedpandaProducer,
    StreamTopicIdentityError,
    _is_record_specific_db_error,
)
from metis.models import (
    ActivityMetric,
    ApiEvent,
    ContentCapture,
    GenAiMetricPoint,
    IngestItem,
    KeyUsageEvent,
    SchemaObservation,
    SeatPing,
    StreamSource,
    ToolEvent,
)
from metis.pricing import lock_pricing_workspaces, matching_rate
from metis.tenant import tenant_connection

logger = logging.getLogger("metis.ingest.worker")

_MAX_INT32 = 2_147_483_647
_MAX_COST_USD = Decimal("999999.999998")


class IngestWorker:
    """Ingest transport coordinator supporting Redpanda/Kafka streaming or in-memory batching."""

    _MEMORY_FLUSH_MAX_ATTEMPTS = 3
    _MEMORY_FLUSH_BACKOFF_SECONDS = (0.25, 0.75)

    def __init__(self, pool: asyncpg.Pool, *, telemetry: Any | None = None) -> None:
        self.pool = pool
        self._telemetry = telemetry
        self.queue: asyncio.Queue[IngestItem] = asyncio.Queue(
            maxsize=settings.ingest_queue_size
        )
        self._key_usage_buffer: list[KeyUsageEvent] = []
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._schema_obs_buffer: list[SchemaObservation] = []
        self._backend = (settings.ingest_backend or "memory").strip().lower()
        self._run_mode = (settings.metis_run_mode or "all").strip().lower()
        self._producer: RedpandaProducer | None = None
        self._consumer: RedpandaConsumerWorker | None = None
        self.memory_flush_failures: int = 0
        self.memory_dropped_items: int = 0

    @property
    def uses_stream(self) -> bool:
        return self._backend in ("redpanda", "kafka")

    def stream_status(self) -> dict[str, object]:
        if not self.uses_stream:
            return {
                "ingest_backend": "memory",
                "run_mode": self._run_mode,
                "stream_connected": False,
                "messages_published": 0,
                "messages_consumed": 0,
                "dlq_count": 0,
                "memory_flush_failures": self.memory_flush_failures,
                "memory_dropped_items": self.memory_dropped_items,
            }
        base: dict[str, object] = {
            "ingest_backend": self._backend,
            "run_mode": self._run_mode,
            "stream_connected": bool(
                (self._producer and self._producer.connected)
                or (self._consumer and self._consumer.connected)
            ),
            "messages_published": self._producer.messages_published if self._producer else 0,
            "batches_published": self._producer.batches_published if self._producer else 0,
            "publish_timeouts": self._producer.publish_timeouts if self._producer else 0,
            "messages_consumed": self._consumer.messages_consumed if self._consumer else 0,
            "dlq_count": self._producer.dlq_published if self._producer else 0,
            "offset_commit_failures": (
                self._consumer.offset_commit_failures if self._consumer else 0
            ),
            "oldest_unprocessed_event_age_sec": (
                self._consumer.oldest_unprocessed_event_age_sec if self._consumer else None
            ),
            "events_topic": settings.kafka_usage_topic,
            "usage_topic": settings.kafka_usage_topic,
            "metrics_topic": settings.kafka_metrics_topic,
            "content_topic": settings.kafka_content_topic,
            "dlq_topic": settings.kafka_dlq_topic,
        }
        if self._consumer is not None:
            base["worker_state"] = self._consumer.progress_status()["worker_state"]
            base["worker_healthy"] = self._consumer.healthy
        return base

    def record_key_usage(self, event: KeyUsageEvent) -> None:
        """Non-blocking buffer for per-key ingest telemetry."""
        if len(self._key_usage_buffer) < 50_000:
            self._key_usage_buffer.append(event)

    def _drain_key_usage(self) -> list[KeyUsageEvent]:
        if not self._key_usage_buffer:
            return []
        drained = self._key_usage_buffer
        self._key_usage_buffer = []
        return drained

    def record_schema_observations(self, observations: list[SchemaObservation]) -> None:
        """Non-blocking buffer for privacy-safe OTLP schema discovery (names/keys only)."""
        if not observations:
            return
        space = 10_000 - len(self._schema_obs_buffer)
        if space > 0:
            self._schema_obs_buffer.extend(observations[:space])

    def _drain_schema_observations(self) -> list[SchemaObservation]:
        if not self._schema_obs_buffer:
            return []
        drained = self._schema_obs_buffer
        self._schema_obs_buffer = []
        return drained

    async def flush_schema_observations(self, observations: list[SchemaObservation]) -> None:
        if not observations:
            return
        agg: dict[UUID, Counter[tuple[str, str, str, str, str, str]]] = defaultdict(Counter)
        metadata: dict[tuple, tuple[str, str]] = {}
        for obs in observations:
            key = (
                obs.agent_type,
                obs.signal[:16],
                obs.item_name[:128],
                obs.attr_key[:128],
                obs.temporality[:32],
                obs.status[:32],
            )
            agg[obs.org_id][key] += max(1, obs.count)
            metadata[(obs.org_id, *key)] = (obs.unit, obs.point_kind)

        for org_id, counter in agg.items():
            async with tenant_connection(self.pool, org_id, transaction=True) as conn:
                await conn.executemany(
                    """
                    INSERT INTO otlp_schema_observations (
                        org_id, agent_type, signal, item_name, attr_key, temporality, status, seen_count, unit, point_kind
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
                    ON CONFLICT (org_id, agent_type, signal, item_name, attr_key, temporality, status)
                    DO UPDATE SET
                        seen_count = otlp_schema_observations.seen_count + EXCLUDED.seen_count,
                        unit = EXCLUDED.unit, point_kind = EXCLUDED.point_kind,
                        last_seen_at = now()
                    """,
                    [(org_id, *key, count, *metadata[(org_id, *key)]) for key, count in sorted(counter.items())],
                )

    def enqueue_many(self, items: list[IngestItem]) -> bool:
        """Non-blocking in-memory enqueue. Returns False if queue is full."""
        if self.queue.qsize() + len(items) > self.queue.maxsize:
            return False
        for item in items:
            try:
                self.queue.put_nowait(item)
            except asyncio.QueueFull:
                return False
        return True

    async def publish_many(self, items: list[IngestItem], *, encoded_items: list[bytes] | None = None) -> bool:
        """Publish sanitized items to Redpanda when streaming is enabled, else enqueue in memory."""
        if not items:
            return True
        org_id = items[0].org_id
        if self.uses_stream:
            if self._producer is None:
                return False
            before_timeouts = self._producer.publish_timeouts
            ok = await self._producer.publish_many(items, encoded_items=encoded_items)
            if self._telemetry is not None:
                self._telemetry.record_pipeline(
                    org_id=org_id,
                    ingest_backend=self._backend,
                    messages_received=len(items),
                    messages_published=len(items) if ok else 0,
                    publish_timeouts=max(0, self._producer.publish_timeouts - before_timeouts),
                )
            return ok
        ok = self.enqueue_many(items)
        if self._telemetry is not None:
            self._telemetry.record_pipeline(
                org_id=org_id,
                ingest_backend=self._backend,
                messages_received=len(items),
                messages_published=len(items) if ok else 0,
                queue_depth=self.queue.qsize(),
            )
        return ok

    async def publish_edge_dlq(
        self,
        *,
        org_id: UUID,
        signal: str,
        error_type: str,
        payload_bytes: int,
    ) -> bool:
        """Publish edge OTLP rejection metadata to the unified Redpanda DLQ topic."""
        if not self.uses_stream or self._producer is None:
            return False
        return await self._producer.publish_dlq(
            b"",
            error_type=error_type,
            source_topic=f"otlp.{signal}",
            source_partition=0,
            source_offset=0,
            org_id=org_id,
            signal=signal,
            stage="edge",
            payload_bytes=payload_bytes,
        )

    def _on_stream_dlq(
        self,
        *,
        error_type: str,
        source_topic: str,
        source_partition: int,
        source_offset: int,
        payload_bytes: int,
        org_id: UUID | None,
        signal: str = "stream",
    ) -> None:
        if self._telemetry is None:
            return
        self._telemetry.record_pipeline(
            org_id=org_id,
            ingest_backend=self._backend,
            dlq_count=1,
        )
        if org_id is None and settings.deployment_mode == "shared":
            return
        self._telemetry.record_dlq_event(
            org_id=org_id,
            error_type=error_type,
            signal=signal,
            source_topic=source_topic,
            source_partition=source_partition,
            source_offset=source_offset,
            payload_bytes=payload_bytes,
            payload_omitted=True,
        )

    async def start(self) -> None:
        self._stop_event.clear()
        if self.uses_stream:
            self._producer = RedpandaProducer(on_dlq=self._on_stream_dlq)
            await self._producer.start()
            if self._run_mode in ("all", "worker"):
                self._consumer = RedpandaConsumerWorker(
                    flush_fn=self.flush_batch,
                    producer=self._producer,
                    checkpoint_lookup=self._last_stream_offset,
                    bind_topic_identities=self._bind_stream_topics,
                )
                try:
                    await self._consumer.start()
                except BaseException:
                    await self._producer.stop()
                    raise
        self._task = asyncio.create_task(self._run(), name="metis-ingest-worker")

    async def _bind_stream_topics(self, stream_id: str, identities: dict[str, TopicIdentity]) -> None:
        topics, clusters, ids = zip(
            *((topic, *identity) for topic, identity in sorted(identities.items())), strict=True,
        )
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute(
                """
                INSERT INTO ingest_stream_topics (stream_id, topic, cluster_id, topic_id)
                SELECT $1, input.topic, input.cluster_id, input.topic_id
                FROM unnest($2::text[], $3::text[], $4::uuid[]) AS input(topic, cluster_id, topic_id)
                WHERE $5 OR NOT EXISTS (
                    SELECT 1 FROM ingest_stream_offsets AS previous
                    WHERE previous.stream_id = $1 AND previous.topic = input.topic
                )
                ORDER BY input.topic
                ON CONFLICT DO NOTHING
                """,
                stream_id, topics, clusters, ids, settings.kafka_adopt_existing_stream_topics,
            )
            rows = await conn.fetch(
                "SELECT topic, cluster_id, topic_id FROM ingest_stream_topics "
                "WHERE stream_id = $1 AND topic = ANY($2::text[])",
                stream_id, topics,
            )
            bound = {row["topic"]: (row["cluster_id"], row["topic_id"]) for row in rows}
            for topic, identity in identities.items():
                if topic not in bound:
                    raise StreamTopicIdentityError(
                        f"Existing checkpoints for {topic} have no broker identity. Verify the original "
                        "broker and topic before enabling KAFKA_ADOPT_EXISTING_STREAM_TOPICS."
                    )
                if bound[topic] != identity:
                    raise StreamTopicIdentityError(
                        f"Broker identity changed for {topic}. Verify the broker and configure a new "
                        "KAFKA_STREAM_ID and consumer group before replaying a replacement topic."
                    )

    async def _last_stream_offset(self, stream_id: str, topic: str, partition: int) -> int | None:
        async with self.pool.acquire() as conn:
            return await conn.fetchval(
                """
                SELECT MAX(record_offset) FROM ingest_stream_offsets
                WHERE stream_id = $1 AND topic = $2 AND partition_id = $3
                """,
                stream_id, topic, partition,
            )

    async def stop(self) -> None:
        self._stop_event.set()
        if self._consumer is not None:
            await self._consumer.stop()
            self._consumer = None
        if self._task is not None:
            await self._task
            self._task = None
        if self._producer is not None:
            await self._producer.stop()
            self._producer = None

    @staticmethod
    def _resolve_cost(ev: ApiEvent, rate: asyncpg.Record | None) -> tuple[Decimal, str | None]:
        if ev.event_type != "api_request":
            return Decimal(0), None
        if ev.cost_usd is not None:
            return ev.cost_usd.quantize(Decimal("0.000001")), "reported"

        usage = (ev.input_tokens, ev.output_tokens, ev.cache_creation_tokens, ev.cache_read_tokens)
        if rate is not None:
            if rate["billing_mode"] == "subscription":
                return Decimal(0), "subscription"
            if any(usage):
                rates = (rate["input_per_1m"], rate["output_per_1m"],
                         rate["cache_write_per_1m"], rate["cache_read_per_1m"])
                cost = sum(tokens * price for tokens, price in zip(usage, rates, strict=True))
                estimate = (cost / 1_000_000).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
                if estimate < 1_000_000:
                    return estimate, "estimated"
        return Decimal(0), "unavailable"

    async def _run(self) -> None:
        batch: list[IngestItem] = []
        batch_size = settings.ingest_batch_size
        flush_interval = settings.ingest_flush_interval_sec

        while (not self._stop_event.is_set() or not self.queue.empty()
               or self._key_usage_buffer or self._schema_obs_buffer):
            try:
                item = await asyncio.wait_for(self.queue.get(), timeout=flush_interval)
                batch.append(item)
                while len(batch) < batch_size:
                    try:
                        batch.append(self.queue.get_nowait())
                    except asyncio.QueueEmpty:
                        break
            except TimeoutError:
                pass

            if batch:
                try:
                    await self._flush_memory_batch_with_retry(batch)
                finally:
                    batch.clear()

            key_events = self._drain_key_usage()
            if key_events:
                try:
                    await self.flush_key_usage(key_events)
                except Exception as exc:  # noqa: BLE001
                    logger.error(
                        "Failed to flush %d key usage telemetry events (%s)",
                        len(key_events),
                        type(exc).__name__,
                    )

            schema_obs = self._drain_schema_observations()
            if schema_obs:
                try:
                    await self.flush_schema_observations(schema_obs)
                except Exception as exc:  # noqa: BLE001
                    logger.error(
                        "Failed to flush %d schema observation records (%s)",
                        len(schema_obs),
                        type(exc).__name__,
                    )

    async def _flush_memory_batch_with_retry(self, batch: list[IngestItem]) -> None:
        """Retry transient in-memory DB flush failures cleanly before dropping the batch."""
        max_attempts = max(1, int(self._MEMORY_FLUSH_MAX_ATTEMPTS))
        last_exc: Exception | None = None
        for attempt in range(1, max_attempts + 1):
            try:
                await self.flush_batch(batch)
                return
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if _is_record_specific_db_error(exc) or attempt >= max_attempts or self._stop_event.is_set():
                    break
                delay_idx = min(attempt - 1, len(self._MEMORY_FLUSH_BACKOFF_SECONDS) - 1)
                delay = self._MEMORY_FLUSH_BACKOFF_SECONDS[delay_idx] if self._MEMORY_FLUSH_BACKOFF_SECONDS else 0.0
                if delay > 0:
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
                        break
                    except TimeoutError:
                        pass

        self.memory_flush_failures += 1
        self.memory_dropped_items += len(batch)
        if self._telemetry is not None:
            for org_id in {item.org_id for item in batch}:
                self._telemetry.record_pipeline(
                    org_id=org_id,
                    ingest_backend=self._backend,
                    flush_errors=1,
                    queue_depth=self.queue.qsize(),
                )
        logger.error(
            "Dropping memory ingest batch of %d items after flush failure (%s); "
            "use INGEST_BACKEND=redpanda for durable buffering",
            len(batch),
            type(last_exc).__name__ if last_exc is not None else "UnknownError",
        )

    async def flush_key_usage(self, events: list[KeyUsageEvent]) -> None:
        """Aggregate and persist per-key usage statistics and daily rollups."""
        if not events:
            return

        # Per-key lifetime deltas:
        # (key_id, org_id) -> [min_ts, max_ts, req, err, events, bytes, latency, signal totals, last status/signal]
        # Per-key daily deltas:
        # (key_id, org_id, day) -> [req, err, ev_cnt, bytes, lat_ms, max_lat, logs, metrics, traces]
        totals_by_scope: dict[UUID | None, tuple[
            dict[tuple[UUID, UUID], list], dict[tuple[UUID, UUID, date], list],
        ]] = defaultdict(lambda: ({}, {}))
        shared = settings.deployment_mode == "shared"

        for ev in events:
            scope = ev.org_id if shared else None
            key_totals, daily_totals = totals_by_scope[scope]
            is_logs = 1 if ev.signal == "logs" else 0
            is_metrics = 1 if ev.signal == "metrics" else 0
            is_traces = 1 if ev.signal == "traces" else 0
            err = 1 if ev.is_error else 0

            scoped_key = (ev.key_id, ev.org_id)
            kt = key_totals.get(scoped_key)
            if kt is None:
                key_totals[scoped_key] = [
                    ev.occurred_at,
                    ev.occurred_at,
                    1,
                    err,
                    ev.events_count,
                    ev.bytes_received,
                    ev.duration_ms,
                    is_logs,
                    is_metrics,
                    is_traces,
                    ev.status_code,
                    ev.signal,
                ]
            else:
                kt[0] = min(kt[0], ev.occurred_at)
                if ev.occurred_at >= kt[1]:
                    kt[1] = ev.occurred_at
                    kt[10] = ev.status_code
                    kt[11] = ev.signal
                kt[2] += 1
                kt[3] += err
                kt[4] += ev.events_count
                kt[5] += ev.bytes_received
                kt[6] += ev.duration_ms
                kt[7] += is_logs
                kt[8] += is_metrics
                kt[9] += is_traces

            dkey = (ev.key_id, ev.org_id, ev.occurred_at.astimezone(UTC).date())
            dt = daily_totals.get(dkey)
            if dt is None:
                daily_totals[dkey] = [
                    1,
                    err,
                    ev.events_count,
                    ev.bytes_received,
                    ev.duration_ms,
                    ev.duration_ms,
                    is_logs,
                    is_metrics,
                    is_traces,
                ]
            else:
                dt[0] += 1
                dt[1] += err
                dt[2] += ev.events_count
                dt[3] += ev.bytes_received
                dt[4] += ev.duration_ms
                dt[5] = max(dt[5], ev.duration_ms)
                dt[6] += is_logs
                dt[7] += is_metrics
                dt[8] += is_traces

        async with self.pool.acquire() as conn, conn.transaction():
            for scope, (key_totals, daily_totals) in totals_by_scope.items():
                if scope is not None:
                    await conn.execute("SELECT set_config('metis.tenant_id', $1, true)", str(scope))
                await conn.executemany(
                    """
                    UPDATE ingest_keys
                    SET
                        first_used_at    = LEAST(COALESCE(first_used_at, $2), $2),
                        last_used_at     = GREATEST(COALESCE(last_used_at, $3), $3),
                        request_count    = request_count + $4,
                        error_count      = error_count + $5,
                        events_ingested  = events_ingested + $6,
                        bytes_ingested   = bytes_ingested + $7,
                        total_latency_ms = total_latency_ms + $8,
                        logs_requests    = logs_requests + $9,
                        metrics_requests = metrics_requests + $10,
                        traces_requests  = traces_requests + $11,
                        last_status_code = $12,
                        last_signal      = $13
                    WHERE id = $1 AND org_id = $14
                    """,
                    [
                        (
                            key_id,
                            vals[0],
                            vals[1],
                            vals[2],
                            vals[3],
                            vals[4],
                            vals[5],
                            vals[6],
                            vals[7],
                            vals[8],
                            vals[9],
                            vals[10],
                            vals[11],
                            org_id,
                        )
                        for (key_id, org_id), vals in key_totals.items()
                    ],
                )

                await conn.executemany(
                    """
                    INSERT INTO ingest_key_daily_stats (
                        key_id, org_id, day,
                        request_count, error_count, events_ingested, bytes_ingested,
                        total_latency_ms, max_latency_ms,
                        logs_requests, metrics_requests, traces_requests
                    )
                    SELECT id, org_id, $3::date, $4::bigint, $5::bigint, $6::bigint,
                           $7::bigint, $8::bigint, $9::int, $10::bigint, $11::bigint, $12::bigint
                    FROM ingest_keys
                    WHERE id = $1 AND org_id = $2
                    ON CONFLICT (key_id, day) DO UPDATE SET
                        request_count    = ingest_key_daily_stats.request_count + EXCLUDED.request_count,
                        error_count      = ingest_key_daily_stats.error_count + EXCLUDED.error_count,
                        events_ingested  = ingest_key_daily_stats.events_ingested + EXCLUDED.events_ingested,
                        bytes_ingested   = ingest_key_daily_stats.bytes_ingested + EXCLUDED.bytes_ingested,
                        total_latency_ms = ingest_key_daily_stats.total_latency_ms + EXCLUDED.total_latency_ms,
                        max_latency_ms   = GREATEST(ingest_key_daily_stats.max_latency_ms, EXCLUDED.max_latency_ms),
                        logs_requests    = ingest_key_daily_stats.logs_requests + EXCLUDED.logs_requests,
                        metrics_requests = ingest_key_daily_stats.metrics_requests + EXCLUDED.metrics_requests,
                        traces_requests  = ingest_key_daily_stats.traces_requests + EXCLUDED.traces_requests
                    WHERE ingest_key_daily_stats.org_id = EXCLUDED.org_id
                    """,
                    [
                        (
                            key_id,
                            org_id,
                            day,
                            vals[0],
                            vals[1],
                            vals[2],
                            vals[3],
                            vals[4],
                            vals[5],
                            vals[6],
                            vals[7],
                            vals[8],
                        )
                        for (key_id, org_id, day), vals in daily_totals.items()
                    ],
                )

    async def flush_batch(
        self,
        batch: list[IngestItem],
        *,
        stream_sources: list[StreamSource | None] | None = None,
    ) -> None:
        if not batch:
            return
        if stream_sources is not None and len(stream_sources) != len(batch):
            raise ValueError("stream_sources length must match batch length")
        t0 = time.perf_counter()
        initial_counts = Counter(item.org_id for item in batch) if self._telemetry is not None else None
        accepted_counts: Counter[UUID] = Counter()
        policy_discarded: Counter[UUID] = Counter()
        async with self.pool.acquire() as conn, conn.transaction():
            # 1. Claim Kafka/Redpanda stream offsets atomically in the same DB transaction
            #    so replays after a pre-commit crash never double-apply logs, metrics, seats, or audits.
            if stream_sources is not None:
                unique_sources = sorted(
                    {src for src in stream_sources if src is not None},
                    key=lambda s: (s.stream_id, s.topic, s.partition, s.offset),
                )
                claimed_sources: set[StreamSource] = set()
                if unique_sources:
                    claimed_rows = await conn.fetch(
                        """
                        INSERT INTO ingest_stream_offsets (
                            stream_id, topic, partition_id, record_offset
                        )
                        SELECT stream_id, topic, partition_id, record_offset
                        FROM unnest($1::text[], $2::text[], $3::int[], $4::bigint[])
                             AS src(stream_id, topic, partition_id, record_offset)
                        ORDER BY stream_id, topic, partition_id, record_offset
                        ON CONFLICT DO NOTHING
                        RETURNING stream_id, topic, partition_id, record_offset
                        """,
                        [s.stream_id for s in unique_sources],
                        [s.topic for s in unique_sources],
                        [s.partition for s in unique_sources],
                        [s.offset for s in unique_sources],
                    )
                    claimed_sources = {
                        StreamSource(
                            stream_id=row["stream_id"],
                            topic=row["topic"],
                            partition=row["partition_id"],
                            offset=row["record_offset"],
                        )
                        for row in claimed_rows
                    }

                unseen_batch: list[IngestItem] = []
                for item, src in zip(batch, stream_sources, strict=True):
                    if src is None or src in claimed_sources:
                        unseen_batch.append(item)
                batch = unseen_batch

            # Check capture consent and retention before claiming item identities.
            # The policy lookup holds share locks until the inserts commit.
            capture_orgs = {item.org_id for item in batch if isinstance(item, ContentCapture)}
            if capture_orgs:
                policies = await conn.fetch(
                    "SELECT org_id, capture_generation, content_retention_days FROM lock_capture_policies($1::uuid[])",
                    sorted(capture_orgs),
                )
                now = datetime.now(UTC)
                capture_policies = {
                    row["org_id"]: (
                        row["capture_generation"], now - timedelta(days=row["content_retention_days"]),
                    )
                    for row in policies
                }
                allowed_batch: list[IngestItem] = []
                for item in batch:
                    if isinstance(item, ContentCapture):
                        policy = capture_policies.get(item.org_id)
                        if policy is None or policy[0] != (item.capture_generation or 0) or item.occurred_at < policy[1]:
                            policy_discarded[item.org_id] += 1
                            continue
                    allowed_batch.append(item)
                batch = allowed_batch

            # 2. Preserve provider-level event_id deduplication (covers exporter retries at new offsets).
            identified = {(item.org_id, item.event_id) for item in batch if item.event_id is not None}

            claimed_ids: set[tuple[UUID, bytes]] = set()
            if identified:
                orgs, event_ids = zip(*identified, strict=True)
                claimed = await conn.fetch(
                    """
                    INSERT INTO ingest_event_identities (org_id, event_id)
                    SELECT org_id, event_id
                    FROM unnest($1::uuid[], $2::bytea[]) AS events(org_id, event_id)
                    ORDER BY org_id, event_id
                    ON CONFLICT DO NOTHING
                    RETURNING org_id, event_id
                    """,
                    orgs,
                    event_ids,
                )
                claimed_ids = {(row["org_id"], row["event_id"]) for row in claimed}

            accepted = []
            for item in batch:
                if item.event_id is None:
                    accepted.append(item)
                elif (identity := (item.org_id, item.event_id)) in claimed_ids:
                    accepted.append(item)
                    claimed_ids.remove(identity)

            if accepted:
                await self._write_batch(conn, accepted)
                if initial_counts is not None:
                    accepted_counts.update(item.org_id for item in accepted)

        if initial_counts is not None:
            flush_ms = max(0, int((time.perf_counter() - t0) * 1000))
            lag_sec = (
                (self._consumer.oldest_unprocessed_event_age_sec or 0.0)
                if self._consumer is not None
                else 0.0
            )
            for org_id, count in initial_counts.items():
                accepted_count = accepted_counts[org_id]
                self._telemetry.record_pipeline(
                    org_id=org_id,
                    ingest_backend=self._backend,
                    messages_consumed=accepted_count,
                    messages_deduplicated=count - accepted_count - policy_discarded[org_id],
                    captures_policy_discarded=policy_discarded[org_id],
                    flush_batches=1,
                    flush_duration_ms=flush_ms,
                    queue_depth=self.queue.qsize(),
                    lag_sec=lag_sec,
                )

    async def _write_batch(self, conn: asyncpg.Connection, batch: list[IngestItem]) -> None:
        api_requests = [
            item for item in batch if isinstance(item, ApiEvent) and item.event_type == "api_request"
        ]
        if api_requests:
            await lock_pricing_workspaces(conn, {item.org_id for item in api_requests}, shared=True)
        lookups = sorted({
            (item.org_id, item.agent_type, item.model) for item in api_requests if item.cost_usd is None
        })
        rates = {}
        if lookups:
            orgs, agents, models = zip(*lookups, strict=True)
            rates = {
                (row["org_id"], row["agent_type"], row["model"]): row
                for row in await conn.fetch(
                    f"""
                    SELECT input.org_id, input.agent_type, input.model, rate.*
                    FROM unnest($1::uuid[], $2::text[], $3::text[]) input(org_id, agent_type, model)
                    JOIN LATERAL ({matching_rate("input.org_id", "input.agent_type", "input.model")})
                        rate ON TRUE
                    """,
                    orgs,
                    agents,
                    models,
                )
            }
        api_rows: list[tuple] = []
        tool_rows: list[tuple] = []
        metric_rows: list[tuple] = []
        genai_rows: list[tuple] = []
        capture_rows: list[tuple] = []

        # Track seat last_seen updates: (org_id, user_identifier) -> (account_uuid, team, min_ts, max_ts)
        seat_updates: dict[tuple[UUID, str], list] = {}

        # Track daily_user_stats deltas:
        # key = (org_id, day, user_identifier, agent_type, model, client_surface)
        # value = [team, req, err, sess, inp, out, cr, cc, cost, active_sec, tools, reported, estimated, subscription]
        daily_deltas: dict[tuple[UUID, date, str, str, str, str], list] = defaultdict(
            lambda: ["Unassigned", 0, 0, 0, 0, 0, 0, 0, Decimal(0), 0.0, 0, 0, 0, 0]
        )

        def _touch_seat(
            org_id: UUID,
            user_id: str,
            account_uuid: str | None,
            team: str,
            ts: datetime,
        ) -> None:
            if user_id == "unknown":
                return
            key = (org_id, user_id)
            cur = seat_updates.get(key)
            if cur is None:
                seat_updates[key] = [account_uuid, team, ts, ts]
            else:
                if account_uuid and not cur[0]:
                    cur[0] = account_uuid
                if team != "Unassigned" and cur[1] == "Unassigned":
                    cur[1] = team
                cur[2] = min(cur[2], ts)
                cur[3] = max(cur[3], ts)

        for item in batch:
            if isinstance(item, ApiEvent):
                cost, cost_source = self._resolve_cost(
                    item, rates.get((item.org_id, item.agent_type, item.model))
                )
                api_rows.append(
                    (
                        item.org_id,
                        item.occurred_at,
                        item.session_id,
                        item.user_identifier,
                        item.team_name,
                        item.agent_type,
                        item.client_surface,
                        item.client_version,
                        item.model,
                        item.event_type,
                        item.input_tokens,
                        item.output_tokens,
                        item.cache_read_tokens,
                        item.cache_creation_tokens,
                        cost,
                        item.duration_ms,
                        item.status_code,
                        item.error_type,
                        item.reasoning_tokens,
                        cost_source,
                    )
                )
                _touch_seat(
                    item.org_id,
                    item.user_identifier,
                    item.account_uuid,
                    item.team_name,
                    item.occurred_at,
                )
                dkey = (
                    item.org_id,
                    item.occurred_at.astimezone(UTC).date(),
                    item.user_identifier,
                    item.agent_type,
                    item.model,
                    item.client_surface,
                )
                agg = daily_deltas[dkey]
                if item.team_name != "Unassigned":
                    agg[0] = item.team_name
                if item.event_type == "api_request":
                    agg[1] += 1
                    agg[4] += item.input_tokens
                    agg[5] += item.output_tokens
                    agg[6] += item.cache_read_tokens
                    agg[7] += item.cache_creation_tokens
                    agg[8] = min(agg[8] + cost, _MAX_COST_USD)
                    agg[11] += cost_source == "reported"
                    agg[12] += cost_source == "estimated"
                    agg[13] += cost_source == "subscription"
                else:
                    agg[2] += 1

            elif isinstance(item, ToolEvent):
                tool_rows.append(
                    (
                        item.org_id,
                        item.occurred_at,
                        item.session_id,
                        item.user_identifier,
                        item.team_name,
                        item.agent_type,
                        item.tool_name,
                        item.decision,
                        item.success,
                        item.duration_ms,
                    )
                )
                _touch_seat(
                    item.org_id,
                    item.user_identifier,
                    item.account_uuid,
                    item.team_name,
                    item.occurred_at,
                )
                dkey = (
                    item.org_id,
                    item.occurred_at.astimezone(UTC).date(),
                    item.user_identifier,
                    item.agent_type,
                    "",
                    item.client_surface,
                )
                agg = daily_deltas[dkey]
                if item.team_name != "Unassigned":
                    agg[0] = item.team_name
                agg[10] += 1

            elif isinstance(item, ActivityMetric):
                metric_rows.append(
                    (
                        item.org_id,
                        item.occurred_at,
                        item.session_id,
                        item.user_identifier,
                        item.team_name,
                        item.agent_type,
                        item.metric_name,
                        item.value,
                    )
                )
                _touch_seat(
                    item.org_id,
                    item.user_identifier,
                    item.account_uuid,
                    item.team_name,
                    item.occurred_at,
                )
                # session_count is strictly driven by `claude_code.session.count` metrics
                if item.metric_name in ("sessions", "active_time_sec"):
                    dkey = (
                        item.org_id,
                        item.occurred_at.astimezone(UTC).date(),
                        item.user_identifier,
                        item.agent_type,
                        "",
                        item.client_surface,
                    )
                    agg = daily_deltas[dkey]
                    if item.team_name != "Unassigned":
                        agg[0] = item.team_name
                    if item.metric_name == "sessions":
                        if math.isfinite(item.value) and item.value > 0:
                            agg[3] = min(agg[3] + round(item.value), _MAX_INT32)
                    elif (
                        item.metric_name == "active_time_sec"
                        and math.isfinite(item.value)
                        and item.value > 0
                    ):
                        next_active = agg[9] + float(item.value)
                        if math.isfinite(next_active):
                            agg[9] = next_active

            elif isinstance(item, GenAiMetricPoint):
                genai_rows.append((
                    item.org_id, item.occurred_at, item.started_at, item.series_id, item.agent_type,
                    item.team_name, item.model, item.metric_name, item.source_metric,
                    item.cumulative, item.total, item.bounds, item.bucket_counts,
                ))
            elif isinstance(item, SeatPing):
                _touch_seat(
                    item.org_id,
                    item.user_identifier,
                    item.account_uuid,
                    item.team_name,
                    item.occurred_at,
                )
            elif isinstance(item, ContentCapture):
                # Previously queued records can predate edge redaction and text validation.
                (prompt, sensitive_prompt), (response, sensitive_response), (arguments, sensitive_arguments) = map(
                    clean_capture_field, (item.prompt_text, item.response_text, item.tool_arguments)
                )
                if not (prompt or response or arguments):
                    continue
                capture_rows.append((
                    item.org_id,
                    item.occurred_at,
                    item.session_id,
                    item.user_identifier,
                    item.team_name,
                    item.agent_type,
                    item.model,
                    item.tool_name,
                    item.capture_type,
                    prompt,
                    response,
                    arguments,
                    sum(len(text.encode("utf-8")) for text in (prompt, response, arguments) if text),
                    item.event_id,
                    item.has_sensitive_pattern or sensitive_prompt or sensitive_response or sensitive_arguments,
                ))

        if capture_rows:
            await conn.executemany(
                """
                INSERT INTO content_captures (
                    org_id, occurred_at, session_id, user_identifier, team_name,
                    agent_type, model, tool_name, capture_type,
                    prompt_text, response_text, tool_arguments, content_bytes, event_id, has_sensitive_pattern
                ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15)
                """,
                capture_rows,
            )

        if genai_rows:
            await conn.executemany(
                """
                INSERT INTO genai_metric_points (
                    org_id, occurred_at, started_at, series_id, agent_type, team_name,
                    model, metric_name, source_metric, cumulative, total, bounds, bucket_counts
                ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)
                """,
                genai_rows,
            )

        if api_rows:
            await conn.copy_records_to_table(
                "api_events",
                records=api_rows,
                columns=[
                    "org_id",
                    "occurred_at",
                    "session_id",
                    "user_identifier",
                    "team_name",
                    "agent_type",
                    "client_surface",
                    "client_version",
                    "model",
                    "event_type",
                    "input_tokens",
                    "output_tokens",
                    "cache_read_tokens",
                    "cache_creation_tokens",
                    "cost_usd",
                    "duration_ms",
                    "status_code",
                    "error_type",
                    "reasoning_tokens",
                    "cost_source",
                ],
            )
        if tool_rows:
            await conn.copy_records_to_table(
                "tool_events",
                records=tool_rows,
                columns=[
                    "org_id",
                    "occurred_at",
                    "session_id",
                    "user_identifier",
                    "team_name",
                    "agent_type",
                    "tool_name",
                    "decision",
                    "success",
                    "duration_ms",
                ],
            )
        if metric_rows:
            await conn.copy_records_to_table(
                "activity_metrics",
                records=metric_rows,
                columns=[
                    "org_id",
                    "occurred_at",
                    "session_id",
                    "user_identifier",
                    "team_name",
                    "agent_type",
                    "metric_name",
                    "value",
                ],
            )

        if seat_updates:
            await self._write_seats(conn, seat_updates)

        if daily_deltas:
            daily_records = [
                (
                    org_id,
                    day,
                    user_id,
                    vals[0],
                    agent_type,
                    model,
                    surface,
                    vals[1],
                    vals[2],
                    vals[3],
                    vals[4],
                    vals[5],
                    vals[6],
                    vals[7],
                    vals[8],
                    vals[9],
                    vals[10],
                    vals[11],
                    vals[12],
                    vals[13],
                )
                for (org_id, day, user_id, agent_type, model, surface), vals in sorted(
                    daily_deltas.items(), key=lambda kv: kv[0]
                )
            ]
            await conn.execute(
                """
                INSERT INTO daily_user_stats (
                    org_id, day, user_identifier, team_name, agent_type, model, client_surface,
                    request_count, error_count, session_count,
                    input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens,
                    cost_usd, active_time_seconds, tool_calls, reported_cost_count, estimated_cost_count,
                    subscription_cost_count
                )
                SELECT * FROM unnest(
                    $1::uuid[], $2::date[], $3::text[], $4::text[], $5::text[], $6::text[], $7::text[],
                    $8::int[], $9::int[], $10::int[],
                    $11::bigint[], $12::bigint[], $13::bigint[], $14::bigint[],
                    $15::numeric[], $16::float8[], $17::int[], $18::int[], $19::int[], $20::int[]
                ) ORDER BY 1, 2, 3, 5, 6, 7
                ON CONFLICT (org_id, day, user_identifier, agent_type, model, client_surface)
                DO UPDATE SET
                    team_name = CASE
                        WHEN daily_user_stats.team_name = 'Unassigned' AND EXCLUDED.team_name <> 'Unassigned'
                        THEN EXCLUDED.team_name
                        ELSE daily_user_stats.team_name
                    END,
                    request_count = LEAST(2147483647, daily_user_stats.request_count::bigint + EXCLUDED.request_count)::int,
                    error_count = LEAST(2147483647, daily_user_stats.error_count::bigint + EXCLUDED.error_count)::int,
                    session_count = LEAST(2147483647, daily_user_stats.session_count::bigint + EXCLUDED.session_count)::int,
                    input_tokens = daily_user_stats.input_tokens + EXCLUDED.input_tokens,
                    output_tokens = daily_user_stats.output_tokens + EXCLUDED.output_tokens,
                    cache_read_tokens = daily_user_stats.cache_read_tokens + EXCLUDED.cache_read_tokens,
                    cache_creation_tokens = daily_user_stats.cache_creation_tokens + EXCLUDED.cache_creation_tokens,
                    cost_usd = LEAST(999999.999999::numeric(12, 6), daily_user_stats.cost_usd::numeric + EXCLUDED.cost_usd::numeric)::numeric(12, 6),
                    active_time_seconds = daily_user_stats.active_time_seconds + EXCLUDED.active_time_seconds,
                    tool_calls = LEAST(2147483647, daily_user_stats.tool_calls::bigint + EXCLUDED.tool_calls)::int,
                    reported_cost_count = LEAST(2147483647, daily_user_stats.reported_cost_count::bigint + EXCLUDED.reported_cost_count)::int,
                    estimated_cost_count = LEAST(2147483647, daily_user_stats.estimated_cost_count::bigint + EXCLUDED.estimated_cost_count)::int,
                    subscription_cost_count = LEAST(2147483647, daily_user_stats.subscription_cost_count::bigint + EXCLUDED.subscription_cost_count)::int
                """,
                *zip(*daily_records, strict=True),
            )

    @staticmethod
    async def _missing_seats(
        conn: asyncpg.Connection, keys: list[tuple[UUID, str]],
    ) -> list[tuple[UUID, str]]:
        rows = await conn.fetch(
            """
            SELECT input.org_id, input.user_identifier
            FROM unnest($1::uuid[], $2::text[]) AS input(org_id, user_identifier)
            WHERE NOT EXISTS (
                SELECT 1 FROM seats s
                WHERE s.org_id = input.org_id AND s.user_identifier = input.user_identifier
            )
            ORDER BY input.org_id, input.user_identifier
            """,
            *zip(*keys, strict=True),
        )
        return [(row["org_id"], row["user_identifier"]) for row in rows]

    async def _write_seats(self, conn: asyncpg.Connection, seat_updates: dict[tuple[UUID, str], list]) -> None:
        keys = sorted(seat_updates)
        missing = await self._missing_seats(conn, keys)
        limits: dict[UUID, int | None] = {}
        licensed: Counter[UUID] = Counter()

        if settings.billing_enabled and missing:
            from metis.cloud.billing import resolve_effective_seat_limit

            org_ids = sorted({org_id for org_id, _ in missing})
            await conn.execute(
                """
                SELECT pg_advisory_xact_lock(lock_key)
                FROM (
                    SELECT DISTINCT hashtext('metis.seats:' || org_id::text) AS lock_key
                    FROM unnest($1::uuid[]) AS input(org_id)
                    ORDER BY lock_key
                ) ordered
                """,
                org_ids,
            )
            # Another writer may have enrolled these seats while we waited.
            missing = await self._missing_seats(conn, missing)
            if missing:
                remaining_orgs = sorted({org_id for org_id, _ in missing})
                sub_rows = await conn.fetch(
                    "SELECT org_id, plan, seat_limit, status FROM org_subscriptions WHERE org_id = ANY($1::uuid[])",
                    remaining_orgs,
                )
                limits = {
                    row["org_id"]: resolve_effective_seat_limit(
                        row["plan"], row["seat_limit"], row["status"]
                    )
                    for row in sub_rows
                }
                count_rows = await conn.fetch(
                    """
                    SELECT org_id, COUNT(*)::int AS licensed_count
                    FROM seats WHERE org_id = ANY($1::uuid[]) AND is_licensed = TRUE GROUP BY org_id
                    """,
                    remaining_orgs,
                )
                licensed.update({row["org_id"]: row["licensed_count"] for row in count_rows})

        new_rows = []
        for org_id, user_id in missing:
            account, team, first_seen, last_seen = seat_updates[org_id, user_id]
            limit = limits.get(org_id, 5) if settings.billing_enabled else None
            is_licensed = limit is None or licensed[org_id] < limit
            licensed[org_id] += int(is_licensed)
            new_rows.append((org_id, user_id, account, team, is_licensed, first_seen, last_seen))

        default_seat_cost = float(DEFAULT_APP_SETTINGS["default_seat_cost_usd"])
        inserted: set[tuple[UUID, str]] = set()
        if new_rows:
            rows = await conn.fetch(
                f"""
                INSERT INTO seats (
                    org_id, user_identifier, account_uuid, team_name, is_licensed,
                    monthly_seat_cost, first_seen_at, last_seen_at
                )
                SELECT
                    input.org_id,
                    input.user_identifier,
                    input.account_uuid,
                    input.team_name,
                    input.is_licensed,
                    COALESCE(
                        NULLIF(o.app_settings->>'default_seat_cost_usd', '')::numeric(10, 2),
                        {default_seat_cost:.2f}
                    ),
                    input.first_seen_at,
                    input.last_seen_at
                FROM unnest(
                    $1::uuid[], $2::text[], $3::text[], $4::text[], $5::boolean[], $6::timestamptz[], $7::timestamptz[]
                ) AS input(org_id, user_identifier, account_uuid, team_name, is_licensed, first_seen_at, last_seen_at)
                LEFT JOIN organizations o ON o.id = input.org_id
                ORDER BY 1, 2
                ON CONFLICT (org_id, user_identifier) DO NOTHING
                RETURNING org_id, user_identifier
                """,
                *zip(*new_rows, strict=True),
            )
            inserted = {(row["org_id"], row["user_identifier"]) for row in rows}

        updates = [(*key, *seat_updates[key]) for key in keys if key not in inserted]
        if updates:
            await conn.execute(
                """
                WITH input AS MATERIALIZED (
                    SELECT * FROM unnest(
                        $1::uuid[], $2::text[], $3::text[], $4::text[], $5::timestamptz[], $6::timestamptz[]
                    ) AS batch(org_id, user_identifier, account_uuid, team_name, first_seen_at, last_seen_at)
                ), locked AS MATERIALIZED (
                    SELECT s.org_id, s.user_identifier
                    FROM seats s JOIN input i USING (org_id, user_identifier)
                    ORDER BY s.org_id, s.user_identifier FOR UPDATE OF s
                )
                UPDATE seats s SET
                    account_uuid = COALESCE(s.account_uuid, i.account_uuid),
                    team_name = CASE
                        WHEN s.team_name = 'Unassigned' AND i.team_name <> 'Unassigned' THEN i.team_name
                        ELSE s.team_name
                    END,
                    first_seen_at = LEAST(s.first_seen_at, i.first_seen_at),
                    last_seen_at = GREATEST(s.last_seen_at, i.last_seen_at)
                FROM locked l JOIN input i USING (org_id, user_identifier)
                WHERE s.org_id = l.org_id AND s.user_identifier = l.user_identifier
                """,
                *zip(*updates, strict=True),
            )

        if inserted:
            new_audits = [
                (org_id, seat_updates[org_id, user_id][2], user_id, seat_updates[org_id, user_id][1])
                for org_id, user_id in sorted(inserted)
            ]
            await AnalyticsRepository.record_discovered_seats(conn, new_audits)
