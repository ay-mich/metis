"""Add multi-agent model pricing and organization agent preferences

Revision ID: 0002_multi_agent_support
Revises: 0001_initial_schema
Create Date: 2026-11-28 00:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0002_multi_agent_support"
down_revision: Union[str, None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Organization-level coding agent selection & lightweight onboarding state
    op.execute("""
        ALTER TABLE organizations
            ADD COLUMN IF NOT EXISTS enabled_agents TEXT[] NOT NULL DEFAULT ARRAY['claude_code']::TEXT[],
            ADD COLUMN IF NOT EXISTS onboarding_completed BOOLEAN NOT NULL DEFAULT FALSE;
    """)

    # 2. Seed fallback model pricing (USD per 1M tokens) for OpenAI, Gemini, and OpenRouter
    op.execute("""
        INSERT INTO model_pricing (model_pattern, input_per_1m, output_per_1m, cache_write_per_1m, cache_read_per_1m)
        VALUES
            -- OpenAI / Codex CLI
            ('gpt-5%',                       1.2500, 10.0000,  1.2500, 0.1250),
            ('gpt-4.1-mini%',                0.4000,  1.6000,  0.4000, 0.1000),
            ('gpt-4.1-nano%',                0.1000,  0.4000,  0.1000, 0.0250),
            ('gpt-4.1%',                     2.0000,  8.0000,  2.0000, 0.5000),
            ('gpt-4o-mini%',                 0.1500,  0.6000,  0.1500, 0.0750),
            ('gpt-4o%',                      2.5000, 10.0000,  2.5000, 1.2500),
            ('o4-mini%',                     1.1000,  4.4000,  1.1000, 0.2750),
            ('o3-mini%',                     1.1000,  4.4000,  1.1000, 0.5500),
            ('o3%',                          2.0000,  8.0000,  2.0000, 0.5000),
            ('codex%',                       1.5000,  6.0000,  1.5000, 0.3750),
            -- Google Gemini CLI
            ('gemini-3%pro%',                2.0000, 12.0000,  2.0000, 0.2000),
            ('gemini-3%flash%',              0.5000,  3.0000,  0.5000, 0.0500),
            ('gemini-2.5-pro%',              1.2500, 10.0000,  1.2500, 0.3125),
            ('gemini-2.5-flash%',            0.1500,  0.6000,  0.1500, 0.0375),
            ('gemini-2.0-flash%',            0.1000,  0.4000,  0.1000, 0.0250),
            -- OpenRouter provider-prefixed model names
            ('anthropic/claude-opus%',      15.0000, 75.0000, 18.7500, 1.5000),
            ('anthropic/claude-sonnet%',     3.0000, 15.0000,  3.7500, 0.3000),
            ('anthropic/claude-haiku%',      0.8000,  4.0000,  1.0000, 0.0800),
            ('openai/gpt-5%',                1.2500, 10.0000,  1.2500, 0.1250),
            ('openai/gpt-4.1%',              2.0000,  8.0000,  2.0000, 0.5000),
            ('openai/o3%',                   2.0000,  8.0000,  2.0000, 0.5000),
            ('google/gemini-2.5-pro%',       1.2500, 10.0000,  1.2500, 0.3125),
            ('google/gemini-2.5-flash%',     0.1500,  0.6000,  0.1500, 0.0375)
        ON CONFLICT (model_pattern) DO NOTHING;
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE organizations
            DROP COLUMN IF EXISTS onboarding_completed,
            DROP COLUMN IF EXISTS enabled_agents;
    """)
