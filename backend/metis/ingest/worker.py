from __future__ import annotations

import asyncio
import fnmatch
import logging
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

import asyncpg

from metis.config import settings
from metis.models import ActivityMetric, ApiEvent, IngestItem, SeatPing, ToolEvent

logger = logging.getLogger("metis.ingest.worker")


class IngestWorker:
    """Bounded asyncio.Queue consumer that batches writes via asyncpg COPY."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self.pool = pool
        self.queue: asyncio.Queue[IngestItem] = asyncio.Queue(
            maxsize=settings.ingest_queue_size
        )
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._pricing_cache: list[tuple[str, Decimal, Decimal, Decimal, Decimal]] = []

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

        while not self._stop_event.is_set() or not self.queue.empty():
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

    async def flush_batch(self, batch: list[IngestItem]) -> None:
        api_rows: list[tuple] = []
        tool_rows: list[tuple] = []
        metric_rows: list[tuple] = []

        # Track seat last_seen updates: (org_id, user_identifier) -> (account_uuid, team, min_ts, max_ts)
        seat_updates: dict[tuple[UUID, str], list] = {}

        # Track daily_user_stats deltas:
        # key = (org_id, day, user_identifier, model, client_surface)
        # value = [team, req, err, sess, inp, out, cr, cc, cost, active_sec, tools]
        daily_deltas: dict[tuple[UUID, date, str, str, str], list] = defaultdict(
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
                        "metric_name",
                        "value",
                    ],
                )

            if seat_updates:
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

            if daily_deltas:
                daily_records = [
                    (
                        org_id,
                        day,
                        user_id,
                        vals[0],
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
                    for (org_id, day, user_id, model, surface), vals in daily_deltas.items()
                ]
                await conn.executemany(
                    """
                    INSERT INTO daily_user_stats (
                        org_id, day, user_identifier, team_name, model, client_surface,
                        request_count, error_count, session_count,
                        input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens,
                        cost_usd, active_time_seconds, tool_calls
                    )
                    VALUES (
                        $1, $2, $3, $4, $5, $6,
                        $7, $8, $9,
                        $10, $11, $12, $13,
                        $14, $15, $16
                    )
                    ON CONFLICT (org_id, day, user_identifier, model, client_surface)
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
