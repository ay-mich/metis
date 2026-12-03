"""Grant edge schema observation writes and permit control-plane RLS pruning.

Revision ID: 0025_edge_obs_rls_pruning
Revises: 0024_rls_maintenance_hardening
Create Date: 2026-12-04 09:35:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0025_edge_obs_rls_pruning"
down_revision: str | Sequence[str] | None = "0024_rls_maintenance_hardening"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("genai_metric_points", "otlp_schema_observations")

_HARDENED_PREDICATE = """(
    org_id = NULLIF(current_setting('metis.tenant_id', true), '')::uuid
    OR (
        NULLIF(current_setting('metis.tenant_id', true), '') IS NULL
        AND current_setting('metis.control_plane', true) = 'on'
    )
    OR pg_has_role('metis_worker_runtime', 'USAGE')
)"""

_LEGACY_PREDICATE = """(
    org_id = NULLIF(current_setting('metis.tenant_id', true), '')::uuid
    OR pg_has_role('metis_worker_runtime', 'USAGE')
)"""


def upgrade() -> None:
    op.execute("GRANT INSERT, UPDATE ON otlp_schema_observations TO metis_edge_runtime;")
    for table in _TABLES:
        op.execute(
            f"""
            ALTER POLICY metis_tenant_isolation ON {table}
                USING {_HARDENED_PREDICATE}
                WITH CHECK {_HARDENED_PREDICATE};
            """
        )


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.execute(
            f"""
            ALTER POLICY metis_tenant_isolation ON {table}
                USING {_LEGACY_PREDICATE}
                WITH CHECK {_LEGACY_PREDICATE};
            """
        )
    op.execute("REVOKE INSERT, UPDATE ON otlp_schema_observations FROM metis_edge_runtime;")
