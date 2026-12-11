"""Add singleton instance_telemetry_state table for opt-out anonymous product telemetry."""

from alembic import op

revision = "0035_instance_usage_telemetry"
down_revision = "0034_telemetry_org_locks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE instance_telemetry_state (
            id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
            instance_id UUID NULL,
            installed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            telemetry_enabled_override BOOLEAN NULL,
            prompt_dismissed_at TIMESTAMPTZ NULL,
            milestones_sent JSONB NOT NULL DEFAULT '{}'::jsonb,
            last_heartbeat_at TIMESTAMPTZ NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        INSERT INTO instance_telemetry_state (id) VALUES (1)
            ON CONFLICT (id) DO NOTHING;
        REVOKE ALL ON instance_telemetry_state FROM PUBLIC;
        GRANT SELECT, INSERT, UPDATE ON instance_telemetry_state TO metis_edge_runtime;
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS instance_telemetry_state;")
