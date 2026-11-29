"""Store only digests for individually revocable dashboard sessions."""

from alembic import op

revision = "0011_dashboard_sessions"
down_revision = "0010_platform_telemetry"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE dashboard_sessions (
            org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            token_hash TEXT NOT NULL CHECK (length(token_hash) = 64),
            role TEXT NOT NULL CHECK (role IN ('admin', 'viewer')),
            credential_generation TEXT NOT NULL CHECK (length(credential_generation) = 64),
            expires_at TIMESTAMPTZ NOT NULL,
            PRIMARY KEY (org_id, token_hash)
        );

        CREATE INDEX idx_dashboard_sessions_expiry ON dashboard_sessions (org_id, expires_at);
        """
    )


def downgrade() -> None:
    op.drop_table("dashboard_sessions")
