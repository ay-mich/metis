"""Add partial covering index for unpriced api_events rows."""

from alembic import op

revision = "0036_unpriced_partial_index"
down_revision = "0035_instance_usage_telemetry"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_api_events_org_unpriced
            ON api_events (org_id, model, agent_type, occurred_at DESC)
            INCLUDE (input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens)
            WHERE event_type = 'api_request'
              AND (cost_source = 'unavailable' OR (cost_source IS NULL AND cost_usd = 0));
    """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_api_events_org_unpriced;")
