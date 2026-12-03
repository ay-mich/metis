"""Harden RLS policies for content_captures maintenance and platform telemetry tables.

Revision ID: 0024_rls_maintenance_hardening
Revises: 0023_provider_subscriptions
Create Date: 2026-12-04 08:55:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0024_rls_maintenance_hardening"
down_revision: str | Sequence[str] | None = "0023_provider_subscriptions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PLATFORM_TABLES = (
    "platform_auth_events",
    "platform_http_hourly",
    "platform_pipeline_hourly",
    "platform_dlq_events",
    "platform_instance_snapshots",
)

_HARDENED_PREDICATE = """(
    org_id = NULLIF(current_setting('metis.tenant_id', true), '')::uuid
    OR (
        NULLIF(current_setting('metis.tenant_id', true), '') IS NULL
        AND current_setting('metis.control_plane', true) = 'on'
    )
    OR pg_has_role('metis_worker_runtime', 'USAGE')
)"""


def upgrade() -> None:
    op.execute(
        f"""
        ALTER POLICY metis_tenant_isolation ON content_captures
            USING {_HARDENED_PREDICATE}
            WITH CHECK {_HARDENED_PREDICATE};
        """
    )
    for table in _PLATFORM_TABLES:
        op.execute(
            f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            CREATE POLICY metis_tenant_isolation ON {table}
                USING {_HARDENED_PREDICATE}
                WITH CHECK {_HARDENED_PREDICATE};
            """
        )


def downgrade() -> None:
    for table in reversed(_PLATFORM_TABLES):
        op.execute(f"DROP POLICY IF EXISTS metis_tenant_isolation ON {table};")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")
    op.execute(
        """
        ALTER POLICY metis_tenant_isolation ON content_captures
            USING (
                org_id = NULLIF(current_setting('metis.tenant_id', true), '')::uuid
                OR pg_has_role('metis_worker_runtime', 'USAGE')
            )
            WITH CHECK (
                org_id = NULLIF(current_setting('metis.tenant_id', true), '')::uuid
                OR pg_has_role('metis_worker_runtime', 'USAGE')
            );
        """
    )
