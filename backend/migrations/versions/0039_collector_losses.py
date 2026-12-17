"""Track collector loss deltas by report time.

Revision ID: 0039_collector_losses
Revises: 0038_collectors_and_health
Create Date: 2026-12-16 05:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0039_collector_losses"
down_revision: str | Sequence[str] | None = "0038_collectors_and_health"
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
        -- Record only changes, at the instant the loss was first reported.
        CREATE TABLE collector_losses (
            org_id UUID NOT NULL,
            collector_id TEXT NOT NULL,
            reported_at TIMESTAMPTZ NOT NULL DEFAULT statement_timestamp(),
            events BIGINT NOT NULL CHECK (events > 0),
            FOREIGN KEY (org_id, collector_id) REFERENCES collectors ON DELETE CASCADE
        );
        CREATE INDEX idx_collector_loss_window ON collector_losses (org_id, reported_at);
        ALTER TABLE collector_losses ENABLE ROW LEVEL SECURITY;
        ALTER TABLE collector_losses FORCE ROW LEVEL SECURITY;
        CREATE POLICY metis_tenant_isolation ON collector_losses
            USING {_HARDENED_PREDICATE} WITH CHECK {_HARDENED_PREDICATE};
        GRANT SELECT, INSERT ON collector_losses TO metis_edge_runtime;
        CREATE FUNCTION record_collector_loss() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE delta BIGINT;
        BEGIN
            delta := NEW.dropped_events;
            IF TG_OP = 'UPDATE' AND OLD.dropped_events <= NEW.dropped_events THEN
                delta := delta - OLD.dropped_events;
            END IF;
            IF delta > 0 THEN
                INSERT INTO collector_losses(org_id, collector_id, events)
                VALUES (NEW.org_id, NEW.collector_id, delta);
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER collector_loss AFTER INSERT OR UPDATE OF dropped_events ON collectors
            FOR EACH ROW EXECUTE FUNCTION record_collector_loss();
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TRIGGER collector_loss ON collectors;
        DROP FUNCTION record_collector_loss();
        DROP TABLE collector_losses;
        """
    )
