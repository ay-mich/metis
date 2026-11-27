"""Initial Metis schema with partitioned event tables and default partitions

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-11-27 00:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto;")

    # 1. Relational & Multi-Tenant Tables
    op.execute("""
        CREATE TABLE organizations (
            id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            name        TEXT NOT NULL,
            slug        TEXT NOT NULL UNIQUE,
            plan_tier   TEXT NOT NULL DEFAULT 'self_hosted',
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
        );
    """)

    op.execute("""
        CREATE TABLE ingest_keys (
            id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            org_id       UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            name         TEXT NOT NULL,
            key_prefix   TEXT NOT NULL,
            key_hash     TEXT NOT NULL UNIQUE,
            default_team TEXT,
            revoked_at   TIMESTAMPTZ,
            last_used_at TIMESTAMPTZ,
            created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX idx_ingest_keys_org ON ingest_keys (org_id);
    """)

    op.execute("""
        CREATE TABLE seats (
            id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            org_id            UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            user_identifier   TEXT NOT NULL,
            account_uuid      TEXT,
            display_name      TEXT,
            team_name         TEXT NOT NULL DEFAULT 'Unassigned',
            is_licensed       BOOLEAN NOT NULL DEFAULT TRUE,
            monthly_seat_cost NUMERIC(10, 2) NOT NULL DEFAULT 0,
            first_seen_at     TIMESTAMPTZ,
            last_seen_at      TIMESTAMPTZ,
            created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (org_id, user_identifier)
        );
        CREATE INDEX idx_seats_org_team ON seats (org_id, team_name);
        CREATE INDEX idx_seats_org_last_seen ON seats (org_id, last_seen_at DESC NULLS LAST);
    """)

    op.execute("""
        CREATE TABLE model_pricing (
            model_pattern      TEXT PRIMARY KEY,
            input_per_1m       NUMERIC(10, 4) NOT NULL,
            output_per_1m      NUMERIC(10, 4) NOT NULL,
            cache_write_per_1m NUMERIC(10, 4) NOT NULL,
            cache_read_per_1m  NUMERIC(10, 4) NOT NULL,
            updated_at         TIMESTAMPTZ NOT NULL DEFAULT now()
        );
    """)

    # Seed standard Anthropic model pricing (USD per 1M tokens) as fallback
    op.execute("""
        INSERT INTO model_pricing (model_pattern, input_per_1m, output_per_1m, cache_write_per_1m, cache_read_per_1m)
        VALUES
            ('claude-opus-4%',      15.0000, 75.0000, 18.7500, 1.5000),
            ('claude-sonnet-4%',     3.0000, 15.0000,  3.7500, 0.3000),
            ('claude-3-7-sonnet%',   3.0000, 15.0000,  3.7500, 0.3000),
            ('claude-3-5-sonnet%',   3.0000, 15.0000,  3.7500, 0.3000),
            ('claude-haiku-4%',      0.8000,  4.0000,  1.0000, 0.0800),
            ('claude-3-5-haiku%',    0.8000,  4.0000,  1.0000, 0.0800)
        ON CONFLICT (model_pattern) DO NOTHING;
    """)

    # 2. Partitioned Event Tables + DEFAULT Partitions
    op.execute("""
        CREATE TABLE api_events (
            org_id                UUID NOT NULL,
            occurred_at           TIMESTAMPTZ NOT NULL,
            session_id            TEXT NOT NULL,
            user_identifier       TEXT NOT NULL,
            team_name             TEXT NOT NULL DEFAULT 'Unassigned',
            agent_type            TEXT NOT NULL DEFAULT 'claude_code',
            client_surface        TEXT NOT NULL DEFAULT 'cli',
            client_version        TEXT,
            model                 TEXT NOT NULL,
            event_type            TEXT NOT NULL,
            input_tokens          BIGINT NOT NULL DEFAULT 0,
            output_tokens         BIGINT NOT NULL DEFAULT 0,
            cache_read_tokens     BIGINT NOT NULL DEFAULT 0,
            cache_creation_tokens BIGINT NOT NULL DEFAULT 0,
            cost_usd              NUMERIC(12, 6) NOT NULL DEFAULT 0,
            duration_ms           INT NOT NULL DEFAULT 0,
            status_code           INT,
            error_type            TEXT
        ) PARTITION BY RANGE (occurred_at);

        CREATE TABLE api_events_default PARTITION OF api_events DEFAULT;
        CREATE INDEX idx_api_events_org_time ON api_events (org_id, occurred_at DESC);
        CREATE INDEX idx_api_events_org_user ON api_events (org_id, user_identifier, occurred_at DESC);
        CREATE INDEX idx_api_events_org_session ON api_events (org_id, session_id);
    """)

    op.execute("""
        CREATE TABLE tool_events (
            org_id          UUID NOT NULL,
            occurred_at     TIMESTAMPTZ NOT NULL,
            session_id      TEXT NOT NULL,
            user_identifier TEXT NOT NULL,
            team_name       TEXT NOT NULL DEFAULT 'Unassigned',
            tool_name       TEXT NOT NULL,
            decision        TEXT,
            success         BOOLEAN,
            duration_ms     INT NOT NULL DEFAULT 0
        ) PARTITION BY RANGE (occurred_at);

        CREATE TABLE tool_events_default PARTITION OF tool_events DEFAULT;
        CREATE INDEX idx_tool_events_org_time ON tool_events (org_id, occurred_at DESC);
    """)

    op.execute("""
        CREATE TABLE activity_metrics (
            org_id          UUID NOT NULL,
            occurred_at     TIMESTAMPTZ NOT NULL,
            session_id      TEXT,
            user_identifier TEXT NOT NULL,
            team_name       TEXT NOT NULL DEFAULT 'Unassigned',
            metric_name     TEXT NOT NULL,
            value           DOUBLE PRECISION NOT NULL
        ) PARTITION BY RANGE (occurred_at);

        CREATE TABLE activity_metrics_default PARTITION OF activity_metrics DEFAULT;
        CREATE INDEX idx_activity_metrics_org_time ON activity_metrics (org_id, occurred_at DESC);
    """)

    # 3. Pre-Aggregated Rollup Table
    op.execute("""
        CREATE TABLE daily_user_stats (
            org_id                UUID NOT NULL,
            day                   DATE NOT NULL,
            user_identifier       TEXT NOT NULL,
            team_name             TEXT NOT NULL DEFAULT 'Unassigned',
            model                 TEXT NOT NULL,
            client_surface        TEXT NOT NULL DEFAULT 'cli',
            request_count         INT NOT NULL DEFAULT 0,
            error_count           INT NOT NULL DEFAULT 0,
            session_count         INT NOT NULL DEFAULT 0,
            input_tokens          BIGINT NOT NULL DEFAULT 0,
            output_tokens         BIGINT NOT NULL DEFAULT 0,
            cache_read_tokens     BIGINT NOT NULL DEFAULT 0,
            cache_creation_tokens BIGINT NOT NULL DEFAULT 0,
            cost_usd              NUMERIC(12, 6) NOT NULL DEFAULT 0,
            active_time_seconds   DOUBLE PRECISION NOT NULL DEFAULT 0,
            tool_calls            INT NOT NULL DEFAULT 0,
            PRIMARY KEY (org_id, day, user_identifier, model, client_surface)
        );
        CREATE INDEX idx_daily_user_stats_org_day ON daily_user_stats (org_id, day DESC);
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS daily_user_stats;")
    op.execute("DROP TABLE IF EXISTS activity_metrics;")
    op.execute("DROP TABLE IF EXISTS tool_events;")
    op.execute("DROP TABLE IF EXISTS api_events;")
    op.execute("DROP TABLE IF EXISTS model_pricing;")
    op.execute("DROP TABLE IF EXISTS seats;")
    op.execute("DROP TABLE IF EXISTS ingest_keys;")
    op.execute("DROP TABLE IF EXISTS organizations;")
