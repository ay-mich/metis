"""Let telemetry writers lock surviving workspace rows before flushing."""

from alembic import op

revision = "0034_telemetry_org_locks"
down_revision = "0033_checkout_and_policy_metrics"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        DO $migration$
        BEGIN
            EXECUTE format($definition$
                CREATE FUNCTION %1$I.lock_platform_telemetry_orgs(uuid[])
                RETURNS SETOF uuid
                LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
                AS $body$
                    SELECT o.id
                    FROM %1$I.organizations o
                    WHERE o.id = ANY($1)
                    ORDER BY o.id
                    FOR KEY SHARE OF o
                $body$
            $definition$, current_schema());
        END
        $migration$;
        REVOKE ALL ON FUNCTION lock_platform_telemetry_orgs(uuid[]) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION lock_platform_telemetry_orgs(uuid[]) TO metis_edge_runtime, metis_worker_runtime;
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION lock_platform_telemetry_orgs(uuid[])")
