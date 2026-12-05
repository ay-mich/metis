"""Return capture retention while holding the workspace policy lock."""

from alembic import op

revision = "0032_capture_retention_policy"
down_revision = "0031_checkout_attempt_metadata"
branch_labels = None
depends_on = None


def _replace_policy(*, include_retention: bool) -> None:
    columns = ", content_retention_days integer" if include_retention else ""
    values = ", o.content_retention_days" if include_retention else ""
    op.execute("DROP FUNCTION lock_capture_policies(uuid[])")
    op.execute(f"""
        DO $migration$
        BEGIN
            EXECUTE format($definition$
                CREATE FUNCTION %1$I.lock_capture_policies(uuid[])
                RETURNS TABLE (org_id uuid, capture_generation bigint{columns})
                LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
                AS $body$
                    SELECT o.id, o.capture_generation{values}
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


def upgrade() -> None:
    _replace_policy(include_retention=True)


def downgrade() -> None:
    _replace_policy(include_retention=False)
