from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal
from uuid import UUID

import asyncpg
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig

from metis.analytics.repository import AnalyticsRepository
from metis.config import settings
from metis.tenant import control_connection

logger = logging.getLogger("metis.db")

PARTITIONED_TABLES = ("api_events", "tool_events", "activity_metrics")
EDGE_RUNTIME_ROLE = "metis_edge_runtime"
WORKER_RUNTIME_ROLE = "metis_worker_runtime"


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def safe_key_prefix(raw_key: str) -> str:
    """Derive a display prefix without exposing short secrets in full."""
    if len(raw_key) >= 24:
        return raw_key[:14]
    return raw_key[: min(6, max(1, len(raw_key) // 3))]


def run_alembic_migrations(database_url: str | None = None) -> None:
    """Run Alembic migrations synchronously on startup."""
    cwd_ini = Path.cwd() / "alembic.ini"
    backend_root = Path.cwd() if cwd_ini.is_file() else Path(__file__).resolve().parent.parent
    alembic_ini = backend_root / "alembic.ini"
    cfg = AlembicConfig(str(alembic_ini))
    cfg.set_main_option("script_location", str(backend_root / "migrations"))
    cfg.attributes["database_url"] = database_url or settings.migration_database_url or settings.database_url
    alembic_command.upgrade(cfg, "head")
    logger.info("Alembic migrations are up to date.")


def manage_schema_on_startup() -> bool:
    is_shared = settings.deployment_mode == "shared"
    if is_shared and settings.metis_manage_schema:
        raise RuntimeError("Run migrations and partition maintenance in separate jobs in shared mode")
    if settings.metis_manage_schema is None:
        return not is_shared
    return settings.metis_manage_schema


async def validate_runtime_database(conn: asyncpg.Connection, roles: tuple[str, ...]) -> None:
    """Check the effective login, including privileges it can assume through membership."""
    elevated = await conn.fetchval(
        """
        SELECT session_user <> current_user
          OR EXISTS (
              SELECT 1 FROM pg_roles
              WHERE (rolsuper OR rolcreaterole OR rolcreatedb OR rolbypassrls OR rolreplication
                     OR rolname::text = ANY(ARRAY[
                         'pg_read_all_data',
                         'pg_write_all_data',
                         'pg_execute_server_program',
                         'pg_read_server_files',
                         'pg_write_server_files'
                     ])
                     OR has_schema_privilege(oid, 'public', 'CREATE'))
                AND pg_has_role(oid, 'MEMBER')
          )
          OR EXISTS (
              SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
              WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'S')
                AND pg_has_role(c.relowner, 'MEMBER')
          )
        """
    )
    if elevated:
        raise RuntimeError("Shared mode requires an unprivileged PostgreSQL runtime login")
    has_roles = await conn.fetchval(
        """
        SELECT count(*) = cardinality($1::text[])
        FROM pg_roles
        WHERE rolname::text = ANY($1::text[]) AND pg_has_role(oid, 'USAGE')
        """,
        list(roles),
    )
    if not has_roles:
        raise RuntimeError(f"Database login must inherit {', '.join(roles)}")
    disallowed = [role for role in ("metis_edge_runtime", "metis_worker_runtime") if role not in roles]
    if disallowed:
        has_disallowed = await conn.fetchval(
            """
            SELECT EXISTS (
                SELECT 1 FROM pg_roles
                WHERE rolname::text = ANY($1::text[]) AND pg_has_role(oid, 'MEMBER')
            )
            """,
            disallowed,
        )
        if has_disallowed:
            raise RuntimeError(f"Database login must not inherit {', '.join(disallowed)}")


async def create_runtime_pool(process: Literal["edge", "worker"]) -> asyncpg.Pool:
    pool = await asyncpg.create_pool(
        dsn=settings.database_url,
        min_size=2,
        max_size=15,
        command_timeout=30,
        server_settings={"timezone": "UTC", "search_path": "public"},
    )
    if settings.deployment_mode == "shared":
        roles = (WORKER_RUNTIME_ROLE,) if process == "worker" else (EDGE_RUNTIME_ROLE,)
        if process == "edge" and (
            settings.ingest_backend == "memory" or settings.metis_run_mode == "all"
        ):
            roles += (WORKER_RUNTIME_ROLE,)
        try:
            async with pool.acquire() as conn:
                await validate_runtime_database(conn, roles)
        except BaseException:
            await pool.close()
            raise
    return pool


async def get_default_org_id(pool: asyncpg.Pool) -> UUID:
    # Local workers may start while the edge is still initializing the database.
    for attempt in range(15):
        try:
            async with control_connection(pool) as conn:
                org_id = await conn.fetchval(
                    "SELECT id FROM organizations WHERE slug = $1", settings.default_org_slug
                )
        except asyncpg.UndefinedTableError:
            org_id = None
        if org_id is not None:
            return org_id
        if attempt < 14:
            await asyncio.sleep(2)
    raise RuntimeError(
        "The default workspace is missing. Run metis.db_admin migrate for shared mode "
        "or start the dashboard edge first in local mode."
    )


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
        now = datetime.now(UTC)
        cutoff = (now - timedelta(days=days)).date()
        cutoff_time = datetime.combine(cutoff, datetime.min.time(), tzinfo=UTC)
        dropped: list[str] = []

        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT set_config('metis.control_plane', 'on', true)")
            await self._prune_platform_telemetry(conn, now)
            await conn.execute(
                """
                DELETE FROM content_captures c
                USING organizations o
                WHERE c.org_id = o.id
                  AND c.occurred_at < $1::timestamptz - make_interval(days => GREATEST(1, LEAST(90, o.content_retention_days)))
                """,
                now,
            )
            if days <= 0:
                return []
            for table in PARTITIONED_TABLES:
                rows = await conn.fetch(
                    """
                    SELECT child.relname AS partition_name
                    FROM pg_catalog.pg_inherits
                    JOIN pg_catalog.pg_class parent ON pg_inherits.inhparent = parent.oid
                    JOIN pg_catalog.pg_class child ON pg_inherits.inhrelid = child.oid
                    WHERE parent.oid = to_regclass($1) AND child.relnamespace = parent.relnamespace
                    """,
                    table,
                )
                prefix = f"{table}_"
                for row in rows:
                    part_name: str = row["partition_name"]
                    if not part_name.startswith(prefix):
                        continue
                    suffix = part_name[len(prefix) :]
                    if not re.fullmatch(r"[0-9]{4}_(?:0[1-9]|1[0-2])", suffix):
                        continue
                    year, month = map(int, suffix.split("_"))
                    if not 1 <= year < 9999:
                        continue
                    _, end = month_bounds(year, month)
                    if end < cutoff:
                        await conn.execute(f"DROP TABLE IF EXISTS {part_name};")
                        dropped.append(part_name)
                await conn.execute(
                    f"DELETE FROM {table}_default WHERE occurred_at < $1",
                    cutoff_time,
                )
            await conn.execute("DELETE FROM daily_user_stats WHERE day < $1", cutoff)
            await conn.execute("DELETE FROM genai_metric_points WHERE occurred_at < $1", cutoff_time)
            await conn.execute("DELETE FROM otlp_schema_observations WHERE last_seen_at < $1", cutoff_time)
            await conn.execute("DELETE FROM ingest_key_daily_stats WHERE day < $1", cutoff)
            await conn.execute(
                "DELETE FROM ingest_event_identities WHERE received_at < $1",
                cutoff_time,
            )
            replay_days = max(1, settings.stream_replay_retention_days)
            await conn.execute(
                "DELETE FROM ingest_stream_offsets WHERE applied_at < $1",
                now - timedelta(days=replay_days),
            )
        if dropped:
            logger.info("Dropped %d expired partitions: %s", len(dropped), ", ".join(dropped))
        return dropped

    @staticmethod
    async def _prune_platform_telemetry(conn: asyncpg.Connection, now: datetime) -> None:
        security_cutoff = now - timedelta(days=settings.security_event_retention_days)
        platform_cutoff = now - timedelta(days=settings.platform_telemetry_retention_days)
        await conn.execute("DELETE FROM platform_auth_events WHERE occurred_at < $1", security_cutoff)
        await conn.execute("DELETE FROM platform_dlq_events WHERE occurred_at < $1", security_cutoff)
        await conn.execute("DELETE FROM platform_http_hourly WHERE bucket_hour < $1", platform_cutoff)
        await conn.execute("DELETE FROM platform_workspace_http_hourly WHERE bucket_hour < $1", platform_cutoff)
        await conn.execute("DELETE FROM platform_pipeline_hourly WHERE bucket_hour < $1", platform_cutoff)
        await conn.execute(
            "DELETE FROM platform_instance_snapshots WHERE captured_at < $1", platform_cutoff
        )
        await conn.execute(
            "DELETE FROM audit_logs WHERE occurred_at < $1",
            now - timedelta(days=settings.audit_log_retention_days),
        )
        await conn.execute("DELETE FROM dashboard_sessions WHERE expires_at <= $1", now)
        await conn.execute("DELETE FROM oidc_auth_states WHERE expires_at <= $1", now)
        await conn.execute(
            "DELETE FROM workspace_invitations WHERE expires_at <= $1 OR (accepted_at IS NOT NULL AND accepted_at < $2)",
            now,
            security_cutoff,
        )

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


async def bootstrap_default_org(pool: asyncpg.Pool, *, register_ingest_key: bool = True) -> UUID:
    """Ensure the default org exists and register an optional operator-supplied key."""
    async with control_connection(pool, transaction=True) as conn:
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

        if not register_ingest_key:
            return org_id
        raw_key = settings.initial_ingest_key.strip()
        if not raw_key:
            return org_id

        existing_key = await conn.fetchval(
            """
            SELECT id FROM ingest_keys WHERE org_id = $1 AND revoked_at IS NULL
            AND (expires_at IS NULL OR expires_at > statement_timestamp())
            LIMIT 1
            """,
            org_id,
        )
        if existing_key is not None:
            return org_id

        if (
            not raw_key.startswith("mt_live_")
            or len(raw_key) != 40
            or not all(ch.isascii() and (ch.isalnum() or ch in "-_") for ch in raw_key[8:])
            or len(set(raw_key[8:])) < 16
        ):
            raise ValueError("INITIAL_INGEST_KEY must use the generated Metis key format")

        key_prefix = safe_key_prefix(raw_key)
        key_hash = hash_api_key(raw_key)

        key_id = await conn.fetchval(
            """
            INSERT INTO ingest_keys (org_id, name, key_prefix, key_hash, expires_at)
            VALUES ($1, $2, $3, $4, NOW() + make_interval(days => $5::int))
            ON CONFLICT (key_hash) DO NOTHING
            RETURNING id
            """,
            org_id,
            "Default Ingest Key",
            key_prefix,
            key_hash,
            settings.ingest_key_lifetime_days,
        )
        if key_id is not None:
            if settings.deployment_mode == "shared":
                await conn.execute("SELECT set_config('metis.tenant_id', $1, true)", str(org_id))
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
    async with control_connection(pool) as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO organizations (name, slug, plan_tier, onboarding_completed)
            VALUES ('Acme Corp (Demo)', 'demo', 'demo', TRUE)
            ON CONFLICT (slug) DO UPDATE SET name = organizations.name
            WHERE organizations.plan_tier = 'demo'
            RETURNING id
            """
        )
        if row is None:
            raise RuntimeError("The reserved demo slug belongs to a non-demo organization")
        return row["id"]
