"""Add model pricing billing modes, seed newer model rates, and add OTLP schema discovery."""
from __future__ import annotations

from alembic import op

revision = "0016_pricing_schema_discovery"
down_revision = "0015_tenant_and_billing_guards"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Support 'per_token' vs 'subscription' billing modes on model_pricing
    op.execute("""
        ALTER TABLE model_pricing
            ADD COLUMN IF NOT EXISTS billing_mode TEXT NOT NULL DEFAULT 'per_token';
    """)

    # 2. Seed current model families (GPT-6, Gemini 4, DeepSeek) and subscription-included IDE models
    op.execute("""
        INSERT INTO model_pricing (
            model_pattern, input_per_1m, output_per_1m,
            cache_write_per_1m, cache_read_per_1m, billing_mode
        )
        VALUES
            -- OpenAI / Codex GPT-6 family (fallback rates; editable in Settings)
            ('gpt-6.2%',              2.0000, 12.0000, 2.0000, 0.2000, 'per_token'),
            ('gpt-6.1%',              1.5000, 10.0000, 1.5000, 0.1500, 'per_token'),
            ('gpt-6%',                1.2500,  8.0000, 1.2500, 0.1250, 'per_token'),
            ('openai/gpt-6%',         1.5000, 10.0000, 1.5000, 0.1500, 'per_token'),
            -- Google Gemini 4 / Antigravity family (fallback rates; editable in Settings)
            ('gemini-4%pro%',         2.0000, 12.0000, 2.0000, 0.2000, 'per_token'),
            ('gemini-4%flash%',       0.5000,  3.0000, 0.5000, 0.0500, 'per_token'),
            ('gemini-4%',             1.2500,  8.0000, 1.2500, 0.1250, 'per_token'),
            ('google/gemini-4%',      1.2500,  8.0000, 1.2500, 0.1250, 'per_token'),
            -- DeepSeek (OpenCode / OpenRouter)
            ('deepseek/deepseek-v4%', 0.2700,  1.1000, 0.2700, 0.0700, 'per_token'),
            ('deepseek/%',            0.2700,  1.1000, 0.2700, 0.0700, 'per_token'),
            ('deepseek-%',            0.2700,  1.1000, 0.2700, 0.0700, 'per_token'),
            -- Subscription-included IDE completion models (GitHub Copilot / NES)
            ('nes-callisto%',         0.0000,  0.0000, 0.0000, 0.0000, 'subscription'),
            ('copilot-suggestions%',  0.0000,  0.0000, 0.0000, 0.0000, 'subscription')
        ON CONFLICT (model_pattern) DO NOTHING;
    """)

    # 3. Fix historical Codex rows where input_tokens included cache_read_tokens
    #    (OpenAI/Codex reports total input tokens inclusive of cached tokens, whereas
    #    Metis formulas treat input_tokens as uncached-only.)
    op.execute("""
        UPDATE api_events
        SET input_tokens = GREATEST(0, input_tokens - cache_read_tokens)
        WHERE agent_type = 'codex'
          AND event_type = 'api_request'
          AND cache_read_tokens > 0
          AND input_tokens >= cache_read_tokens;
    """)
    op.execute("""
        UPDATE daily_user_stats
        SET input_tokens = GREATEST(0, input_tokens - cache_read_tokens)
        WHERE agent_type = 'codex'
          AND cache_read_tokens > 0
          AND input_tokens >= cache_read_tokens;
    """)

    # 4. Privacy-safe OTLP schema discovery table (stores ONLY metric/event/attribute
    #    names and temporality — never attribute values, prompts, or secrets)
    op.execute("""
        CREATE TABLE IF NOT EXISTS otlp_schema_observations (
            org_id        UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            signal        TEXT NOT NULL,
            item_name     TEXT NOT NULL,
            attr_key      TEXT NOT NULL DEFAULT '',
            temporality   TEXT NOT NULL DEFAULT '',
            status        TEXT NOT NULL DEFAULT 'unmapped',
            seen_count    BIGINT NOT NULL DEFAULT 1,
            first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_seen_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (org_id, signal, item_name, attr_key, temporality, status)
        );
        CREATE INDEX IF NOT EXISTS idx_otlp_schema_obs_org_last
            ON otlp_schema_observations (org_id, last_seen_at DESC);
    """)

    # 5. Runtime role grants & RLS for pricing management and schema discovery
    op.execute("""
        GRANT SELECT, INSERT, UPDATE, DELETE ON model_pricing TO metis_edge_runtime;
        GRANT UPDATE (cost_usd, cost_source) ON api_events TO metis_edge_runtime;
        GRANT UPDATE (cost_usd) ON daily_user_stats TO metis_edge_runtime;
        GRANT SELECT ON otlp_schema_observations TO metis_edge_runtime;
        GRANT SELECT, INSERT, UPDATE ON otlp_schema_observations TO metis_worker_runtime;

        ALTER TABLE otlp_schema_observations ENABLE ROW LEVEL SECURITY;
        ALTER TABLE otlp_schema_observations FORCE ROW LEVEL SECURITY;
        CREATE POLICY metis_tenant_isolation ON otlp_schema_observations
            USING (
                org_id = NULLIF(current_setting('metis.tenant_id', true), '')::uuid
                OR pg_has_role('metis_worker_runtime', 'USAGE')
            )
            WITH CHECK (
                org_id = NULLIF(current_setting('metis.tenant_id', true), '')::uuid
                OR pg_has_role('metis_worker_runtime', 'USAGE')
            );
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS otlp_schema_observations;")
    op.execute("ALTER TABLE model_pricing DROP COLUMN IF EXISTS billing_mode;")
