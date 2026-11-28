from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import UUID

import asyncpg
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig

from metis.config import settings

logger = logging.getLogger("metis.db")

PARTITIONED_TABLES = ("api_events", "tool_events", "activity_metrics")


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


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
                    sql = (
                        f"CREATE TABLE IF NOT EXISTS {part_name} "
                        f"PARTITION OF {table} "
                        f"FOR VALUES FROM ('{start.isoformat()} 00:00:00+00') "
                        f"TO ('{end.isoformat()} 00:00:00+00');"
                    )
                    await conn.execute(sql)
                    created.append(part_name)
        logger.info("Ensured %d monthly partitions (2 months ahead).", len(created))
        return created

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


async def bootstrap_default_org(pool: asyncpg.Pool) -> tuple[UUID, str | None]:
    """Ensure default org exists and create an initial ingest key on first boot.

    Returns (org_id, plaintext_initial_key_if_created).
    """
    async with pool.acquire() as conn:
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

        existing_key = await conn.fetchval(
            "SELECT id FROM ingest_keys WHERE org_id = $1 AND revoked_at IS NULL LIMIT 1",
            org_id,
        )
        if existing_key is not None:
            return org_id, None

        raw_key = settings.initial_ingest_key.strip() or f"mt_live_{secrets.token_urlsafe(24)}"
        key_prefix = raw_key[:14]
        key_hash = hash_api_key(raw_key)

        await conn.execute(
            """
            INSERT INTO ingest_keys (org_id, name, key_prefix, key_hash)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (key_hash) DO NOTHING
            """,
            org_id,
            "Default Ingest Key",
            key_prefix,
            key_hash,
        )
        return org_id, raw_key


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
