"""Add audit_logs table for tracking in-app changes

Revision ID: 0005_audit_logs
Revises: 0004_agent_type_reporting
Create Date: 2026-11-28 19:58:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0005_audit_logs"
down_revision: str | None = "0004_agent_type_reporting"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS audit_logs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            actor TEXT NOT NULL DEFAULT 'admin',
            category TEXT NOT NULL,
            action TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            summary TEXT NOT NULL,
            changes JSONB NOT NULL DEFAULT '{}'::jsonb
        );

        CREATE INDEX IF NOT EXISTS idx_audit_logs_org_time
            ON audit_logs (org_id, occurred_at DESC);

        CREATE INDEX IF NOT EXISTS idx_audit_logs_org_category_time
            ON audit_logs (org_id, category, occurred_at DESC);
    """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_audit_logs_org_category_time;")
    op.execute("DROP INDEX IF EXISTS idx_audit_logs_org_time;")
    op.execute("DROP TABLE IF EXISTS audit_logs;")
