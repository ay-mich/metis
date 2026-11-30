"""Require tenant scope and persist a single Stripe Checkout attempt per workspace."""

from alembic import op

revision = "0015_tenant_and_billing_guards"
down_revision = "0014_accounts_workspaces_rls"
branch_labels = None
depends_on = None

_TENANT_KEYS = {
    "organizations": "id",
    "seats": "org_id",
    "ingest_keys": "org_id",
    "ingest_key_daily_stats": "org_id",
    "daily_user_stats": "org_id",
    "audit_logs": "org_id",
    "org_memberships": "org_id",
    "workspace_invitations": "org_id",
    "org_subscriptions": "org_id",
}
_CONTROL_TABLES = {
    "organizations", "ingest_keys", "org_memberships", "workspace_invitations", "org_subscriptions",
}


def upgrade() -> None:
    for table, key in _TENANT_KEYS.items():
        tenant = "NULLIF(current_setting('metis.tenant_id', true), '')"
        predicate = f"{key} = {tenant}::uuid"
        if table in _CONTROL_TABLES:
            predicate += f" OR ({tenant} IS NULL AND current_setting('metis.control_plane', true) = 'on')"
        # The trusted ingest worker consumes multi-tenant batches. Its table grants
        # remain narrower than the dashboard edge's grants.
        predicate += " OR pg_has_role('metis_worker_runtime', 'USAGE')"
        op.execute(f"ALTER POLICY metis_tenant_isolation ON {table} USING ({predicate}) WITH CHECK ({predicate})")
    op.execute("""
        ALTER TABLE users ADD COLUMN provider_issuer TEXT;
        DELETE FROM dashboard_sessions WHERE auth_method = 'oidc';
        DROP INDEX idx_users_provider_subject;
        CREATE UNIQUE INDEX idx_users_provider_subject
            ON users (auth_provider, provider_issuer, provider_subject)
            WHERE provider_subject IS NOT NULL;
        ALTER TABLE org_subscriptions
            ADD COLUMN checkout_attempt UUID,
            ADD COLUMN checkout_plan TEXT,
            ADD COLUMN checkout_expires_at TIMESTAMPTZ;
    """)


def downgrade() -> None:
    for table, key in _TENANT_KEYS.items():
        tenant = "NULLIF(current_setting('metis.tenant_id', true), '')"
        predicate = f"{tenant} IS NULL OR {key} = {tenant}::uuid"
        op.execute(f"ALTER POLICY metis_tenant_isolation ON {table} USING ({predicate}) WITH CHECK ({predicate})")
    op.execute("""
        ALTER TABLE org_subscriptions
            DROP COLUMN checkout_attempt, DROP COLUMN checkout_plan, DROP COLUMN checkout_expires_at;
        DROP INDEX idx_users_provider_subject;
        ALTER TABLE users DROP COLUMN provider_issuer;
        CREATE UNIQUE INDEX idx_users_provider_subject
            ON users (auth_provider, provider_subject) WHERE provider_subject IS NOT NULL;
    """)
