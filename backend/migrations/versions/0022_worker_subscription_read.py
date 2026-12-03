"""Grant worker runtime read access to org_subscriptions seat limits and seat license status."""

from alembic import op

revision = "0022_worker_subscription_read"
down_revision = "0021_perf_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        GRANT SELECT (org_id, plan, seat_limit, status) ON org_subscriptions TO metis_worker_runtime;
        GRANT SELECT (is_licensed) ON seats TO metis_worker_runtime;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        REVOKE SELECT (is_licensed) ON seats FROM metis_worker_runtime;
        REVOKE SELECT ON org_subscriptions FROM metis_worker_runtime;
        """
    )
