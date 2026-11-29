"""Expire newly issued ingest keys and index telemetry retention queries."""

from alembic import op

revision = "0012_ingest_security"
down_revision = "0011_dashboard_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE ingest_keys ADD COLUMN expires_at TIMESTAMPTZ;
        CREATE INDEX ix_platform_auth_retention ON platform_auth_events (occurred_at);
        CREATE INDEX ix_platform_dlq_retention ON platform_dlq_events (occurred_at);
        CREATE INDEX ix_platform_http_retention ON platform_http_hourly (bucket_hour);
        CREATE INDEX ix_platform_pipeline_retention ON platform_pipeline_hourly (bucket_hour);
        CREATE INDEX ix_platform_snapshots_retention ON platform_instance_snapshots (captured_at);
        CREATE INDEX ix_audit_logs_retention ON audit_logs (occurred_at);
        CREATE INDEX ix_daily_user_stats_retention ON daily_user_stats (day);
        CREATE INDEX ix_ingest_key_daily_stats_retention ON ingest_key_daily_stats (day);
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP INDEX ix_ingest_key_daily_stats_retention;
        DROP INDEX ix_daily_user_stats_retention;
        DROP INDEX ix_audit_logs_retention;
        DROP INDEX ix_platform_snapshots_retention;
        DROP INDEX ix_platform_pipeline_retention;
        DROP INDEX ix_platform_http_retention;
        DROP INDEX ix_platform_dlq_retention;
        DROP INDEX ix_platform_auth_retention;
        ALTER TABLE ingest_keys DROP COLUMN expires_at;
        """
    )
