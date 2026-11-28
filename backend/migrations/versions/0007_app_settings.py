"""Add app_settings JSONB column to organizations for localization and workspace defaults

Revision ID: 0007_app_settings
Revises: 0006_reasoning_tokens
Create Date: 2026-11-28 00:00:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0007_app_settings"
down_revision: str | None = "0006_reasoning_tokens"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE organizations
            ADD COLUMN IF NOT EXISTS app_settings JSONB NOT NULL DEFAULT '{}'::jsonb;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE organizations
            DROP COLUMN IF EXISTS app_settings;
        """
    )
