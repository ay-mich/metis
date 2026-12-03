"""Retain a minimal deployment audit record after a workspace is deleted."""

from alembic import op

revision = "0019_workspace_deletion_audit"
down_revision = "0018_reporting_imports"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE workspace_deletion_audit (
            org_id UUID PRIMARY KEY,
            actor_user_id UUID NOT NULL,
            occurred_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        ALTER TABLE workspace_deletion_audit ENABLE ROW LEVEL SECURITY;
        CREATE POLICY metis_deletion_audit_insert ON workspace_deletion_audit FOR INSERT
            WITH CHECK (org_id = NULLIF(current_setting('metis.tenant_id', true), '')::uuid);
        GRANT INSERT ON workspace_deletion_audit TO metis_edge_runtime;
    """)


def downgrade() -> None:
    op.drop_table("workspace_deletion_audit")
