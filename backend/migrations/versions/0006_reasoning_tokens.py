"""Add reasoning_tokens column to api_events for thinking-token analytics

Revision ID: 0006_reasoning_tokens
Revises: 0005_audit_logs
Create Date: 2026-11-28 00:00:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0006_reasoning_tokens"
down_revision: str | None = "0005_audit_logs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE api_events
            ADD COLUMN IF NOT EXISTS reasoning_tokens BIGINT NOT NULL DEFAULT 0;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE api_events
            DROP COLUMN IF EXISTS reasoning_tokens;
        """
    )
