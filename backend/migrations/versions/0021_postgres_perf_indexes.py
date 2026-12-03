"""Add performance indexes for content_captures and tool_events."""

from alembic import op

revision = "0021_perf_indexes"
down_revision = "0020_content_captures"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_content_captures_org_user
            ON content_captures (org_id, user_identifier, occurred_at DESC);

        CREATE INDEX IF NOT EXISTS idx_content_captures_org_agent
            ON content_captures (org_id, agent_type, occurred_at DESC);

        CREATE INDEX IF NOT EXISTS idx_tool_events_org_user
            ON tool_events (org_id, user_identifier, occurred_at DESC);
    """)


def downgrade() -> None:
    op.execute("""
        DROP INDEX IF EXISTS idx_tool_events_org_user;
        DROP INDEX IF EXISTS idx_content_captures_org_agent;
        DROP INDEX IF EXISTS idx_content_captures_org_user;
    """)
