"""Track cost provenance and enforce telemetry integrity."""

from alembic import op

revision = "0008_telemetry_integrity"
down_revision = "0007_app_settings"
branch_labels = None
depends_on = None

_NONNEGATIVE = {
    "api_events": """
        input_tokens >= 0 AND output_tokens >= 0 AND cache_read_tokens >= 0
        AND cache_creation_tokens >= 0 AND reasoning_tokens >= 0 AND duration_ms >= 0
        AND cost_usd >= 0 AND cost_usd < 'Infinity'::numeric
    """,
    "tool_events": "duration_ms >= 0",
    "activity_metrics": "value >= 0 AND value < 'Infinity'::float8",
    "daily_user_stats": """
        request_count >= 0 AND error_count >= 0 AND session_count >= 0
        AND input_tokens >= 0 AND output_tokens >= 0 AND cache_read_tokens >= 0
        AND cache_creation_tokens >= 0 AND tool_calls >= 0
        AND cost_usd >= 0 AND cost_usd < 'Infinity'::numeric
        AND active_time_seconds >= 0 AND active_time_seconds < 'Infinity'::float8
        AND reported_cost_count >= 0 AND estimated_cost_count >= 0 AND historical_cost_count >= 0
        AND reported_cost_count::bigint + estimated_cost_count + historical_cost_count <= request_count
    """,
}


def upgrade() -> None:
    op.execute("""
        DELETE FROM api_events WHERE org_id NOT IN (SELECT id FROM organizations);
        DELETE FROM tool_events WHERE org_id NOT IN (SELECT id FROM organizations);
        DELETE FROM activity_metrics WHERE org_id NOT IN (SELECT id FROM organizations);
        DELETE FROM daily_user_stats WHERE org_id NOT IN (SELECT id FROM organizations);

        UPDATE api_events SET
            input_tokens = GREATEST(input_tokens, 0),
            output_tokens = GREATEST(output_tokens, 0),
            cache_read_tokens = GREATEST(cache_read_tokens, 0),
            cache_creation_tokens = GREATEST(cache_creation_tokens, 0),
            reasoning_tokens = GREATEST(reasoning_tokens, 0),
            duration_ms = GREATEST(duration_ms, 0),
            cost_usd = CASE
                WHEN cost_usd IS NOT NULL AND NOT (cost_usd >= 0 AND cost_usd < 'Infinity'::numeric)
                THEN 0
                ELSE cost_usd
            END
        WHERE input_tokens < 0 OR output_tokens < 0 OR cache_read_tokens < 0
           OR cache_creation_tokens < 0 OR reasoning_tokens < 0 OR duration_ms < 0
           OR (cost_usd IS NOT NULL AND NOT (cost_usd >= 0 AND cost_usd < 'Infinity'::numeric));

        UPDATE tool_events SET duration_ms = 0 WHERE duration_ms < 0;

        UPDATE activity_metrics SET value = 0
        WHERE value IS NOT NULL AND NOT (value >= 0 AND value < 'Infinity'::float8);

        UPDATE daily_user_stats SET
            request_count = GREATEST(request_count, 0),
            error_count = GREATEST(error_count, 0),
            session_count = GREATEST(session_count, 0),
            input_tokens = GREATEST(input_tokens, 0),
            output_tokens = GREATEST(output_tokens, 0),
            cache_read_tokens = GREATEST(cache_read_tokens, 0),
            cache_creation_tokens = GREATEST(cache_creation_tokens, 0),
            tool_calls = GREATEST(tool_calls, 0),
            cost_usd = CASE
                WHEN cost_usd IS NOT NULL AND NOT (cost_usd >= 0 AND cost_usd < 'Infinity'::numeric)
                THEN 0
                ELSE cost_usd
            END,
            active_time_seconds = CASE
                WHEN active_time_seconds IS NOT NULL
                     AND NOT (active_time_seconds >= 0 AND active_time_seconds < 'Infinity'::float8)
                THEN 0
                ELSE active_time_seconds
            END
        WHERE request_count < 0 OR error_count < 0 OR session_count < 0
           OR input_tokens < 0 OR output_tokens < 0 OR cache_read_tokens < 0
           OR cache_creation_tokens < 0 OR tool_calls < 0
           OR (cost_usd IS NOT NULL AND NOT (cost_usd >= 0 AND cost_usd < 'Infinity'::numeric))
           OR (active_time_seconds IS NOT NULL
               AND NOT (active_time_seconds >= 0 AND active_time_seconds < 'Infinity'::float8));

        ALTER TABLE api_events ADD COLUMN cost_source TEXT
            CONSTRAINT api_events_valid_cost_source CHECK (
                cost_source IN ('reported', 'estimated', 'unavailable')
                AND (cost_source <> 'unavailable' OR cost_usd = 0)
            );
        ALTER TABLE daily_user_stats
            ADD COLUMN reported_cost_count INTEGER NOT NULL DEFAULT 0,
            ADD COLUMN estimated_cost_count INTEGER NOT NULL DEFAULT 0,
            ADD COLUMN historical_cost_count INTEGER NOT NULL DEFAULT 0;

        WITH retained_costs AS (
            SELECT org_id, (occurred_at AT TIME ZONE 'UTC')::date AS day,
                   user_identifier, agent_type, model, client_surface, COUNT(*) AS requests
            FROM api_events
            WHERE event_type = 'api_request' AND cost_usd > 0
            GROUP BY 1, 2, 3, 4, 5, 6
        )
        UPDATE daily_user_stats d SET historical_cost_count = LEAST(d.request_count, r.requests)
        FROM retained_costs r
        WHERE (d.org_id, d.day, d.user_identifier, d.agent_type, d.model, d.client_surface)
            = (r.org_id, r.day, r.user_identifier, r.agent_type, r.model, r.client_surface);

        UPDATE daily_user_stats d
        SET historical_cost_count = d.request_count
        WHERE d.cost_usd > 0
          AND d.historical_cost_count = 0
          AND NOT EXISTS (
              SELECT 1 FROM api_events e
              WHERE e.org_id = d.org_id
                AND (e.occurred_at AT TIME ZONE 'UTC')::date = d.day
          );

        CREATE TABLE ingest_event_identities (
            org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            event_id BYTEA NOT NULL CHECK (octet_length(event_id) = 32),
            received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (org_id, event_id)
        );
        CREATE INDEX idx_ingest_event_identities_received_at ON ingest_event_identities (received_at);
    """)
    for table, check in _NONNEGATIVE.items():
        op.create_check_constraint(f"{table}_nonnegative", table, check)
        op.create_foreign_key(f"{table}_org_fk", table, "organizations", ["org_id"], ["id"],
                              ondelete="CASCADE")


def downgrade() -> None:
    op.drop_table("ingest_event_identities")
    for table in _NONNEGATIVE:
        op.drop_constraint(f"{table}_org_fk", table, type_="foreignkey")
        op.drop_constraint(f"{table}_nonnegative", table, type_="check")
    for column in ("reported_cost_count", "estimated_cost_count", "historical_cost_count"):
        op.drop_column("daily_user_stats", column)
    op.drop_column("api_events", "cost_source")
