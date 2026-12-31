from __future__ import annotations

from collections.abc import Collection
from uuid import UUID

import asyncpg


def workspace_pattern_match_sql(model_expr: str, alias: str = "") -> str:
    """Return a SQL predicate matching exact or wildcard workspace pricing patterns."""
    col = f"{alias}.model_pattern" if alias else "model_pattern"
    return (
        f"({col} = lower({model_expr}) "
        f"OR (position('%' in {col}) > 0 "
        f"AND lower({model_expr}) LIKE replace(lower({col}), '_', '\\_')))"
    )


def matching_rate(org: str, agent: str, model: str) -> str:
    """Return a lateral query over trusted SQL expressions."""
    return f"""
        SELECT input_per_1m, output_per_1m, cache_write_per_1m, cache_read_per_1m, billing_mode
        FROM (
            SELECT model_pattern, input_per_1m, output_per_1m, cache_write_per_1m,
                   cache_read_per_1m, billing_mode, 0 AS priority
            FROM workspace_model_pricing
            WHERE org_id = {org} AND agent_type = {agent}
              AND {workspace_pattern_match_sql(model)}
            UNION ALL
            SELECT '' AS model_pattern, 0::numeric AS input_per_1m, 0::numeric AS output_per_1m,
                   0::numeric AS cache_write_per_1m, 0::numeric AS cache_read_per_1m,
                   'subscription' AS billing_mode, 1 AS priority
            FROM workspace_provider_subscriptions
            WHERE org_id = {org} AND agent_type = {agent} AND included_all_models = TRUE
            UNION ALL
            SELECT model_pattern, input_per_1m, output_per_1m, cache_write_per_1m,
                   cache_read_per_1m, billing_mode, 2
            FROM model_pricing
            WHERE enabled AND (agent_type IS NULL OR agent_type = {agent})
              AND lower({model}) LIKE replace(lower(model_pattern), '_', '\\_')
        ) rates
        ORDER BY priority, (position('%' in model_pattern) > 0), length(replace(model_pattern, '%', '')) DESC, model_pattern
        LIMIT 1
    """


async def lock_pricing_workspaces(
    conn: asyncpg.Connection, org_ids: Collection[UUID], *, shared: bool = False,
) -> None:
    # Live writers share the same pricing snapshot boundary. Pricing updates and
    # backfills take the exclusive form and wait for in-flight writers to finish.
    lock = "pg_advisory_xact_lock_shared" if shared else "pg_advisory_xact_lock"
    await conn.execute(
        f"""
        SELECT {lock}(lock_key)
        FROM (
            SELECT DISTINCT hashtextextended('metis.model_pricing:' || org_id::text, 0) AS lock_key
            FROM unnest($1::uuid[]) AS items(org_id)
            ORDER BY lock_key
        ) ordered
        """,
        list(org_ids),
    )
