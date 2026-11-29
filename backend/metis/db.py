from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import UUID

import asyncpg
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig

from metis.analytics.repository import AnalyticsRepository
from metis.config import settings

logger = logging.getLogger("metis.db")

PARTITIONED_TABLES = ("api_events", "tool_events", "activity_metrics")


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def safe_key_prefix(raw_key: str) -> str:
    """Derive a display prefix without exposing short secrets in full."""
    if len(raw_key) >= 24:
        return raw_key[:14]
    return raw_key[: min(6, max(1, len(raw_key) // 3))]


def run_alembic_migrations() -> None:
    """Run Alembic migrations synchronously on startup."""
    cwd_ini = Path.cwd() / "alembic.ini"
    backend_root = Path.cwd() if cwd_ini.is_file() else Path(__file__).resolve().parent.parent
    alembic_ini = backend_root / "alembic.ini"
    cfg = AlembicConfig(str(alembic_ini))
    cfg.set_main_option("script_location", str(backend_root / "migrations"))
    alembic_command.upgrade(cfg, "head")
    logger.info("Alembic migrations are up to date.")


def month_bounds(year: int, month: int) -> tuple[date, date]:
    start = date(year, month, 1)
    if month == 12:
        end = date(year + 1, 1, 1)
    else:
        end = date(year, month + 1, 1)
    return start, end


def target_partition_months(
    reference: date | None = None,
    months_behind: int = 1,
    months_ahead: int = 2,
) -> list[tuple[int, int]]:
    """Return (year, month) tuples from months_behind through months_ahead."""
    ref = reference or datetime.now(UTC).date()
    total_months = ref.year * 12 + (ref.month - 1)
    result: list[tuple[int, int]] = []
    for offset in range(-months_behind, months_ahead + 1):
        m_index = total_months + offset
        result.append((m_index // 12, (m_index % 12) + 1))
    return result


class PartitionManager:
    """Pre-creates monthly partitions (+2 months ahead) and drops expired partitions."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self.pool = pool
        self._task: asyncio.Task[None] | None = None

    async def ensure_partitions(
        self,
        reference: date | None = None,
        months_ahead: int | None = None,
    ) -> list[str]:
        ahead = months_ahead if months_ahead is not None else settings.partition_months_ahead
        months = target_partition_months(reference=reference, months_behind=1, months_ahead=ahead)
        created: list[str] = []

        async with self.pool.acquire() as conn:
            for table in PARTITIONED_TABLES:
                for year, month in months:
                    start, end = month_bounds(year, month)
                    part_name = f"{table}_{year:04d}_{month:02d}"
                    if await conn.fetchval("SELECT to_regclass($1)", part_name) is None:
                        await self._ensure_partition(conn, table, part_name, start, end)
                    created.append(part_name)
        logger.info("Ensured %d monthly partitions (%d months ahead).", len(created), ahead)
        return created

    async def _ensure_partition(
        self, conn: asyncpg.Connection, table: str, partition: str, start: date, end: date
    ) -> None:
        # Identifiers and bounds come from the fixed table registry and month arithmetic.
        default = f"{table}_default"
        bounds = f"FOR VALUES FROM ('{start.isoformat()} 00:00:00+00') TO ('{end.isoformat()} 00:00:00+00')"
        since = datetime.combine(start, datetime.min.time(), tzinfo=UTC)
        until = datetime.combine(end, datetime.min.time(), tzinfo=UTC)
        async with conn.transaction():
            await conn.execute(f"LOCK TABLE ONLY {table}, {default} IN ACCESS EXCLUSIVE MODE")
            if await conn.fetchval("SELECT to_regclass($1)", partition) is not None:
                return
            has_default_rows = await conn.fetchval(
                f"SELECT EXISTS (SELECT 1 FROM {default} WHERE occurred_at >= $1 AND occurred_at < $2)",
                since, until,
            )
            if not has_default_rows:
                await conn.execute(f"CREATE TABLE {partition} PARTITION OF {table} {bounds}")
                return
            await conn.execute(f"CREATE TABLE {partition} (LIKE {table} INCLUDING ALL)")
            # Move complete rows, including fields added by future migrations, atomically.
            await conn.execute(
                f"""
                WITH moved AS (
                    DELETE FROM {default} WHERE occurred_at >= $1 AND occurred_at < $2
                    RETURNING *
                )
                INSERT INTO {partition} SELECT * FROM moved
                """,
                since, until,
            )
            await conn.execute(f"ALTER TABLE {table} ATTACH PARTITION {partition} {bounds}")

    async def drop_expired_partitions(self, retention_days: int | None = None) -> list[str]:
        days = retention_days if retention_days is not None else settings.retention_days
        if days <= 0:
            return []
        cutoff = (datetime.now(UTC) - timedelta(days=days)).date()
        dropped: list[str] = []

        async with self.pool.acquire() as conn:
            for table in PARTITIONED_TABLES:
                rows = await conn.fetch(
                    """
                    SELECT child.relname AS partition_name
                    FROM pg_inherits
                    JOIN pg_class parent ON pg_inherits.inhparent = parent.oid
                    JOIN pg_class child ON pg_inherits.inhrelid = child.oid
                    WHERE parent.relname = $1
                    """,
                    table,
                )
                prefix = f"{table}_"
                for row in rows:
                    part_name: str = row["partition_name"]
                    if part_name.endswith("_default") or not part_name.startswith(prefix):
                        continue
                    suffix = part_name[len(prefix) :]
                    parts = suffix.split("_")
                    if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit()):
                        continue
                    year, month = int(parts[0]), int(parts[1])
                    _, end = month_bounds(year, month)
                    if end < cutoff:
                        await conn.execute(f"DROP TABLE IF EXISTS {part_name};")
                        dropped.append(part_name)
            await conn.execute(
                "DELETE FROM ingest_event_identities WHERE received_at < $1",
                datetime.combine(cutoff, datetime.min.time(), tzinfo=UTC),
            )
            replay_days = max(1, settings.stream_replay_retention_days)
            replay_cutoff = datetime.now(UTC) - timedelta(days=replay_days)
            await conn.execute(
                "DELETE FROM ingest_stream_offsets WHERE applied_at < $1",
                replay_cutoff,
            )
        if dropped:
            logger.info("Dropped %d expired partitions: %s", len(dropped), ", ".join(dropped))
        return dropped

    def start_daily_loop(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="metis-partition-manager")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(24 * 60 * 60)
            try:
                await self.ensure_partitions()
                await self.drop_expired_partitions()
            except Exception:
                logger.exception("PartitionManager daily run failed")


async def bootstrap_default_org(pool: asyncpg.Pool) -> UUID:
    """Ensure the default org exists and register an optional operator-supplied key."""
    async with pool.acquire() as conn, conn.transaction():
        org_row = await conn.fetchrow(
            """
            INSERT INTO organizations (name, slug, plan_tier)
            VALUES ($1, $2, 'self_hosted')
            ON CONFLICT (slug) DO UPDATE SET name = organizations.name
            RETURNING id
            """,
            settings.default_org_name,
            settings.default_org_slug,
        )
        org_id: UUID = org_row["id"]

        raw_key = settings.initial_ingest_key.strip()
        if not raw_key:
            return org_id

        existing_key = await conn.fetchval(
            "SELECT id FROM ingest_keys WHERE org_id = $1 AND revoked_at IS NULL LIMIT 1",
            org_id,
        )
        if existing_key is not None:
            return org_id

        key_prefix = safe_key_prefix(raw_key)
        key_hash = hash_api_key(raw_key)

        key_id = await conn.fetchval(
            """
            INSERT INTO ingest_keys (org_id, name, key_prefix, key_hash)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (key_hash) DO NOTHING
            RETURNING id
            """,
            org_id,
            "Default Ingest Key",
            key_prefix,
            key_hash,
        )
        if key_id is not None:
            await AnalyticsRepository(pool).record_audit_log(
                org_id=org_id,
                actor="system",
                category="api_key",
                action="api_key.created",
                entity_type="ingest_key",
                entity_id=str(key_id),
                summary=f"Registered configured ingest key ({key_prefix}…)",
                changes={"key_prefix": {"from": None, "to": key_prefix}},
                connection=conn,
            )
        return org_id


async def bootstrap_demo_org(pool: asyncpg.Pool) -> UUID:
    """Ensure the isolated Demo Workspace organization exists (slug='demo')."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO organizations (name, slug, plan_tier, onboarding_completed)
            VALUES ('Acme Corp (Demo)', 'demo', 'demo', TRUE)
            ON CONFLICT (slug) DO UPDATE SET name = organizations.name
            RETURNING id
            """
        )
        return row["id"]
