"""Add workspace privacy_mode, content_retention_days, and content_captures table."""

from alembic import op

revision = "0020_content_captures"
down_revision = "0019_workspace_deletion_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE organizations
            ADD COLUMN privacy_mode TEXT NOT NULL DEFAULT 'privacy_first'
                CHECK (privacy_mode IN ('privacy_first', 'full_capture')),
            ADD COLUMN content_retention_days INTEGER NOT NULL DEFAULT 14
                CHECK (content_retention_days BETWEEN 1 AND 90);

        CREATE TABLE content_captures (
            id              BIGSERIAL PRIMARY KEY,
            org_id          UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            occurred_at     TIMESTAMPTZ NOT NULL,
            session_id      TEXT NOT NULL DEFAULT 'unknown',
            user_identifier TEXT NOT NULL DEFAULT 'unknown',
            team_name       TEXT NOT NULL DEFAULT 'Unassigned',
            agent_type      TEXT NOT NULL DEFAULT 'unknown',
            model           TEXT NOT NULL DEFAULT 'unknown',
            tool_name       TEXT,
            capture_type    TEXT NOT NULL CHECK (capture_type IN ('prompt', 'response', 'tool_call', 'exchange')),
            prompt_text     TEXT,
            response_text   TEXT,
            tool_arguments  TEXT,
            content_bytes   INTEGER NOT NULL DEFAULT 0,
            event_id        BYTEA
        );

        CREATE INDEX idx_content_captures_org_time
            ON content_captures (org_id, occurred_at DESC);

        CREATE INDEX idx_content_captures_org_session
            ON content_captures (org_id, session_id, occurred_at DESC);

        ALTER TABLE content_captures ENABLE ROW LEVEL SECURITY;
        ALTER TABLE content_captures FORCE ROW LEVEL SECURITY;
        CREATE POLICY metis_tenant_isolation ON content_captures
            USING (
                org_id = NULLIF(current_setting('metis.tenant_id', true), '')::uuid
                OR pg_has_role('metis_worker_runtime', 'USAGE')
            )
            WITH CHECK (
                org_id = NULLIF(current_setting('metis.tenant_id', true), '')::uuid
                OR pg_has_role('metis_worker_runtime', 'USAGE')
            );

        GRANT SELECT, DELETE ON content_captures TO metis_edge_runtime;
        GRANT INSERT, SELECT ON content_captures TO metis_worker_runtime;
        GRANT USAGE ON SEQUENCE content_captures_id_seq TO metis_worker_runtime;
    """)


def downgrade() -> None:
    op.execute("""
        DROP TABLE IF EXISTS content_captures;
        ALTER TABLE organizations
            DROP COLUMN IF EXISTS content_retention_days,
            DROP COLUMN IF EXISTS privacy_mode;
    """)
