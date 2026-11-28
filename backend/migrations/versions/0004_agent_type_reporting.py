"""Add agent_type to daily_user_stats, tool_events, and activity_metrics for per-provider reporting

Revision ID: 0004_agent_type_reporting
Revises: 0003_ingest_key_stats
Create Date: 2026-11-28 00:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0004_agent_type_reporting"
down_revision: Union[str, None] = "0003_ingest_key_stats"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Add agent_type column to tool_events and activity_metrics
    op.execute("""
        ALTER TABLE tool_events
            ADD COLUMN IF NOT EXISTS agent_type TEXT NOT NULL DEFAULT 'claude_code';
        ALTER TABLE activity_metrics
            ADD COLUMN IF NOT EXISTS agent_type TEXT NOT NULL DEFAULT 'claude_code';
    """)

    # 2. Backfill tool_events and activity_metrics from matching api_events sessions
    op.execute("""
        WITH session_agents AS (
            SELECT DISTINCT ON (org_id, session_id)
                org_id,
                session_id,
                agent_type
            FROM api_events
            WHERE session_id IS NOT NULL AND session_id <> '' AND session_id <> 'unknown'
            ORDER BY org_id, session_id, occurred_at DESC
        )
        UPDATE tool_events te
        SET agent_type = sa.agent_type
        FROM session_agents sa
        WHERE te.org_id = sa.org_id
          AND te.session_id = sa.session_id
          AND te.agent_type <> sa.agent_type;
    """)

    op.execute("""
        WITH session_agents AS (
            SELECT DISTINCT ON (org_id, session_id)
                org_id,
                session_id,
                agent_type
            FROM api_events
            WHERE session_id IS NOT NULL AND session_id <> '' AND session_id <> 'unknown'
            ORDER BY org_id, session_id, occurred_at DESC
        )
        UPDATE activity_metrics am
        SET agent_type = sa.agent_type
        FROM session_agents sa
        WHERE am.org_id = sa.org_id
          AND am.session_id = sa.session_id
          AND am.agent_type <> sa.agent_type;
    """)

    # 3. Add agent_type to daily_user_stats and expand primary key
    op.execute("""
        ALTER TABLE daily_user_stats
            ADD COLUMN IF NOT EXISTS agent_type TEXT NOT NULL DEFAULT 'claude_code';
    """)

    op.execute("""
        ALTER TABLE daily_user_stats
            DROP CONSTRAINT IF EXISTS daily_user_stats_pkey;
        ALTER TABLE daily_user_stats
            ADD PRIMARY KEY (org_id, day, user_identifier, agent_type, model, client_surface);
    """)

    # 4. Backfill daily_user_stats model rows accurately from api_events
    op.execute("""
        DELETE FROM daily_user_stats d
        WHERE d.model <> ''
          AND EXISTS (
              SELECT 1
              FROM api_events ae
              WHERE ae.org_id = d.org_id
                AND (ae.occurred_at AT TIME ZONE 'UTC')::date = d.day
                AND ae.user_identifier = d.user_identifier
                AND ae.model = d.model
                AND ae.client_surface = d.client_surface
          );
    """)

    op.execute("""
        INSERT INTO daily_user_stats (
            org_id, day, user_identifier, team_name, agent_type, model, client_surface,
            request_count, error_count, session_count,
            input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens,
            cost_usd, active_time_seconds, tool_calls
        )
        SELECT
            org_id,
            (occurred_at AT TIME ZONE 'UTC')::date AS day,
            user_identifier,
            COALESCE(
                MAX(team_name) FILTER (WHERE team_name <> 'Unassigned'),
                'Unassigned'
            ) AS team_name,
            agent_type,
            model,
            client_surface,
            COUNT(*) FILTER (WHERE event_type = 'api_request')::int AS request_count,
            COUNT(*) FILTER (WHERE event_type <> 'api_request')::int AS error_count,
            0 AS session_count,
            COALESCE(SUM(input_tokens) FILTER (WHERE event_type = 'api_request'), 0)::bigint AS input_tokens,
            COALESCE(SUM(output_tokens) FILTER (WHERE event_type = 'api_request'), 0)::bigint AS output_tokens,
            COALESCE(SUM(cache_read_tokens) FILTER (WHERE event_type = 'api_request'), 0)::bigint AS cache_read_tokens,
            COALESCE(SUM(cache_creation_tokens) FILTER (WHERE event_type = 'api_request'), 0)::bigint AS cache_creation_tokens,
            COALESCE(SUM(cost_usd) FILTER (WHERE event_type = 'api_request'), 0) AS cost_usd,
            0.0 AS active_time_seconds,
            0 AS tool_calls
        FROM api_events
        WHERE model <> ''
        GROUP BY org_id, (occurred_at AT TIME ZONE 'UTC')::date, user_identifier, agent_type, model, client_surface
        ON CONFLICT (org_id, day, user_identifier, agent_type, model, client_surface)
        DO UPDATE SET
            team_name = CASE
                WHEN daily_user_stats.team_name = 'Unassigned' AND EXCLUDED.team_name <> 'Unassigned'
                THEN EXCLUDED.team_name
                ELSE daily_user_stats.team_name
            END,
            request_count = EXCLUDED.request_count,
            error_count = EXCLUDED.error_count,
            input_tokens = EXCLUDED.input_tokens,
            output_tokens = EXCLUDED.output_tokens,
            cache_read_tokens = EXCLUDED.cache_read_tokens,
            cache_creation_tokens = EXCLUDED.cache_creation_tokens,
            cost_usd = EXCLUDED.cost_usd;
    """)

    # 5. Backfill model='' metric/tool rollup rows in daily_user_stats using dominant agent_type per user/day
    op.execute("""
        WITH dominant_agent AS (
            SELECT DISTINCT ON (org_id, day, user_identifier, client_surface)
                org_id,
                day,
                user_identifier,
                client_surface,
                agent_type
            FROM (
                SELECT
                    org_id,
                    (occurred_at AT TIME ZONE 'UTC')::date AS day,
                    user_identifier,
                    client_surface,
                    agent_type,
                    COUNT(*) AS cnt
                FROM api_events
                GROUP BY 1, 2, 3, 4, 5
            ) counts
            ORDER BY org_id, day, user_identifier, client_surface, cnt DESC, agent_type ASC
        )
        UPDATE daily_user_stats d
        SET agent_type = da.agent_type
        FROM dominant_agent da
        WHERE d.model = ''
          AND d.org_id = da.org_id
          AND d.day = da.day
          AND d.user_identifier = da.user_identifier
          AND d.client_surface = da.client_surface
          AND d.agent_type <> da.agent_type
          AND NOT EXISTS (
              SELECT 1
              FROM daily_user_stats existing
              WHERE existing.org_id = d.org_id
                AND existing.day = d.day
                AND existing.user_identifier = d.user_identifier
                AND existing.agent_type = da.agent_type
                AND existing.model = ''
                AND existing.client_surface = d.client_surface
          );
    """)

    # 6. Add indexes for fast per-provider filtering
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_daily_user_stats_org_agent_day
            ON daily_user_stats (org_id, agent_type, day DESC);
        CREATE INDEX IF NOT EXISTS idx_api_events_org_agent_time
            ON api_events (org_id, agent_type, occurred_at DESC);
        CREATE INDEX IF NOT EXISTS idx_tool_events_org_agent_time
            ON tool_events (org_id, agent_type, occurred_at DESC);
    """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_tool_events_org_agent_time;")
    op.execute("DROP INDEX IF EXISTS idx_api_events_org_agent_time;")
    op.execute("DROP INDEX IF EXISTS idx_daily_user_stats_org_agent_day;")

    # Collapse any multi-agent rows back into the original primary key before dropping column
    op.execute("""
        CREATE TEMP TABLE _dus_collapsed AS
        SELECT
            org_id,
            day,
            user_identifier,
            COALESCE(MAX(team_name) FILTER (WHERE team_name <> 'Unassigned'), 'Unassigned') AS team_name,
            model,
            client_surface,
            SUM(request_count)::int AS request_count,
            SUM(error_count)::int AS error_count,
            SUM(session_count)::int AS session_count,
            SUM(input_tokens)::bigint AS input_tokens,
            SUM(output_tokens)::bigint AS output_tokens,
            SUM(cache_read_tokens)::bigint AS cache_read_tokens,
            SUM(cache_creation_tokens)::bigint AS cache_creation_tokens,
            SUM(cost_usd) AS cost_usd,
            SUM(active_time_seconds) AS active_time_seconds,
            SUM(tool_calls)::int AS tool_calls
        FROM daily_user_stats
        GROUP BY org_id, day, user_identifier, model, client_surface;

        TRUNCATE daily_user_stats;
        ALTER TABLE daily_user_stats DROP CONSTRAINT IF EXISTS daily_user_stats_pkey;
        ALTER TABLE daily_user_stats DROP COLUMN IF EXISTS agent_type;
        ALTER TABLE daily_user_stats
            ADD PRIMARY KEY (org_id, day, user_identifier, model, client_surface);

        INSERT INTO daily_user_stats (
            org_id, day, user_identifier, team_name, model, client_surface,
            request_count, error_count, session_count,
            input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens,
            cost_usd, active_time_seconds, tool_calls
        )
        SELECT * FROM _dus_collapsed;
        DROP TABLE _dus_collapsed;
    """)

    op.execute("ALTER TABLE activity_metrics DROP COLUMN IF EXISTS agent_type;")
    op.execute("ALTER TABLE tool_events DROP COLUMN IF EXISTS agent_type;")
