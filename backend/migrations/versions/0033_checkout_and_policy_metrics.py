"""Bind Stripe Checkout sessions to reservations and count capture policy drops."""

from alembic import op

revision = "0033_checkout_and_policy_metrics"
down_revision = "0032_capture_retention_policy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE org_subscriptions
            ADD COLUMN checkout_scoped_attempt uuid,
            ADD COLUMN checkout_session_attempt uuid,
            ADD COLUMN checkout_session_id text
    """)
    op.execute("""
        ALTER TABLE platform_pipeline_hourly
            ADD COLUMN captures_policy_discarded bigint NOT NULL DEFAULT 0
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE platform_pipeline_hourly DROP COLUMN captures_policy_discarded")
    op.execute("""
        ALTER TABLE org_subscriptions
            DROP COLUMN checkout_scoped_attempt,
            DROP COLUMN checkout_session_attempt,
            DROP COLUMN checkout_session_id
    """)
