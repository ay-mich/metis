"""Invalidate queued content when a workspace changes capture modes."""

from alembic import op

revision = "0027_capture_policy_generation"
down_revision = "0026_worker_privacy_mode_read"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE organizations ADD COLUMN capture_generation bigint NOT NULL DEFAULT 0;

        CREATE FUNCTION advance_capture_generation() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp
        AS $$
        BEGIN
            NEW.capture_generation := OLD.capture_generation + 1;
            RETURN NEW;
        END
        $$;
        CREATE TRIGGER organizations_capture_generation
        BEFORE UPDATE OF privacy_mode ON organizations
        FOR EACH ROW WHEN (OLD.privacy_mode IS DISTINCT FROM NEW.privacy_mode)
        EXECUTE FUNCTION advance_capture_generation();

        -- Share locks serialize capture persistence against privacy changes. The restricted
        -- worker can acquire those locks without getting UPDATE privileges on organizations.
        DO $migration$
        BEGIN
            EXECUTE format($definition$
                CREATE FUNCTION %1$I.lock_capture_policies(uuid[])
                RETURNS TABLE (org_id uuid, capture_generation bigint)
                LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
                AS $body$
                    SELECT o.id, o.capture_generation
                    FROM %1$I.organizations o
                    WHERE o.id = ANY($1) AND o.privacy_mode = 'full_capture'
                    ORDER BY o.id
                    FOR SHARE OF o
                $body$
            $definition$, current_schema());
        END
        $migration$;
        REVOKE ALL ON FUNCTION lock_capture_policies(uuid[]) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION lock_capture_policies(uuid[]) TO metis_worker_runtime;
    """)


def downgrade() -> None:
    op.execute("""
        DROP FUNCTION lock_capture_policies(uuid[]);
        DROP TRIGGER organizations_capture_generation ON organizations;
        DROP FUNCTION advance_capture_generation();
        ALTER TABLE organizations DROP COLUMN capture_generation;
    """)
