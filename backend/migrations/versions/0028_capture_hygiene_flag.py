"""Record capture hygiene across every field before size limits are applied."""

from alembic import op

revision = "0028_capture_hygiene_flag"
down_revision = "0027_capture_policy_generation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE content_captures ADD COLUMN has_sensitive_pattern boolean")


def downgrade() -> None:
    op.execute("ALTER TABLE content_captures DROP COLUMN has_sensitive_pattern")
