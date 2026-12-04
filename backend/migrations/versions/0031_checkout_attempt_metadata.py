"""Track which Checkout attempts send their reservation ID to Stripe."""

from alembic import op

revision = "0031_checkout_attempt_metadata"
down_revision = "0030_workspace_http_rollups"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A UUID marker binds the request format to the attempt during mixed-version
    # rollouts, when older writers can replace checkout_attempt independently.
    op.execute("ALTER TABLE org_subscriptions ADD COLUMN checkout_correlated_attempt UUID")


def downgrade() -> None:
    op.execute("ALTER TABLE org_subscriptions DROP COLUMN checkout_correlated_attempt")
