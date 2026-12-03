"""Add workspace provider subscription pricing and seat cost override flag.

Revision ID: 0023_provider_subscriptions
Revises: 0022_worker_subscription_read
Create Date: 2026-12-03 17:00:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0023_provider_subscriptions"
down_revision: str | Sequence[str] | None = "0022_worker_subscription_read"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE workspace_provider_subscriptions (
            org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            agent_type TEXT NOT NULL,
            plan_name TEXT NOT NULL DEFAULT '',
            seat_cost_usd NUMERIC(12,2) NOT NULL CHECK (seat_cost_usd BETWEEN 0 AND 99999999.99),
            billing_cycle TEXT NOT NULL DEFAULT 'monthly' CHECK (billing_cycle IN ('monthly', 'annual')),
            monthly_seat_cost_usd NUMERIC(12,2) NOT NULL CHECK (monthly_seat_cost_usd BETWEEN 0 AND 99999999.99),
            included_all_models BOOLEAN NOT NULL DEFAULT TRUE,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (org_id, agent_type)
        );
        GRANT SELECT, INSERT, UPDATE, DELETE ON workspace_provider_subscriptions TO metis_edge_runtime;
        GRANT SELECT ON workspace_provider_subscriptions TO metis_worker_runtime;
        ALTER TABLE workspace_provider_subscriptions ENABLE ROW LEVEL SECURITY;
        ALTER TABLE workspace_provider_subscriptions FORCE ROW LEVEL SECURITY;
        CREATE POLICY metis_tenant_isolation ON workspace_provider_subscriptions
            USING (org_id = NULLIF(current_setting('metis.tenant_id', true), '')::uuid
                   OR pg_has_role('metis_worker_runtime', 'USAGE'))
            WITH CHECK (org_id = NULLIF(current_setting('metis.tenant_id', true), '')::uuid);

        ALTER TABLE seats
            ADD COLUMN custom_seat_cost_override BOOLEAN NOT NULL DEFAULT FALSE;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE seats
            DROP COLUMN IF EXISTS custom_seat_cost_override;
        DROP TABLE IF EXISTS workspace_provider_subscriptions;
        """
    )
