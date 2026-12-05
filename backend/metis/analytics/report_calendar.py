"""Workspace calendar boundaries for reports over UTC telemetry."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import asyncpg

from metis.tenant import control_connection, tenant_connection

SQL_ZONE = "COALESCE(NULLIF(current_setting('metis.report_timezone', true), ''), 'UTC')"


def report_zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError):
        return ZoneInfo("UTC")


def report_midnight(day: date, timezone: str) -> datetime:
    local = datetime.combine(day, datetime.min.time(), tzinfo=report_zone(timezone))
    try:
        return local.astimezone(UTC)
    except OverflowError:
        return (datetime.min if day == date.min else datetime.max).replace(tzinfo=UTC)


@asynccontextmanager
async def report_connection(
    pool: asyncpg.Pool, org_id: UUID, timezone: str, *, instance_wide: bool = False,
) -> AsyncIterator[asyncpg.Connection]:
    local_timezone = timezone != "UTC"
    connection = (
        control_connection(pool, transaction=local_timezone) if instance_wide
        else tenant_connection(pool, org_id, transaction=local_timezone)
    )
    async with connection as conn:
        if local_timezone:
            await conn.execute("SELECT set_config('metis.report_timezone', $1, true)", report_zone(timezone).key)
        yield conn


def report_rollup(
    timezone: str, start: str | None, end: str, *, user: str | None = None,
    activity: bool = False, tools: bool = False,
) -> str:
    """Select indexed timestamp rows and aggregate them on the requested local days.

    The date and user expressions are repository SQL placeholders. UTC queries can
    retain the existing stored rollups. The portion of a request rollup without
    retained event timestamps keeps its original date.
    """
    if timezone == "UTC":
        return "daily_user_stats"

    day = f"(e.occurred_at AT TIME ZONE {SQL_ZONE})::date"
    # Bound by UTC timestamps for partition pruning, then test the exact local dates.
    lower = f"AND e.occurred_at >= ({start} - 1)::timestamp AT TIME ZONE 'UTC'" if start else ""
    user_filter = f"AND e.user_identifier = {user}" if user else ""
    scope = f"e.org_id = $1 {lower} AND e.occurred_at < ({end} + 1)::timestamp AT TIME ZONE 'UTC' {user_filter}"
    local_start = f"AND {day} >= {start}" if start else ""
    local_scope = f"{scope} {local_start} AND {day} < {end}"
    request_totals = f"""
        SELECT e.org_id, {day} AS day, e.user_identifier, e.agent_type, e.model, e.client_surface,
               (e.occurred_at AT TIME ZONE 'UTC')::date AS utc_day,
               COALESCE(MAX(NULLIF(e.team_name, 'Unassigned')), 'Unassigned') AS team_name,
               COUNT(*) FILTER (WHERE e.event_type = 'api_request') AS request_count,
               COUNT(*) FILTER (WHERE e.event_type = 'api_error') AS error_count,
               COALESCE(SUM(e.input_tokens) FILTER (WHERE e.event_type = 'api_request'), 0) AS input_tokens,
               COALESCE(SUM(e.output_tokens) FILTER (WHERE e.event_type = 'api_request'), 0) AS output_tokens,
               COALESCE(SUM(e.cache_read_tokens) FILTER (WHERE e.event_type = 'api_request'), 0) AS cache_read_tokens,
               COALESCE(SUM(e.cache_creation_tokens) FILTER (WHERE e.event_type = 'api_request'), 0) AS cache_creation_tokens,
               COALESCE(SUM(e.cost_usd) FILTER (WHERE e.event_type = 'api_request'), 0) AS cost_usd,
               COUNT(*) FILTER (WHERE e.event_type = 'api_request' AND e.cost_source = 'reported') AS reported_cost_count,
               COUNT(*) FILTER (WHERE e.event_type = 'api_request' AND e.cost_source = 'estimated') AS estimated_cost_count,
               COUNT(*) FILTER (WHERE e.event_type = 'api_request' AND e.cost_source IS NULL AND e.cost_usd > 0)
                   AS historical_cost_count,
               COUNT(*) FILTER (WHERE e.event_type = 'api_request' AND e.cost_source = 'subscription')
                   AS subscription_cost_count
        FROM api_events e WHERE {scope}
        GROUP BY 1, 2, 3, 4, 5, 6, 7
        """

    request_columns = (
        "input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens", "cost_usd",
        "reported_cost_count", "estimated_cost_count", "historical_cost_count", "subscription_cost_count",
    )
    total_columns = ", ".join(f"SUM({column}) AS {column}" for column in ("request_count", "error_count", *request_columns))
    def legacy_value(name: str) -> str:
        return f"GREATEST(e.{name} - COALESCE(r.{name}, 0), 0)"

    legacy_requests = "e.request_count > COALESCE(r.request_count, 0)"
    legacy_columns = [f"CASE WHEN {legacy_requests} THEN {legacy_value(name)} ELSE 0 END" for name in request_columns]

    legacy_start = f"AND e.day >= {start}" if start else ""
    components = [f"""
        SELECT org_id, day, user_identifier, agent_type, model, client_surface, team_name,
               request_count, error_count, 0 AS session_count,
               input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens, cost_usd,
               0::float AS active_time_seconds, 0 AS tool_calls,
               reported_cost_count, estimated_cost_count, historical_cost_count, subscription_cost_count
        FROM requests
        WHERE day < {end} {f'AND day >= {start}' if start else ''}
        """, f"""
        SELECT e.org_id, e.day, e.user_identifier, e.agent_type, e.model, e.client_surface, e.team_name,
               {legacy_value('request_count')}, {legacy_value('error_count')}, 0,
               {', '.join(legacy_columns[:5])}, 0, 0, {', '.join(legacy_columns[5:])}
        FROM daily_user_stats e
        LEFT JOIN utc_requests r USING (org_id, day, user_identifier, agent_type, model, client_surface)
        WHERE e.org_id = $1 {legacy_start} AND e.day < {end} {user_filter}
          AND ({legacy_requests} OR e.error_count > COALESCE(r.error_count, 0))
        """]

    if activity:
        components.append(f"""
            SELECT e.org_id, {day}, e.user_identifier, e.agent_type, '', '',
                   COALESCE(MAX(NULLIF(e.team_name, 'Unassigned')), 'Unassigned'), 0, 0,
                   COALESCE(SUM(ROUND(e.value)) FILTER (WHERE e.metric_name = 'sessions'), 0),
                   0, 0, 0, 0, 0,
                   COALESCE(SUM(e.value) FILTER (WHERE e.metric_name = 'active_time_sec'), 0), 0, 0, 0, 0, 0
            FROM activity_metrics e WHERE {local_scope} AND e.metric_name IN ('sessions', 'active_time_sec')
                AND e.value > 0 AND e.value < 'Infinity'::float
            GROUP BY 1, 2, 3, 4
            """)

    if tools:
        components.append(f"""
            SELECT e.org_id, {day}, e.user_identifier, e.agent_type, '', '',
                   COALESCE(MAX(NULLIF(e.team_name, 'Unassigned')), 'Unassigned'),
                   0, 0, 0, 0, 0, 0, 0, 0, 0, COUNT(*), 0, 0, 0, 0
            FROM tool_events e WHERE {local_scope}
            GROUP BY 1, 2, 3, 4
            """)

    return f"""(
        WITH requests AS MATERIALIZED ({request_totals}), utc_requests AS (
            SELECT org_id, utc_day AS day, user_identifier, agent_type, model, client_surface, {total_columns}
            FROM requests GROUP BY 1, 2, 3, 4, 5, 6
        )
        {' UNION ALL '.join(components)}
    )"""
