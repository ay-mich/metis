"""Grant worker runtime read/insert access for workspace default seat cost."""

from alembic import op

revision = "0037_worker_seat_default_cost"
down_revision = "0036_unpriced_partial_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        GRANT SELECT (app_settings) ON organizations TO metis_worker_runtime;
        GRANT INSERT (monthly_seat_cost) ON seats TO metis_worker_runtime;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        REVOKE INSERT (monthly_seat_cost) ON seats FROM metis_worker_runtime;
        REVOKE SELECT (app_settings) ON organizations FROM metis_worker_runtime;
        """
    )
