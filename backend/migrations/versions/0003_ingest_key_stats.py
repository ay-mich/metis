"""Add ingest key usage statistics and daily performance rollups

Revision ID: 0003_ingest_key_stats
Revises: 0002_multi_agent_support
Create Date: 2026-11-28 00:00:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003_ingest_key_stats"
down_revision: str | None = "0002_multi_agent_support"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE ingest_keys
            ADD COLUMN IF NOT EXISTS first_used_at    TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS request_count    BIGINT NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS error_count      BIGINT NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS events_ingested  BIGINT NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS bytes_ingested   BIGINT NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS total_latency_ms BIGINT NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS logs_requests    BIGINT NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS metrics_requests BIGINT NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS traces_requests  BIGINT NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS last_status_code INT,
            ADD COLUMN IF NOT EXISTS last_signal      TEXT;
    """)

    # Backfill first_used_at for any existing keys that already have last_used_at
    op.execute("""
        UPDATE ingest_keys
        SET first_used_at = last_used_at
        WHERE first_used_at IS NULL AND last_used_at IS NOT NULL;
    """)

    op.execute("""
        CREATE TABLE IF NOT EXISTS ingest_key_daily_stats (
            key_id           UUID NOT NULL REFERENCES ingest_keys(id) ON DELETE CASCADE,
            org_id           UUID NOT NULL,
            day              DATE NOT NULL,
            request_count    BIGINT NOT NULL DEFAULT 0,
            error_count      BIGINT NOT NULL DEFAULT 0,
            events_ingested  BIGINT NOT NULL DEFAULT 0,
            bytes_ingested   BIGINT NOT NULL DEFAULT 0,
            total_latency_ms BIGINT NOT NULL DEFAULT 0,
            max_latency_ms   INT NOT NULL DEFAULT 0,
            logs_requests    BIGINT NOT NULL DEFAULT 0,
            metrics_requests BIGINT NOT NULL DEFAULT 0,
            traces_requests  BIGINT NOT NULL DEFAULT 0,
            PRIMARY KEY (key_id, day)
        );
        CREATE INDEX IF NOT EXISTS idx_ingest_key_daily_stats_org_day
            ON ingest_key_daily_stats (org_id, day DESC);
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS ingest_key_daily_stats;")
    op.execute("""
        ALTER TABLE ingest_keys
            DROP COLUMN IF EXISTS last_signal,
            DROP COLUMN IF EXISTS last_status_code,
            DROP COLUMN IF EXISTS traces_requests,
            DROP COLUMN IF EXISTS metrics_requests,
            DROP COLUMN IF EXISTS logs_requests,
            DROP COLUMN IF EXISTS total_latency_ms,
            DROP COLUMN IF EXISTS bytes_ingested,
            DROP COLUMN IF EXISTS events_ingested,
            DROP COLUMN IF EXISTS error_count,
            DROP COLUMN IF EXISTS request_count,
            DROP COLUMN IF EXISTS first_used_at;
    """)
