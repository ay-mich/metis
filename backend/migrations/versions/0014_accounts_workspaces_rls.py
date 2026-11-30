"""Add named users, workspace memberships, OIDC auth states, optional billing, and RLS."""

from alembic import op

revision = "0014_accounts_workspaces_rls"
down_revision = "0013_database_runtime_roles"
branch_labels = None
depends_on = None

# Tenant-scoped tables protected by PostgreSQL Row-Level Security (`metis.tenant_id`).
# Note: `api_events`, `tool_events`, and `activity_metrics` are ingested via PostgreSQL
# `COPY FROM` by `metis_worker_runtime` (which PostgreSQL does not allow on RLS tables),
# so their tenant isolation continues to be enforced by mandatory `org_id` predicates.
_TENANT_TABLES = (
    "seats",
    "ingest_keys",
    "ingest_key_daily_stats",
    "daily_user_stats",
    "audit_logs",
    "org_memberships",
    "workspace_invitations",
    "org_subscriptions",
)


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE users (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            email TEXT NOT NULL UNIQUE CHECK (length(email) BETWEEN 3 AND 320 AND email = lower(email)),
            display_name TEXT NOT NULL DEFAULT '' CHECK (length(display_name) <= 120),
            avatar_url TEXT CHECK (avatar_url IS NULL OR length(avatar_url) <= 2048),
            auth_provider TEXT NOT NULL DEFAULT 'oidc' CHECK (auth_provider IN ('oidc', 'local')),
            provider_subject TEXT CHECK (provider_subject IS NULL OR length(provider_subject) <= 255),
            email_verified BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            last_login_at TIMESTAMPTZ
        );

        CREATE UNIQUE INDEX idx_users_provider_subject
            ON users (auth_provider, provider_subject)
            WHERE provider_subject IS NOT NULL;

        CREATE TABLE org_memberships (
            org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            role TEXT NOT NULL CHECK (role IN ('owner', 'admin', 'viewer')),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (org_id, user_id)
        );

        CREATE INDEX idx_org_memberships_user ON org_memberships (user_id);

        CREATE TABLE workspace_invitations (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            email TEXT NOT NULL CHECK (length(email) BETWEEN 3 AND 320 AND email = lower(email)),
            role TEXT NOT NULL CHECK (role IN ('admin', 'viewer')),
            token_hash TEXT NOT NULL UNIQUE CHECK (length(token_hash) = 64),
            invited_by UUID REFERENCES users(id) ON DELETE SET NULL,
            expires_at TIMESTAMPTZ NOT NULL,
            accepted_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE INDEX idx_workspace_invitations_org ON workspace_invitations (org_id, expires_at);
        CREATE INDEX idx_workspace_invitations_email ON workspace_invitations (email) WHERE accepted_at IS NULL;

        CREATE TABLE oidc_auth_states (
            state_hash TEXT PRIMARY KEY CHECK (length(state_hash) = 64),
            code_verifier TEXT NOT NULL CHECK (length(code_verifier) BETWEEN 43 AND 128),
            nonce TEXT NOT NULL CHECK (length(nonce) BETWEEN 16 AND 128),
            redirect_to TEXT NOT NULL DEFAULT '/' CHECK (length(redirect_to) <= 512),
            expires_at TIMESTAMPTZ NOT NULL
        );

        CREATE INDEX idx_oidc_auth_states_expiry ON oidc_auth_states (expires_at);

        CREATE TABLE org_subscriptions (
            org_id UUID PRIMARY KEY REFERENCES organizations(id) ON DELETE CASCADE,
            plan TEXT NOT NULL DEFAULT 'free' CHECK (plan IN ('free', 'pro', 'team', 'enterprise')),
            status TEXT NOT NULL DEFAULT 'active' CHECK (
                status IN ('active', 'trialing', 'past_due', 'canceled', 'incomplete')
            ),
            stripe_customer_id TEXT UNIQUE,
            stripe_subscription_id TEXT UNIQUE,
            seat_limit INTEGER CHECK (seat_limit IS NULL OR seat_limit >= 1),
            current_period_end TIMESTAMPTZ,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        ALTER TABLE dashboard_sessions
            ADD COLUMN user_id UUID REFERENCES users(id) ON DELETE CASCADE,
            ADD COLUMN auth_method TEXT NOT NULL DEFAULT 'password'
                CHECK (auth_method IN ('password', 'oidc'));

        CREATE INDEX idx_dashboard_sessions_user ON dashboard_sessions (user_id)
            WHERE user_id IS NOT NULL;

        -- Least-privilege runtime grants for the new tables (worker stays isolated).
        GRANT SELECT, INSERT, UPDATE ON users, org_subscriptions TO metis_edge_runtime;
        GRANT SELECT, INSERT, UPDATE, DELETE ON org_memberships, workspace_invitations TO metis_edge_runtime;
        GRANT SELECT, INSERT, DELETE ON oidc_auth_states TO metis_edge_runtime;
        GRANT DELETE ON organizations TO metis_edge_runtime;
        """
    )

    # Enable PostgreSQL Row-Level Security on tenant-scoped tables.
    # When a transaction sets `SET LOCAL metis.tenant_id = '<org_uuid>'`, PostgreSQL
    # enforces strict single-tenant boundaries even if a query omits `WHERE org_id = $1`.
    op.execute(
        """
        ALTER TABLE organizations ENABLE ROW LEVEL SECURITY;
        CREATE POLICY metis_tenant_isolation ON organizations
            USING (
                NULLIF(current_setting('metis.tenant_id', true), '') IS NULL
                OR id = current_setting('metis.tenant_id', true)::uuid
            )
            WITH CHECK (
                NULLIF(current_setting('metis.tenant_id', true), '') IS NULL
                OR id = current_setting('metis.tenant_id', true)::uuid
            );
        """
    )
    for table in _TENANT_TABLES:
        op.execute(
            f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            CREATE POLICY metis_tenant_isolation ON {table}
                USING (
                    NULLIF(current_setting('metis.tenant_id', true), '') IS NULL
                    OR org_id = current_setting('metis.tenant_id', true)::uuid
                )
                WITH CHECK (
                    NULLIF(current_setting('metis.tenant_id', true), '') IS NULL
                    OR org_id = current_setting('metis.tenant_id', true)::uuid
                );
            """
        )


def downgrade() -> None:
    for table in _TENANT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS metis_tenant_isolation ON {table};")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")
    op.execute("DROP POLICY IF EXISTS metis_tenant_isolation ON organizations;")
    op.execute("ALTER TABLE organizations DISABLE ROW LEVEL SECURITY;")
    op.execute(
        """
        REVOKE DELETE ON organizations FROM metis_edge_runtime;
        ALTER TABLE dashboard_sessions
            DROP COLUMN IF EXISTS auth_method,
            DROP COLUMN IF EXISTS user_id;
        """
    )
    op.drop_table("org_subscriptions")
    op.drop_table("oidc_auth_states")
    op.drop_table("workspace_invitations")
    op.drop_table("org_memberships")
    op.drop_table("users")
