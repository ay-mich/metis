"""Store imported provider totals and privacy-filtered delivery outcomes."""
from __future__ import annotations

from alembic import op

revision = "0018_reporting_imports"
down_revision = "0017_insights_integrity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE otlp_schema_observations ADD COLUMN unit TEXT NOT NULL DEFAULT '';
        ALTER TABLE otlp_schema_observations ADD COLUMN point_kind TEXT NOT NULL DEFAULT '';
        CREATE TABLE provider_report_values (
            org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            dataset TEXT NOT NULL CHECK (dataset IN ('billing', 'adoption')),
            day DATE NOT NULL,
            source TEXT NOT NULL,
            agent_type TEXT NOT NULL,
            team_name TEXT NOT NULL DEFAULT '',
            measure TEXT NOT NULL,
            unit TEXT NOT NULL,
            amount NUMERIC(18, 6) NOT NULL,
            PRIMARY KEY (org_id, dataset, day, source, agent_type, team_name, measure, unit)
        );
        CREATE TABLE delivery_report_events (
            org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            kind TEXT NOT NULL CHECK (kind IN ('pull_request', 'deployment')),
            reference_hash BYTEA NOT NULL CHECK (octet_length(reference_hash) = 32),
            occurred_at TIMESTAMPTZ NOT NULL,
            team_name TEXT NOT NULL DEFAULT '',
            agent_type TEXT NOT NULL DEFAULT '',
            reviewed_at TIMESTAMPTZ,
            merged_at TIMESTAMPTZ,
            closed_at TIMESTAMPTZ,
            first_ci_passed BOOLEAN,
            commit_at TIMESTAMPTZ,
            failed BOOLEAN,
            recovered_at TIMESTAMPTZ,
            rework BOOLEAN,
            PRIMARY KEY (org_id, kind, reference_hash)
        );
        CREATE INDEX idx_delivery_report_window ON delivery_report_events (org_id, occurred_at);

        GRANT SELECT, INSERT, UPDATE ON provider_report_values, delivery_report_events TO metis_edge_runtime;
        ALTER TABLE provider_report_values ENABLE ROW LEVEL SECURITY;
        ALTER TABLE provider_report_values FORCE ROW LEVEL SECURITY;
        ALTER TABLE delivery_report_events ENABLE ROW LEVEL SECURITY;
        ALTER TABLE delivery_report_events FORCE ROW LEVEL SECURITY;
        CREATE POLICY metis_tenant_isolation ON provider_report_values
            USING (org_id = NULLIF(current_setting('metis.tenant_id', true), '')::uuid)
            WITH CHECK (org_id = NULLIF(current_setting('metis.tenant_id', true), '')::uuid);
        CREATE POLICY metis_tenant_isolation ON delivery_report_events
            USING (org_id = NULLIF(current_setting('metis.tenant_id', true), '')::uuid)
            WITH CHECK (org_id = NULLIF(current_setting('metis.tenant_id', true), '')::uuid);
    """)


def downgrade() -> None:
    op.execute("""
        DROP TABLE delivery_report_events, provider_report_values;
        ALTER TABLE otlp_schema_observations DROP COLUMN unit, DROP COLUMN point_kind;
    """)
