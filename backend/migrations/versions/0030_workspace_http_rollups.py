"""Keep new workspace HTTP rollups separate from historical instance totals."""

from alembic import op

revision = "0030_workspace_http_rollups"
down_revision = "0029_stream_topic_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE platform_workspace_http_hourly (
            LIKE platform_http_hourly INCLUDING DEFAULTS INCLUDING CONSTRAINTS INCLUDING INDEXES,
            FOREIGN KEY (org_id) REFERENCES organizations(id) ON DELETE CASCADE
        );
        GRANT SELECT, INSERT, UPDATE ON platform_workspace_http_hourly TO metis_edge_runtime;
        ALTER TABLE platform_workspace_http_hourly ENABLE ROW LEVEL SECURITY;
        CREATE POLICY metis_tenant_isolation ON platform_workspace_http_hourly USING (
            org_id = NULLIF(current_setting('metis.tenant_id', true), '')::uuid
            OR (
                NULLIF(current_setting('metis.tenant_id', true), '') IS NULL
                AND current_setting('metis.control_plane', true) = 'on'
            )
        );
    """)


def downgrade() -> None:
    op.execute("DROP TABLE platform_workspace_http_hourly")
