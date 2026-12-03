"""Scope pricing rules and record subscription coverage and latency samples."""
from __future__ import annotations

from alembic import op

revision = "0017_insights_integrity"
down_revision = "0016_pricing_schema_discovery"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE model_pricing ADD COLUMN enabled BOOLEAN NOT NULL DEFAULT true;
        ALTER TABLE model_pricing ADD COLUMN agent_type TEXT;
        UPDATE model_pricing SET enabled = false WHERE model_pattern IN (
            'gpt-6.2%', 'gpt-6.1%', 'gpt-6%', 'openai/gpt-6%', 'gemini-4%pro%',
            'gemini-4%flash%', 'gemini-4%', 'google/gemini-4%', 'deepseek/deepseek-v4%',
            'deepseek/%', 'deepseek-%'
        );
        UPDATE model_pricing SET agent_type = 'github_copilot'
        WHERE model_pattern IN ('nes-callisto%', 'copilot-suggestions%');
        REVOKE INSERT, UPDATE, DELETE ON model_pricing FROM metis_edge_runtime;

        CREATE TABLE workspace_model_pricing (
            org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            agent_type TEXT NOT NULL,
            model_pattern TEXT NOT NULL,
            input_per_1m NUMERIC(12,4) NOT NULL CHECK (input_per_1m BETWEEN 0 AND 10000),
            output_per_1m NUMERIC(12,4) NOT NULL CHECK (output_per_1m BETWEEN 0 AND 10000),
            cache_write_per_1m NUMERIC(12,4) NOT NULL CHECK (cache_write_per_1m BETWEEN 0 AND 10000),
            cache_read_per_1m NUMERIC(12,4) NOT NULL CHECK (cache_read_per_1m BETWEEN 0 AND 10000),
            billing_mode TEXT NOT NULL CHECK (billing_mode IN ('per_token', 'subscription')),
            replacement_model TEXT,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (org_id, agent_type, model_pattern)
        );
        GRANT SELECT, INSERT, UPDATE, DELETE ON workspace_model_pricing TO metis_edge_runtime;
        GRANT SELECT ON workspace_model_pricing TO metis_worker_runtime;
        ALTER TABLE workspace_model_pricing ENABLE ROW LEVEL SECURITY;
        ALTER TABLE workspace_model_pricing FORCE ROW LEVEL SECURITY;
        CREATE POLICY metis_tenant_isolation ON workspace_model_pricing
            USING (org_id = NULLIF(current_setting('metis.tenant_id', true), '')::uuid
                   OR pg_has_role('metis_worker_runtime', 'USAGE'))
            WITH CHECK (org_id = NULLIF(current_setting('metis.tenant_id', true), '')::uuid);

        ALTER TABLE api_events DROP CONSTRAINT api_events_valid_cost_source;
        ALTER TABLE api_events ADD CONSTRAINT api_events_valid_cost_source CHECK (
            cost_source IN ('reported', 'estimated', 'unavailable', 'subscription')
            AND (cost_source NOT IN ('unavailable', 'subscription') OR cost_usd = 0)
        );
        ALTER TABLE daily_user_stats ADD COLUMN subscription_cost_count INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE daily_user_stats ADD CONSTRAINT daily_valid_subscription_count CHECK (
            subscription_cost_count >= 0 AND subscription_cost_count::bigint + reported_cost_count
                + estimated_cost_count + historical_cost_count <= request_count
        );
        GRANT UPDATE (reported_cost_count, estimated_cost_count, historical_cost_count,
                      subscription_cost_count) ON daily_user_stats TO metis_edge_runtime;

        ALTER TABLE otlp_schema_observations ADD COLUMN agent_type TEXT NOT NULL DEFAULT 'unknown';
        ALTER TABLE otlp_schema_observations DROP CONSTRAINT otlp_schema_observations_pkey;
        ALTER TABLE otlp_schema_observations ADD PRIMARY KEY
            (org_id, agent_type, signal, item_name, attr_key, temporality, status);

        CREATE TABLE genai_metric_points (
            org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            occurred_at TIMESTAMPTZ NOT NULL,
            started_at TIMESTAMPTZ NOT NULL,
            series_id BYTEA NOT NULL,
            agent_type TEXT NOT NULL,
            team_name TEXT NOT NULL,
            model TEXT NOT NULL,
            metric_name TEXT NOT NULL,
            source_metric TEXT NOT NULL,
            cumulative BOOLEAN NOT NULL,
            total DOUBLE PRECISION NOT NULL,
            bounds DOUBLE PRECISION[] NOT NULL,
            bucket_counts BIGINT[] NOT NULL
        );
        CREATE INDEX idx_genai_metric_points_org_time ON genai_metric_points (org_id, occurred_at);
        CREATE INDEX idx_genai_metric_points_series ON genai_metric_points
            (org_id, series_id, started_at, occurred_at DESC);
        CREATE INDEX idx_genai_metric_points_retention ON genai_metric_points (occurred_at);
        GRANT SELECT, INSERT ON genai_metric_points TO metis_edge_runtime, metis_worker_runtime;
        ALTER TABLE genai_metric_points ENABLE ROW LEVEL SECURITY;
        ALTER TABLE genai_metric_points FORCE ROW LEVEL SECURITY;
        CREATE POLICY metis_tenant_isolation ON genai_metric_points
            USING (org_id = NULLIF(current_setting('metis.tenant_id', true), '')::uuid
                   OR pg_has_role('metis_worker_runtime', 'USAGE'))
            WITH CHECK (org_id = NULLIF(current_setting('metis.tenant_id', true), '')::uuid
                        OR pg_has_role('metis_worker_runtime', 'USAGE'));
    """)


def downgrade() -> None:
    op.execute("""
        DROP TABLE genai_metric_points;
        DELETE FROM otlp_schema_observations newer USING otlp_schema_observations older
        WHERE newer.agent_type > older.agent_type
          AND (newer.org_id, newer.signal, newer.item_name, newer.attr_key, newer.temporality, newer.status)
              = (older.org_id, older.signal, older.item_name, older.attr_key, older.temporality, older.status);
        ALTER TABLE otlp_schema_observations DROP CONSTRAINT otlp_schema_observations_pkey;
        ALTER TABLE otlp_schema_observations DROP COLUMN agent_type;
        ALTER TABLE otlp_schema_observations ADD PRIMARY KEY
            (org_id, signal, item_name, attr_key, temporality, status);

        REVOKE UPDATE (reported_cost_count, estimated_cost_count, historical_cost_count,
                       subscription_cost_count) ON daily_user_stats FROM metis_edge_runtime;
        ALTER TABLE daily_user_stats DROP CONSTRAINT daily_valid_subscription_count;
        ALTER TABLE daily_user_stats DROP COLUMN subscription_cost_count;
        UPDATE api_events SET cost_source = 'unavailable' WHERE cost_source = 'subscription';
        ALTER TABLE api_events DROP CONSTRAINT api_events_valid_cost_source;
        ALTER TABLE api_events ADD CONSTRAINT api_events_valid_cost_source CHECK (
            cost_source IN ('reported', 'estimated', 'unavailable')
            AND (cost_source <> 'unavailable' OR cost_usd = 0)
        );
        DROP TABLE workspace_model_pricing;
        ALTER TABLE model_pricing DROP COLUMN enabled, DROP COLUMN agent_type;
        GRANT INSERT, UPDATE, DELETE ON model_pricing TO metis_edge_runtime;
    """)
