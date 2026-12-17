"""Add collectors registry and collector health tracking table.

Revision ID: 0038_collectors_and_health
Revises: 0037_worker_seat_default_cost
Create Date: 2026-12-16 05:00:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0038_collectors_and_health"
down_revision: str | Sequence[str] | None = "0037_worker_seat_default_cost"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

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
        CREATE TABLE collectors (
            org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            collector_id TEXT NOT NULL,
            hostname TEXT NOT NULL DEFAULT '',
            developer_identifier TEXT,
            collector_version TEXT NOT NULL DEFAULT '',
            os_platform TEXT NOT NULL DEFAULT '',
            deployment_mode TEXT NOT NULL DEFAULT 'local'
                CHECK (deployment_mode IN ('local', 'gateway')),
            status TEXT NOT NULL DEFAULT 'healthy'
                CHECK (status IN ('healthy', 'degraded', 'offline', 'paused', 'auth_error', 'recovering')),
            pending_events BIGINT NOT NULL DEFAULT 0 CHECK (pending_events >= 0),
            pending_bytes BIGINT NOT NULL DEFAULT 0 CHECK (pending_bytes >= 0),
            max_buffer_bytes BIGINT NOT NULL DEFAULT 536870912 CHECK (max_buffer_bytes > 0),
            dropped_events BIGINT NOT NULL DEFAULT 0 CHECK (dropped_events >= 0),
            rejected_events BIGINT NOT NULL DEFAULT 0 CHECK (rejected_events >= 0),
            oldest_pending_event_at TIMESTAMPTZ,
            last_successful_delivery_at TIMESTAMPTZ,
            last_heartbeat_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            first_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            key_prefix TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (org_id, collector_id)
        );
        CREATE INDEX idx_collectors_org_heartbeat
            ON collectors (org_id, last_heartbeat_at DESC);
        ALTER TABLE collectors ENABLE ROW LEVEL SECURITY;
        ALTER TABLE collectors FORCE ROW LEVEL SECURITY;
        CREATE POLICY metis_tenant_isolation ON collectors
            USING {_HARDENED_PREDICATE}
            WITH CHECK {_HARDENED_PREDICATE};
        GRANT SELECT, INSERT, UPDATE, DELETE ON collectors TO metis_edge_runtime;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        REVOKE SELECT, INSERT, UPDATE, DELETE ON collectors FROM metis_edge_runtime;
        DROP POLICY IF EXISTS metis_tenant_isolation ON collectors;
        ALTER TABLE collectors DISABLE ROW LEVEL SECURITY;
        DROP TABLE IF EXISTS collectors;
        """
    )
