"""Fix openrouter attribution on imported billing rows and grant DELETE on report tables."""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0040_report_imports_openrouter"
down_revision: str | Sequence[str] | None = "0039_collector_losses"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE provider_report_values NO FORCE ROW LEVEL SECURITY;
        DELETE FROM provider_report_values old
        USING provider_report_values cur
        WHERE old.org_id = cur.org_id
          AND old.dataset = cur.dataset
          AND old.day = cur.day
          AND old.source = 'openrouter'
          AND old.agent_type = 'opencode'
          AND cur.source = 'openrouter'
          AND cur.agent_type = 'openrouter'
          AND old.team_name = cur.team_name
          AND old.measure = cur.measure
          AND old.unit = cur.unit;
        UPDATE provider_report_values
        SET agent_type = 'openrouter'
        WHERE source = 'openrouter' AND agent_type = 'opencode';
        ALTER TABLE provider_report_values FORCE ROW LEVEL SECURITY;
        GRANT DELETE ON provider_report_values, delivery_report_events TO metis_edge_runtime;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        REVOKE DELETE ON provider_report_values, delivery_report_events FROM metis_edge_runtime;
        """
    )
