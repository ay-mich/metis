from __future__ import annotations

import asyncio
import fnmatch
import json
import logging
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

import asyncpg

from metis.config import settings
from metis.models import (
    ActivityMetric,
    ApiEvent,
    IngestItem,
    KeyUsageEvent,
    SeatPing,
    ToolEvent,
)

logger = logging.getLogger("metis.ingest.worker")


class IngestWorker:
    """Bounded asyncio.Queue consumer that batches writes via asyncpg COPY."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self.pool = pool
        self.queue: asyncio.Queue[IngestItem] = asyncio.Queue(
            maxsize=settings.ingest_queue_size
        )
        self._key_usage_buffer: list[KeyUsageEvent] = []
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._pricing_cache: list[tuple[str, Decimal, Decimal, Decimal, Decimal]] = []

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

    def enqueue_many(self, items: list[IngestItem]) -> bool:
        """Non-blocking enqueue. Returns False if queue is full."""
        if self.queue.qsize() + len(items) > self.queue.maxsize:
            return False
        for item in items:
            try:
                self.queue.put_nowait(item)
            except asyncio.QueueFull:
                return False
        return True

    async def start(self) -> None:
        await self._refresh_pricing_cache()
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run(), name="metis-ingest-worker")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            await self._task
            self._task = None

    async def _refresh_pricing_cache(self) -> None:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT model_pattern, input_per_1m, output_per_1m,
                       cache_write_per_1m, cache_read_per_1m
                FROM model_pricing
                """
            )
        self._pricing_cache = [
            (
                r["model_pattern"].replace("%", "*"),
                Decimal(r["input_per_1m"]),
                Decimal(r["output_per_1m"]),
                Decimal(r["cache_write_per_1m"]),
                Decimal(r["cache_read_per_1m"]),
            )
            for r in rows
        ]

    def _estimate_cost(self, ev: ApiEvent) -> Decimal:
        if ev.cost_usd > 0 or ev.event_type != "api_request":
            return ev.cost_usd
        model_l = ev.model.lower()
        for pattern, inp, out, cw, cr in self._pricing_cache:
            if fnmatch.fnmatch(model_l, pattern.lower()):
                per_m = Decimal(1000000)
                cost = (
                    Decimal(ev.input_tokens) * inp
                    + Decimal(ev.output_tokens) * out
                    + Decimal(ev.cache_creation_tokens) * cw
                    + Decimal(ev.cache_read_tokens) * cr
                ) / per_m
                return cost.quantize(Decimal("0.000001"))
        return Decimal(0)

    async def _run(self) -> None:
        batch: list[IngestItem] = []
        batch_size = settings.ingest_batch_size
        flush_interval = settings.ingest_flush_interval_sec

        while not self._stop_event.is_set() or not self.queue.empty() or self._key_usage_buffer:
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
                    await self.flush_batch(batch)
                except Exception:
                    logger.exception("Failed to flush ingest batch of %d items", len(batch))
                finally:
                    batch.clear()

            key_events = self._drain_key_usage()
            if key_events:
                try:
                    await self.flush_key_usage(key_events)
                except Exception:
                    logger.exception(
                        "Failed to flush %d key usage telemetry events", len(key_events)
                    )

    async def flush_key_usage(self, events: list[KeyUsageEvent]) -> None:
        """Aggregate and persist per-key usage statistics and daily rollups."""
        if not events:
            return

        # Per-key lifetime deltas:
        # key_id -> [min_ts, max_ts, req, err, ev_cnt, bytes, lat_ms, logs, metrics, traces, last_status, last_signal]
        key_totals: dict[UUID, list] = {}
        # Per-key daily deltas:
        # (key_id, org_id, day) -> [req, err, ev_cnt, bytes, lat_ms, max_lat, logs, metrics, traces]
        daily_totals: dict[tuple[UUID, UUID, date], list] = {}

        for ev in events:
            is_logs = 1 if ev.signal == "logs" else 0
            is_metrics = 1 if ev.signal == "metrics" else 0
            is_traces = 1 if ev.signal == "traces" else 0
            err = 1 if ev.is_error else 0

            kt = key_totals.get(ev.key_id)
            if kt is None:
                key_totals[ev.key_id] = [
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

            dkey = (ev.key_id, ev.org_id, ev.occurred_at.date())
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
                WHERE id = $1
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
                    )
                    for key_id, vals in key_totals.items()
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
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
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

    async def flush_batch(self, batch: list[IngestItem]) -> None:
        api_rows: list[tuple] = []
        tool_rows: list[tuple] = []
        metric_rows: list[tuple] = []

        # Track seat last_seen updates: (org_id, user_identifier) -> (account_uuid, team, min_ts, max_ts)
        seat_updates: dict[tuple[UUID, str], list] = {}

        # Track daily_user_stats deltas:
        # key = (org_id, day, user_identifier, agent_type, model, client_surface)
        # value = [team, req, err, sess, inp, out, cr, cc, cost, active_sec, tools]
        daily_deltas: dict[tuple[UUID, date, str, str, str, str], list] = defaultdict(
            lambda: ["Unassigned", 0, 0, 0, 0, 0, 0, 0, Decimal(0), 0.0, 0]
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
                cost = self._estimate_cost(item)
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
                    item.occurred_at.date(),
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
                    agg[8] += cost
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
                    item.occurred_at.date(),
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
                        item.occurred_at.date(),
                        item.user_identifier,
                        item.agent_type,
                        "",
                        item.client_surface,
                    )
                    agg = daily_deltas[dkey]
                    if item.team_name != "Unassigned":
                        agg[0] = item.team_name
                    if item.metric_name == "sessions":
                        agg[3] += round(item.value)
                    elif item.metric_name == "active_time_sec":
                        agg[9] += float(item.value)

            elif isinstance(item, SeatPing):
                _touch_seat(
                    item.org_id,
                    item.user_identifier,
                    item.account_uuid,
                    item.team_name,
                    item.occurred_at,
                )

        async with self.pool.acquire() as conn, conn.transaction():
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
                # Identify genuinely new accounts before upserting so we can record them in audit_logs
                org_users: dict[UUID, list[str]] = defaultdict(list)
                for org_id, user_id in seat_updates:
                    org_users[org_id].append(user_id)

                existing_pairs: set[tuple[UUID, str]] = set()
                for org_id, user_ids in org_users.items():
                    existing_rows = await conn.fetch(
                        """
                        SELECT user_identifier
                        FROM seats
                        WHERE org_id = $1 AND user_identifier = ANY($2::text[])
                        """,
                        org_id,
                        user_ids,
                    )
                    for r in existing_rows:
                        existing_pairs.add((org_id, r["user_identifier"]))

                seat_records = [
                    (org_id, user_id, vals[0], vals[1], vals[2], vals[3])
                    for (org_id, user_id), vals in seat_updates.items()
                ]
                await conn.executemany(
                    """
                    INSERT INTO seats (
                        org_id, user_identifier, account_uuid, team_name,
                        is_licensed, first_seen_at, last_seen_at
                    )
                    VALUES ($1, $2, $3, $4, TRUE, $5, $6)
                    ON CONFLICT (org_id, user_identifier) DO UPDATE SET
                        account_uuid = COALESCE(seats.account_uuid, EXCLUDED.account_uuid),
                        team_name = CASE
                            WHEN seats.team_name = 'Unassigned' AND EXCLUDED.team_name <> 'Unassigned'
                            THEN EXCLUDED.team_name
                            ELSE seats.team_name
                        END,
                        first_seen_at = LEAST(
                            COALESCE(seats.first_seen_at, EXCLUDED.first_seen_at),
                            EXCLUDED.first_seen_at
                        ),
                        last_seen_at = GREATEST(
                            COALESCE(seats.last_seen_at, EXCLUDED.last_seen_at),
                            EXCLUDED.last_seen_at
                        )
                    """,
                    seat_records,
                )

                new_audit_records = [
                    (
                        org_id,
                        vals[2],
                        "system (telemetry)",
                        "account",
                        "account.discovered",
                        "seat",
                        user_id,
                        f"New account discovered from telemetry: {user_id} ({vals[1]})",
                        json.dumps({"team_name": {"from": None, "to": vals[1]}}),
                    )
                    for (org_id, user_id), vals in seat_updates.items()
                    if (org_id, user_id) not in existing_pairs
                ]
                if new_audit_records:
                    await conn.executemany(
                        """
                        INSERT INTO audit_logs (
                            org_id, occurred_at, actor, category, action,
                            entity_type, entity_id, summary, changes
                        )
                        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb)
                        """,
                        new_audit_records,
                    )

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
                    )
                    for (org_id, day, user_id, agent_type, model, surface), vals in daily_deltas.items()
                ]
                await conn.executemany(
                    """
                    INSERT INTO daily_user_stats (
                        org_id, day, user_identifier, team_name, agent_type, model, client_surface,
                        request_count, error_count, session_count,
                        input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens,
                        cost_usd, active_time_seconds, tool_calls
                    )
                    VALUES (
                        $1, $2, $3, $4, $5, $6, $7,
                        $8, $9, $10,
                        $11, $12, $13, $14,
                        $15, $16, $17
                    )
                    ON CONFLICT (org_id, day, user_identifier, agent_type, model, client_surface)
                    DO UPDATE SET
                        team_name = CASE
                            WHEN daily_user_stats.team_name = 'Unassigned' AND EXCLUDED.team_name <> 'Unassigned'
                            THEN EXCLUDED.team_name
                            ELSE daily_user_stats.team_name
                        END,
                        request_count = daily_user_stats.request_count + EXCLUDED.request_count,
                        error_count = daily_user_stats.error_count + EXCLUDED.error_count,
                        session_count = daily_user_stats.session_count + EXCLUDED.session_count,
                        input_tokens = daily_user_stats.input_tokens + EXCLUDED.input_tokens,
                        output_tokens = daily_user_stats.output_tokens + EXCLUDED.output_tokens,
                        cache_read_tokens = daily_user_stats.cache_read_tokens + EXCLUDED.cache_read_tokens,
                        cache_creation_tokens = daily_user_stats.cache_creation_tokens + EXCLUDED.cache_creation_tokens,
                        cost_usd = daily_user_stats.cost_usd + EXCLUDED.cost_usd,
                        active_time_seconds = daily_user_stats.active_time_seconds + EXCLUDED.active_time_seconds,
                        tool_calls = daily_user_stats.tool_calls + EXCLUDED.tool_calls
                    """,
                    daily_records,
                )
