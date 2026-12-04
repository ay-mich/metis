"""Grant worker runtime read access to organizations.privacy_mode for capture gating."""

from alembic import op

revision = "0026_worker_privacy_mode_read"
down_revision = "0025_edge_obs_rls_pruning"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "GRANT SELECT (privacy_mode) ON organizations TO metis_worker_runtime;"
    )


def downgrade() -> None:
    op.execute(
        "REVOKE SELECT (privacy_mode) ON organizations FROM metis_worker_runtime;"
    )
