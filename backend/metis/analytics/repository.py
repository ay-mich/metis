from __future__ import annotations

import json
import math
from contextlib import nullcontext
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

import asyncpg

from metis.analytics.insights import (
    compute_adoption_insights,
    compute_cache_insights,
    compute_platform_health_insights,
    compute_seat_insights,
    compute_spend_insights,
)
from metis.platform_telemetry import sanitize_client_network, sanitize_user_agent
from metis.tenant import tenant_connection

AdoptionInterval = Literal["day", "week", "month"]
InsightSection = Literal["spend", "adoption", "productivity", "mcp", "reliability"]


def _ingest_key_status(row: asyncpg.Record, now: datetime) -> str:
    if row["revoked_at"] is not None:
        return "revoked"
    if row["expires_at"] is not None and row["expires_at"] <= now:
        return "expired"
    if row["last_used_at"] is None:
        return "unused"
    return "stale" if row["last_used_at"] < now - timedelta(days=14) else "active"


DEFAULT_APP_SETTINGS: dict[str, Any] = {
    "timezone": "UTC",
    "locale": "auto",
    "display_currency": "auto",
    "date_format": "iso",
    "time_format": "24h",
    "week_starts_on": "monday",
    "default_date_range_days": 30,
    "default_dormant_days": 14,
    "cache_hit_target_pct": 70,
    "default_seat_cost_usd": 20.0,
}


def normalize_app_settings(raw: Any) -> dict[str, Any]:
    """Merge persisted JSONB app_settings over canonical defaults."""
    merged = dict(DEFAULT_APP_SETTINGS)
    parsed: dict[str, Any] = {}
    if isinstance(raw, str):
        try:
            decoded = json.loads(raw)
            if isinstance(decoded, dict):
                parsed = decoded
        except ValueError:
            parsed = {}
    elif isinstance(raw, dict):
        parsed = raw

    for key, default_val in DEFAULT_APP_SETTINGS.items():
        if key in parsed and parsed[key] is not None:
            merged[key] = parsed[key]
        else:
            merged[key] = default_val
    return merged


def _normalize_filter_values(value: str | list[str] | None) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, str):
        parts = [p.strip() for p in value.split(",") if p.strip()]
        return parts or None
    parts = [p.strip() for p in value if p and p.strip()]
    return parts or None


def _sql_in_clause(column: str, values: list[str] | None, params: list[Any]) -> str:
    if not values:
        return ""
    if len(values) == 1:
        params.append(values[0])
        return f"AND {column} = ${len(params)}"
    params.append(values)
    return f"AND {column} = ANY(${len(params)}::text[])"


def _sql_in_expr(column: str, values: list[str] | None, idx: int) -> str:
    if not values:
        return ""
    if len(values) == 1:
        return f"AND {column} = ${idx}"
    return f"AND {column} = ANY(${idx}::text[])"


def _safe_date_sub(d: date, delta: timedelta) -> date:
    try:
        return d - delta
    except OverflowError:
        return date.min


def _safe_date_add(d: date, delta: timedelta) -> date:
    try:
        return d + delta
    except OverflowError:
        return date.max


def _resolve_date_window(
    days: int,
    start_date: date | None = None,
    end_date: date | None = None,
) -> tuple[date, date, datetime, datetime, int]:
    """Return UTC calendar dates and an equivalent half-open timestamp window."""
    today = datetime.now(UTC).date()
    if start_date is None:
        until_day = end_date or today
        since_day = _safe_date_sub(until_day, timedelta(days=days - 1))
    else:
        since_day = start_date
        until_day = max(start_date, end_date or today)
    since_ts = datetime.combine(since_day, datetime.min.time(), tzinfo=UTC)
    try:
        until_ts = datetime.combine(until_day + timedelta(days=1), datetime.min.time(), tzinfo=UTC)
    except OverflowError:
        until_ts = datetime.max.replace(tzinfo=UTC)
    return since_day, until_day, since_ts, until_ts, (until_day - since_day).days + 1


# Both raw events and daily rollups use the workspace's configured UTC week boundary.
_WEEK_OFFSET = """COALESCE((
    SELECT CASE WHEN app_settings->>'week_starts_on' = 'sunday' THEN 1 ELSE 0 END
    FROM organizations WHERE id = $1
), 0)"""


def _week_start(day_expr: str) -> str:
    return f"(date_trunc('week', ({day_expr})::date + {_WEEK_OFFSET})::date - {_WEEK_OFFSET})"


def _daily_cost_columns(prefix: str = "") -> str:
    return ", ".join(
        f"COALESCE(SUM({prefix}{name}), 0)::bigint AS {alias}"
        for name, alias in (
            ("request_count", "cost_requests"),
            ("reported_cost_count", "reported_cost_count"),
            ("estimated_cost_count", "estimated_cost_count"),
            ("historical_cost_count", "historical_cost_count"),
        )
    )


def cost_coverage(row: Any) -> dict[str, int]:
    reported = int(row.get("reported_cost_count") or 0)
    estimated = int(row.get("estimated_cost_count") or 0)
    historical = int(row.get("historical_cost_count") or 0)
    return {
        "reported": reported,
        "estimated": estimated,
        "historical": historical,
        "unavailable": max(0, int(row.get("cost_requests") or 0) - reported - estimated - historical),
    }


class AnalyticsRepository:
    """PostgreSQL implementation of Metis analytics queries.

    Structured behind a single repository class so the event-table backend can
    later be swapped to ClickHouse/TimescaleDB if multi-tenant SaaS scale demands it.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        self.pool = pool

    async def get_teams(self, org_id: UUID) -> list[str]:
        async with tenant_connection(self.pool, org_id) as conn:
            rows = await conn.fetch(
                """
                SELECT DISTINCT team_name
                FROM seats
                WHERE org_id = $1 AND team_name IS NOT NULL AND team_name <> ''
                ORDER BY team_name
                """,
                org_id,
            )
        return [r["team_name"] for r in rows]

    async def get_seat_utilization(
        self,
        org_id: UUID,
        days: int = 30,
        dormant_days: int = 14,
        team: str | list[str] | None = None,
        agent: str | list[str] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        user_limit: int | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        cutoff_7d = now - timedelta(days=7)
        cutoff_30d = now - timedelta(days=30)
        cutoff_dormant = now - timedelta(days=dormant_days)
        since_day, until_day, _since_ts, until_ts, span_days = _resolve_date_window(
            days, start_date, end_date
        )
        team_vals = _normalize_filter_values(team)
        agent_vals = _normalize_filter_values(agent)

        async with tenant_connection(self.pool, org_id) as conn:
            params: list[Any] = [org_id, since_day, cutoff_dormant]
            team_filter = _sql_in_clause("s.team_name", team_vals, params)
            agent_filter = _sql_in_clause("agent_type", agent_vals, params)
            until_day_filter = ""
            until_ts_filter = ""
            if until_day is not None and until_ts is not None:
                params.append(until_day)
                until_day_filter = f"AND day <= ${len(params)}"
                params.append(until_ts)
                until_ts_filter = f"AND occurred_at < ${len(params)}"

            if agent_vals:
                agent_seen_cte = f""",
                agent_seen AS (
                    SELECT
                        user_identifier,
                        MIN(occurred_at) AS first_seen_at,
                        MAX(occurred_at) AS last_seen_at
                    FROM api_events
                    WHERE org_id = $1 {agent_filter}
                    GROUP BY user_identifier
                )"""
                first_seen_expr = "ag.first_seen_at"
                last_seen_expr = "ag.last_seen_at"
                dormant_expr = "(ag.last_seen_at IS NULL OR ag.last_seen_at < $3) AS is_dormant"
                agent_seen_join = "LEFT JOIN agent_seen ag ON ag.user_identifier = s.user_identifier"
            else:
                agent_seen_cte = ""
                first_seen_expr = "s.first_seen_at"
                last_seen_expr = "s.last_seen_at"
                dormant_expr = "(s.last_seen_at IS NULL OR s.last_seen_at < $3) AS is_dormant"
                agent_seen_join = ""

            limit_clause = ""
            if user_limit is not None:
                params.append(user_limit)
                limit_clause = f"LIMIT ${len(params)}"

            rows = await conn.fetch(
                f"""
                WITH period_stats AS (
                    SELECT
                        user_identifier,
                        SUM(request_count) AS requests,
                        SUM(cost_usd) AS cost_usd,
                        {_daily_cost_columns()},
                        SUM(active_time_seconds) AS active_time_seconds,
                        SUM(input_tokens + output_tokens + cache_read_tokens + cache_creation_tokens) AS total_tokens
                    FROM daily_user_stats
                    WHERE org_id = $1 AND day >= $2 {until_day_filter} {agent_filter}
                    GROUP BY user_identifier
                ),
                distinct_sessions AS (
                    SELECT
                        user_identifier,
                        COUNT(DISTINCT NULLIF(NULLIF(session_id, ''), 'unknown')) AS session_count
                    FROM api_events
                    WHERE org_id = $1 AND occurred_at >= ($2::date::timestamp AT TIME ZONE 'UTC') {until_ts_filter} {agent_filter}
                    GROUP BY user_identifier
                ){agent_seen_cte}
                SELECT
                    s.user_identifier,
                    COALESCE(s.display_name, s.user_identifier) AS display_name,
                    s.team_name,
                    s.is_licensed,
                    s.monthly_seat_cost::float AS monthly_seat_cost,
                    {first_seen_expr} AS first_seen_at,
                    {last_seen_expr} AS last_seen_at,
                    COALESCE(ps.requests, 0)::int AS requests,
                    COALESCE(ds.session_count, 0)::int AS sessions,
                    COALESCE(ps.cost_usd, 0)::float AS cost_usd,
                    ps.cost_requests, ps.reported_cost_count, ps.estimated_cost_count,
                    ps.historical_cost_count,
                    COALESCE(ps.active_time_seconds, 0)::float AS active_time_seconds,
                    COALESCE(ps.total_tokens, 0)::bigint AS total_tokens,
                    {dormant_expr}
                FROM seats s
                LEFT JOIN period_stats ps ON ps.user_identifier = s.user_identifier
                LEFT JOIN distinct_sessions ds ON ds.user_identifier = s.user_identifier
                {agent_seen_join}
                WHERE s.org_id = $1 {team_filter}
                ORDER BY is_dormant DESC, cost_usd DESC, s.user_identifier ASC
                {limit_clause}
                """,
                *params,
            )

        licensed_total = 0
        active_7d = 0
        active_30d = 0
        dormant_count = 0
        reclaimable_monthly_usd = 0.0
        seats_out: list[dict[str, Any]] = []

        for r in rows:
            last_seen = r["last_seen_at"]
            if r["is_licensed"]:
                licensed_total += 1
            if r["is_licensed"] and last_seen and last_seen >= cutoff_7d:
                active_7d += 1
            if r["is_licensed"] and last_seen and last_seen >= cutoff_30d:
                active_30d += 1
            if r["is_dormant"] and r["is_licensed"]:
                dormant_count += 1
                reclaimable_monthly_usd += r["monthly_seat_cost"]

            seats_out.append(
                {
                    "user_identifier": r["user_identifier"],
                    "display_name": r["display_name"],
                    "team_name": r["team_name"],
                    "is_licensed": r["is_licensed"],
                    "monthly_seat_cost": round(r["monthly_seat_cost"], 2),
                    "first_seen_at": r["first_seen_at"].isoformat() if r["first_seen_at"] else None,
                    "last_seen_at": last_seen.isoformat() if last_seen else None,
                    "requests": r["requests"],
                    "sessions": r["sessions"],
                    "cost_usd": round(r["cost_usd"], 4),
                    "cost_coverage": cost_coverage(r),
                    "active_hours": round(r["active_time_seconds"] / 3600.0, 2),
                    "total_tokens": r["total_tokens"],
                    "status": "dormant" if r["is_dormant"] else "active",
                }
            )

        utilization_pct = (
            round((active_30d / licensed_total) * 100.0, 1) if licensed_total > 0 else 0.0
        )

        result: dict[str, Any] = {
            "summary": {
                "licensed_seats": licensed_total,
                "active_7d": active_7d,
                "active_30d": active_30d,
                "dormant_seats": dormant_count,
                "dormant_threshold_days": dormant_days,
                "utilization_pct": utilization_pct,
                "reclaimable_monthly_usd": round(reclaimable_monthly_usd, 2),
            },
            "seats": seats_out,
        }
        result["insights"] = compute_seat_insights(result, days=span_days)
        return result

    async def import_roster(
        self, org_id: UUID, rows: list[dict[str, Any]], *, actor: str | None = None
    ) -> int:
        records: dict[str, tuple[str | None, str, float]] = {}
        for row in rows:
            email = row.get("email", "").strip().lower()
            if not email:
                continue
            previous_name = records[email][0] if email in records else None
            records[email] = (
                (row.get("display_name") or "").strip() or previous_name,
                (row.get("team_name") or "Unassigned").strip() or "Unassigned",
                float(row.get("monthly_seat_cost") or 0),
            )
        if not records:
            return 0

        names, teams, costs = zip(*records.values(), strict=True)
        async with tenant_connection(self.pool, org_id, transaction=True) as conn:
            command = await conn.execute(
                """
                INSERT INTO seats (
                    org_id, user_identifier, display_name, team_name,
                    is_licensed, monthly_seat_cost
                )
                SELECT $1, email, name, team, TRUE, seat_cost::numeric(10, 2)
                FROM unnest($2::text[], $3::text[], $4::text[], $5::float8[])
                     AS imported(email, name, team, seat_cost)
                ORDER BY email
                ON CONFLICT (org_id, user_identifier) DO UPDATE SET
                    display_name = COALESCE(EXCLUDED.display_name, seats.display_name),
                    team_name = EXCLUDED.team_name,
                    is_licensed = TRUE,
                    monthly_seat_cost = EXCLUDED.monthly_seat_cost
                WHERE (seats.display_name, seats.team_name, seats.is_licensed, seats.monthly_seat_cost)
                    IS DISTINCT FROM (
                        COALESCE(EXCLUDED.display_name, seats.display_name),
                        EXCLUDED.team_name, TRUE, EXCLUDED.monthly_seat_cost
                    )
                """,
                org_id,
                list(records),
                names,
                teams,
                costs,
            )
            changed = int(command.rsplit(" ", 1)[-1])
            if changed and actor is not None:
                await self.record_audit_log(
                    org_id=org_id,
                    actor=actor,
                    category="account",
                    action="account.imported",
                    entity_type="roster",
                    entity_id="roster",
                    summary=f"Imported {changed} seat{'s' if changed != 1 else ''}",
                    changes={"imported_count": changed, "teams": sorted(set(teams))[:10]},
                    connection=conn,
                )
        return changed

    async def get_spend_and_tokens(
        self,
        org_id: UUID,
        days: int = 30,
        team: str | list[str] | None = None,
        agent: str | list[str] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        user_limit: int | None = 50,
    ) -> dict[str, Any]:
        since_day, until_day, _since_ts, _until_ts, span_days = _resolve_date_window(
            days, start_date, end_date
        )
        team_vals = _normalize_filter_values(team)
        agent_vals = _normalize_filter_values(agent)
        params: list[Any] = [org_id, since_day]
        team_join_clause = _sql_in_clause("COALESCE(s.team_name, d.team_name)", team_vals, params)
        agent_d_clause = _sql_in_clause("d.agent_type", agent_vals, params)
        until_d_clause = ""
        if until_day is not None:
            params.append(until_day)
            until_d_clause = f"AND d.day <= ${len(params)}"

        async with tenant_connection(self.pool, org_id) as conn:
            totals = await conn.fetchrow(
                f"""
                SELECT
                    {_daily_cost_columns("d.")},
                    COALESCE(SUM(d.cost_usd), 0)::float AS total_cost_usd,
                    COALESCE(SUM(d.request_count), 0)::bigint AS total_requests,
                    COALESCE(SUM(d.input_tokens), 0)::bigint AS input_tokens,
                    COALESCE(SUM(d.output_tokens), 0)::bigint AS output_tokens,
                    COALESCE(SUM(d.cache_read_tokens), 0)::bigint AS cache_read_tokens,
                    COALESCE(SUM(d.cache_creation_tokens), 0)::bigint AS cache_creation_tokens
                FROM daily_user_stats d
                LEFT JOIN seats s
                    ON s.org_id = d.org_id AND s.user_identifier = d.user_identifier
                WHERE d.org_id = $1 AND d.day >= $2 {until_d_clause} AND d.model <> '' {team_join_clause} {agent_d_clause}
                """,
                *params,
            )

            daily_rows = await conn.fetch(
                f"""
                SELECT
                    d.day,
                    {_daily_cost_columns("d.")},
                    COALESCE(SUM(d.cost_usd), 0)::float AS cost_usd,
                    COALESCE(SUM(d.input_tokens), 0)::bigint AS input_tokens,
                    COALESCE(SUM(d.output_tokens), 0)::bigint AS output_tokens,
                    COALESCE(SUM(d.cache_read_tokens), 0)::bigint AS cache_read_tokens,
                    COALESCE(SUM(d.cache_creation_tokens), 0)::bigint AS cache_creation_tokens
                FROM daily_user_stats d
                LEFT JOIN seats s
                    ON s.org_id = d.org_id AND s.user_identifier = d.user_identifier
                WHERE d.org_id = $1 AND d.day >= $2 {until_d_clause} AND d.model <> '' {team_join_clause} {agent_d_clause}
                GROUP BY d.day
                ORDER BY d.day ASC
                """,
                *params,
            )

            by_model_rows = await conn.fetch(
                f"""
                SELECT
                    d.model,
                    COALESCE(SUM(d.request_count), 0)::bigint AS requests,
                    {_daily_cost_columns("d.")},
                    COALESCE(SUM(d.cost_usd), 0)::float AS cost_usd,
                    COALESCE(SUM(d.input_tokens), 0)::bigint AS input_tokens,
                    COALESCE(SUM(d.output_tokens), 0)::bigint AS output_tokens,
                    COALESCE(SUM(d.cache_read_tokens), 0)::bigint AS cache_read_tokens,
                    COALESCE(SUM(d.cache_creation_tokens), 0)::bigint AS cache_creation_tokens
                FROM daily_user_stats d
                LEFT JOIN seats s
                    ON s.org_id = d.org_id AND s.user_identifier = d.user_identifier
                WHERE d.org_id = $1 AND d.day >= $2 {until_d_clause} AND d.model <> '' {team_join_clause} {agent_d_clause}
                GROUP BY d.model
                ORDER BY cost_usd DESC
                """,
                *params,
            )

            by_team_rows = await conn.fetch(
                f"""
                SELECT
                    COALESCE(s.team_name, d.team_name) AS team_name,
                    COUNT(DISTINCT d.user_identifier)::int AS active_users,
                    {_daily_cost_columns("d.")},
                    COALESCE(SUM(d.cost_usd), 0)::float AS cost_usd,
                    COALESCE(SUM(d.input_tokens + d.output_tokens + d.cache_read_tokens + d.cache_creation_tokens), 0)::bigint AS total_tokens
                FROM daily_user_stats d
                LEFT JOIN seats s
                    ON s.org_id = d.org_id AND s.user_identifier = d.user_identifier
                WHERE d.org_id = $1 AND d.day >= $2 {until_d_clause} AND d.model <> ''
                    {team_join_clause} {agent_d_clause}
                GROUP BY COALESCE(s.team_name, d.team_name)
                ORDER BY cost_usd DESC
                """,
                *params,
            )

            user_params = list(params)
            user_limit_clause = ""
            if user_limit is not None:
                user_params.append(user_limit)
                user_limit_clause = f"LIMIT ${len(user_params)}"

            by_user_rows = await conn.fetch(
                f"""
                SELECT
                    d.user_identifier,
                    COALESCE(s.display_name, d.user_identifier) AS display_name,
                    COALESCE(s.team_name, d.team_name) AS team_name,
                    COALESCE(SUM(d.request_count), 0)::bigint AS requests,
                    {_daily_cost_columns("d.")},
                    COALESCE(SUM(d.cost_usd), 0)::float AS cost_usd,
                    COALESCE(SUM(d.input_tokens), 0)::bigint AS input_tokens,
                    COALESCE(SUM(d.output_tokens), 0)::bigint AS output_tokens,
                    COALESCE(SUM(d.cache_read_tokens), 0)::bigint AS cache_read_tokens,
                    COALESCE(SUM(d.cache_creation_tokens), 0)::bigint AS cache_creation_tokens
                FROM daily_user_stats d
                LEFT JOIN seats s
                    ON s.org_id = d.org_id AND s.user_identifier = d.user_identifier
                WHERE d.org_id = $1 AND d.day >= $2 {until_d_clause} AND d.model <> ''
                    {team_join_clause} {agent_d_clause}
                GROUP BY d.user_identifier, COALESCE(s.display_name, d.user_identifier), COALESCE(s.team_name, d.team_name)
                ORDER BY cost_usd DESC
                {user_limit_clause}
                """,
                *user_params,
            )

        total_tokens = (
            totals["input_tokens"]
            + totals["output_tokens"]
            + totals["cache_read_tokens"]
            + totals["cache_creation_tokens"]
        )

        result: dict[str, Any] = {
            "summary": {
                "total_cost_usd": round(totals["total_cost_usd"], 6),
                "cost_coverage": cost_coverage(totals),
                "total_requests": totals["total_requests"],
                "total_tokens": total_tokens,
                "input_tokens": totals["input_tokens"],
                "output_tokens": totals["output_tokens"],
                "cache_read_tokens": totals["cache_read_tokens"],
                "cache_creation_tokens": totals["cache_creation_tokens"],
            },
            "daily": [
                {
                    "day": r["day"].isoformat(),
                    "cost_usd": round(r["cost_usd"], 6),
                    "cost_coverage": cost_coverage(r),
                    "input_tokens": r["input_tokens"],
                    "output_tokens": r["output_tokens"],
                    "cache_read_tokens": r["cache_read_tokens"],
                    "cache_creation_tokens": r["cache_creation_tokens"],
                }
                for r in daily_rows
            ],
            "by_model": [
                {
                    "model": r["model"],
                    "requests": r["requests"],
                    "cost_usd": round(r["cost_usd"], 6),
                    "cost_coverage": cost_coverage(r),
                    "total_tokens": (
                        r["input_tokens"]
                        + r["output_tokens"]
                        + r["cache_read_tokens"]
                        + r["cache_creation_tokens"]
                    ),
                }
                for r in by_model_rows
            ],
            "by_team": [
                {
                    "team_name": r["team_name"],
                    "active_users": r["active_users"],
                    "cost_usd": round(r["cost_usd"], 6),
                    "cost_coverage": cost_coverage(r),
                    "total_tokens": r["total_tokens"],
                }
                for r in by_team_rows
            ],
            "top_users": [
                {
                    "user_identifier": r["user_identifier"],
                    "display_name": r["display_name"],
                    "team_name": r["team_name"],
                    "requests": r["requests"],
                    "cost_usd": round(r["cost_usd"], 6),
                    "cost_coverage": cost_coverage(r),
                    "input_tokens": r["input_tokens"],
                    "output_tokens": r["output_tokens"],
                    "cache_read_tokens": r["cache_read_tokens"],
                    "cache_creation_tokens": r["cache_creation_tokens"],
                }
                for r in by_user_rows
            ],
        }
        result["insights"] = compute_spend_insights(result, days=span_days)
        return result

    async def get_cache_efficiency(
        self,
        org_id: UUID,
        days: int = 30,
        team: str | list[str] | None = None,
        agent: str | list[str] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        user_limit: int | None = 50,
    ) -> dict[str, Any]:
        since_day, until_day, _since_ts, _until_ts, span_days = _resolve_date_window(
            days, start_date, end_date
        )
        team_vals = _normalize_filter_values(team)
        agent_vals = _normalize_filter_values(agent)
        params: list[Any] = [org_id, since_day]
        team_join_clause = _sql_in_clause("COALESCE(s.team_name, d.team_name)", team_vals, params)
        agent_clause = _sql_in_clause("d.agent_type", agent_vals, params)
        until_clause = ""
        if until_day is not None:
            params.append(until_day)
            until_clause = f"AND d.day <= ${len(params)}"

        async with tenant_connection(self.pool, org_id) as conn:
            # Estimate the value of cache reads using the matching catalog rate:
            # cache_read_tokens * (input_per_1m - cache_read_per_1m) / 1e6
            summary_row = await conn.fetchrow(
                f"""
                SELECT
                    (SELECT app_settings FROM organizations WHERE id = $1) AS app_settings,
                    COALESCE(SUM(d.input_tokens), 0)::bigint AS input_tokens,
                    COALESCE(SUM(d.cache_creation_tokens), 0)::bigint AS cache_creation_tokens,
                    COALESCE(SUM(d.cache_read_tokens), 0)::bigint AS cache_read_tokens,
                    COALESCE(SUM(d.cache_read_tokens) FILTER (WHERE mp.input_per_1m IS NOT NULL), 0)::bigint AS priced_cache_reads,
                    COALESCE(SUM(
                        d.cache_read_tokens * (mp.input_per_1m - mp.cache_read_per_1m) / 1000000.0
                    ), 0)::float AS estimated_savings_usd
                FROM daily_user_stats d
                LEFT JOIN seats s
                    ON s.org_id = d.org_id AND s.user_identifier = d.user_identifier
                LEFT JOIN LATERAL (
                    SELECT input_per_1m, cache_read_per_1m
                    FROM model_pricing
                    WHERE lower(d.model) LIKE lower(model_pattern)
                    ORDER BY length(replace(model_pattern, '%', '')) DESC, model_pattern
                    LIMIT 1
                ) mp ON TRUE
                WHERE d.org_id = $1 AND d.day >= $2 {until_clause} AND d.model <> '' {team_join_clause} {agent_clause}
                """,
                *params,
            )

            daily_rows = await conn.fetch(
                f"""
                SELECT
                    d.day,
                    COALESCE(SUM(d.input_tokens), 0)::bigint AS input_tokens,
                    COALESCE(SUM(d.cache_creation_tokens), 0)::bigint AS cache_creation_tokens,
                    COALESCE(SUM(d.cache_read_tokens), 0)::bigint AS cache_read_tokens
                FROM daily_user_stats d
                LEFT JOIN seats s
                    ON s.org_id = d.org_id AND s.user_identifier = d.user_identifier
                WHERE d.org_id = $1 AND d.day >= $2 {until_clause} AND d.model <> '' {team_join_clause} {agent_clause}
                GROUP BY d.day
                ORDER BY d.day ASC
                """,
                *params,
            )

            user_params = list(params)
            user_limit_clause = ""
            if user_limit is not None:
                user_params.append(user_limit)
                user_limit_clause = f"LIMIT ${len(user_params)}"

            by_user_rows = await conn.fetch(
                f"""
                SELECT
                    d.user_identifier,
                    COALESCE(s.display_name, d.user_identifier) AS display_name,
                    COALESCE(s.team_name, d.team_name) AS team_name,
                    COALESCE(SUM(d.input_tokens), 0)::bigint AS input_tokens,
                    COALESCE(SUM(d.cache_creation_tokens), 0)::bigint AS cache_creation_tokens,
                    COALESCE(SUM(d.cache_read_tokens), 0)::bigint AS cache_read_tokens,
                    COALESCE(SUM(d.cache_read_tokens) FILTER (WHERE mp.input_per_1m IS NOT NULL), 0)::bigint AS priced_cache_reads,
                    COALESCE(SUM(
                        d.cache_read_tokens * (mp.input_per_1m - mp.cache_read_per_1m) / 1000000.0
                    ), 0)::float AS estimated_savings_usd
                FROM daily_user_stats d
                LEFT JOIN seats s
                    ON s.org_id = d.org_id AND s.user_identifier = d.user_identifier
                LEFT JOIN LATERAL (
                    SELECT input_per_1m, cache_read_per_1m
                    FROM model_pricing
                    WHERE lower(d.model) LIKE lower(model_pattern)
                    ORDER BY length(replace(model_pattern, '%', '')) DESC, model_pattern
                    LIMIT 1
                ) mp ON TRUE
                WHERE d.org_id = $1 AND d.day >= $2 {until_clause} AND d.model <> ''
                    {team_join_clause} {agent_clause}
                GROUP BY d.user_identifier, COALESCE(s.display_name, d.user_identifier), COALESCE(s.team_name, d.team_name)
                HAVING SUM(d.input_tokens + d.cache_creation_tokens + d.cache_read_tokens) > 0
                ORDER BY (SUM(d.cache_read_tokens)::float / NULLIF(SUM(d.input_tokens + d.cache_creation_tokens + d.cache_read_tokens), 0)) ASC
                {user_limit_clause}
                """,
                *user_params,
            )

        def _hit_ratio(inp: int, cc: int, cr: int) -> float:
            denom = inp + cc + cr
            return round((cr / denom) * 100.0, 1) if denom > 0 else 0.0

        org_ratio = _hit_ratio(
            summary_row["input_tokens"],
            summary_row["cache_creation_tokens"],
            summary_row["cache_read_tokens"],
        )

        result: dict[str, Any] = {
            "summary": {
                "cache_hit_ratio_pct": org_ratio,
                "estimated_savings_usd": round(summary_row["estimated_savings_usd"], 6),
                "cache_read_tokens": summary_row["cache_read_tokens"],
                "priced_cache_reads": summary_row.get("priced_cache_reads", summary_row["cache_read_tokens"]),
                "cache_creation_tokens": summary_row["cache_creation_tokens"],
                "uncached_input_tokens": summary_row["input_tokens"],
            },
            "daily": [
                {
                    "day": r["day"].isoformat(),
                    "cache_hit_ratio_pct": _hit_ratio(
                        r["input_tokens"], r["cache_creation_tokens"], r["cache_read_tokens"]
                    ),
                    "cache_read_tokens": r["cache_read_tokens"],
                }
                for r in daily_rows
            ],
            "by_user": [
                {
                    "user_identifier": r["user_identifier"],
                    "display_name": r["display_name"],
                    "team_name": r["team_name"],
                    "cache_hit_ratio_pct": _hit_ratio(
                        r["input_tokens"], r["cache_creation_tokens"], r["cache_read_tokens"]
                    ),
                    "estimated_savings_usd": round(r["estimated_savings_usd"], 6),
                    "cache_read_tokens": r["cache_read_tokens"],
                    "priced_cache_reads": r.get("priced_cache_reads", r["cache_read_tokens"]),
                    "total_prompt_tokens": (
                        r["input_tokens"] + r["cache_creation_tokens"] + r["cache_read_tokens"]
                    ),
                }
                for r in by_user_rows
            ],
        }
        result["insights"] = compute_cache_insights(
            result,
            days=span_days,
            target_ratio=normalize_app_settings(summary_row.get("app_settings"))["cache_hit_target_pct"],
        )
        return result

    async def get_weekly_adoption(
        self,
        org_id: UUID,
        weeks: int = 8,
        team: str | list[str] | None = None,
        agent: str | list[str] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        days: int | None = None,
        interval: AdoptionInterval = "week",
    ) -> dict[str, Any]:
        since_day, until_day, since_ts, until_ts, _span = _resolve_date_window(
            days if days is not None else weeks * 7, start_date, end_date
        )
        team_vals = _normalize_filter_values(team)
        agent_vals = _normalize_filter_values(agent)
        params_day: list[Any] = [org_id, since_day]
        params_ts: list[Any] = [org_id, since_ts]
        team_e_clause = ""
        team_d_clause = ""
        if team_vals:
            tv = team_vals[0] if len(team_vals) == 1 else team_vals
            params_day.append(tv)
            params_ts.append(tv)
            team_idx = len(params_ts)
            team_e_clause = _sql_in_expr("COALESCE(s.team_name, e.team_name)", team_vals, team_idx)
            team_d_clause = _sql_in_expr("COALESCE(s.team_name, d.team_name)", team_vals, team_idx)
        agent_e_clause = ""
        agent_d_clause = ""
        if agent_vals:
            av = agent_vals[0] if len(agent_vals) == 1 else agent_vals
            params_day.append(av)
            params_ts.append(av)
            agent_idx = len(params_ts)
            agent_e_clause = _sql_in_expr("e.agent_type", agent_vals, agent_idx)
            agent_d_clause = _sql_in_expr("d.agent_type", agent_vals, agent_idx)
        until_e_clause = ""
        until_d_clause = ""
        until_wt_clause = ""
        if until_day is not None and until_ts is not None:
            params_day.append(until_day)
            params_ts.append(until_ts)
            u_idx = len(params_ts)
            until_e_clause = f"AND e.occurred_at < ${u_idx}"
            until_d_clause = f"AND d.day <= ${u_idx}"
            until_wt_clause = f"AND d.day < (${u_idx}::timestamptz AT TIME ZONE 'UTC')::date"

        # SQL expressions are selected from trusted literals, independent of query input text.
        event_day = "e.occurred_at AT TIME ZONE 'UTC'"
        event_period, rollup_period = {
            "day": (f"({event_day})::date", "d.day"),
            "week": (_week_start(event_day), _week_start("d.day")),
            "month": (
                f"date_trunc('month', {event_day})::date",
                "date_trunc('month', d.day::timestamp)::date",
            ),
        }[interval]
        async with tenant_connection(self.pool, org_id) as conn:
            # Weekly active users + distinct sessions from api_events (guaranteed zero double-counting)
            period_rows = await conn.fetch(
                f"""
                WITH period_api AS (
                    SELECT
                        {event_period} AS period_start,
                        COUNT(DISTINCT e.user_identifier)::int AS wau,
                        COUNT(DISTINCT NULLIF(NULLIF(e.session_id, ''), 'unknown'))::int AS distinct_sessions,
                        COUNT(*) FILTER (WHERE e.event_type = 'api_request')::int AS requests,
                        COUNT(*) FILTER (WHERE e.event_type = 'api_error')::int AS errors
                    FROM api_events e
                    LEFT JOIN seats s
                        ON s.org_id = e.org_id AND s.user_identifier = e.user_identifier
                    WHERE e.org_id = $1 AND e.occurred_at >= $2 {until_e_clause} {team_e_clause} {agent_e_clause}
                    GROUP BY 1
                ),
                period_time AS (
                    SELECT
                        {rollup_period} AS period_start,
                        COALESCE(SUM(d.active_time_seconds), 0)::float AS active_seconds,
                        COALESCE(SUM(d.session_count), 0)::int AS metric_sessions
                    FROM daily_user_stats d
                    LEFT JOIN seats s
                        ON s.org_id = d.org_id AND s.user_identifier = d.user_identifier
                    WHERE d.org_id = $1 AND d.day >= ($2::timestamptz AT TIME ZONE 'UTC')::date {until_wt_clause} {team_d_clause} {agent_d_clause}
                    GROUP BY 1
                )
                SELECT
                    COALESCE(a.period_start, t.period_start) AS period_start,
                    COALESCE(a.wau, 0)::int AS wau,
                    GREATEST(COALESCE(a.distinct_sessions, 0), COALESCE(t.metric_sessions, 0))::int AS sessions,
                    COALESCE(a.requests, 0)::int AS requests,
                    COALESCE(a.errors, 0)::int AS errors,
                    COALESCE(t.active_seconds, 0)::float AS active_seconds
                FROM period_api a
                FULL OUTER JOIN period_time t ON a.period_start = t.period_start
                ORDER BY period_start ASC
                """,
                *params_ts,
            )

            surface_rows = await conn.fetch(
                f"""
                SELECT
                    d.client_surface,
                    COUNT(DISTINCT d.user_identifier)::int AS users,
                    COALESCE(SUM(d.request_count), 0)::bigint AS requests
                FROM daily_user_stats d
                LEFT JOIN seats s
                    ON s.org_id = d.org_id AND s.user_identifier = d.user_identifier
                WHERE d.org_id = $1 AND d.day >= $2 {until_d_clause} AND d.model <> '' {team_d_clause} {agent_d_clause}
                GROUP BY d.client_surface
                ORDER BY requests DESC
                """,
                *params_day,
            )

            tool_rows = await conn.fetch(
                f"""
                SELECT
                    e.tool_name,
                    COUNT(*)::int AS calls,
                    SUM(COUNT(*)) OVER () AS total_tool_calls,
                    COUNT(*) FILTER (WHERE e.decision = 'accept')::int AS accepted,
                    COUNT(*) FILTER (WHERE e.decision = 'reject')::int AS rejected,
                    COUNT(*) FILTER (WHERE e.success IS TRUE)::int AS succeeded,
                    COALESCE(AVG(e.duration_ms), 0)::float AS avg_duration_ms
                FROM tool_events e
                LEFT JOIN seats s
                    ON s.org_id = e.org_id AND s.user_identifier = e.user_identifier
                WHERE e.org_id = $1 AND e.occurred_at >= $2 {until_e_clause} {team_e_clause} {agent_e_clause}
                GROUP BY e.tool_name
                ORDER BY calls DESC
                LIMIT 15
                """,
                *params_ts,
            )

            error_rows = await conn.fetch(
                f"""
                SELECT
                    COALESCE(e.error_type, 'unknown') AS error_type,
                    COUNT(*)::int AS count
                FROM api_events e
                LEFT JOIN seats s
                    ON s.org_id = e.org_id AND s.user_identifier = e.user_identifier
                WHERE e.org_id = $1 AND e.occurred_at >= $2 {until_e_clause} AND e.event_type = 'api_error' {team_e_clause} {agent_e_clause}
                GROUP BY 1
                ORDER BY count DESC
                """,
                *params_ts,
            )

        periods = []
        # The current UTC day is in progress even if it is the end of a report week.
        completed_through = min(until_day, datetime.now(UTC).date() - timedelta(days=1))
        for r in period_rows:
            total_calls = r["requests"] + r["errors"]
            err_rate = round((r["errors"] / total_calls) * 100.0, 2) if total_calls > 0 else 0.0
            sessions_per_user = round(r["sessions"] / r["wau"], 1) if r["wau"] > 0 else 0.0
            period_start = r["period_start"]
            if interval == "month":
                try:
                    last_day = period_start.replace(day=28) + timedelta(days=4)
                    last_day = last_day.replace(day=1) - timedelta(days=1)
                except OverflowError:
                    last_day = date.max
            else:
                last_day = _safe_date_add(
                    period_start, timedelta(days=6 if interval == "week" else 0)
                )
            periods.append(
                {
                    "period_start": period_start.isoformat(),
                    "is_complete": period_start >= since_day and last_day <= completed_through,
                    "active_users": r["wau"],
                    "sessions": r["sessions"],
                    "sessions_per_user": sessions_per_user,
                    "active_hours": round(r["active_seconds"] / 3600.0, 1),
                    "requests": r["requests"],
                    "errors": r["errors"],
                    "error_rate_pct": err_rate,
                }
            )

        result: dict[str, Any] = {
            "total_tool_calls": int(tool_rows[0]["total_tool_calls"]) if tool_rows else 0,
            "surfaces": [
                {
                    "surface": r["client_surface"],
                    "users": r["users"],
                    "requests": r["requests"],
                }
                for r in surface_rows
            ],
            "top_tools": [
                {
                    "tool_name": r["tool_name"],
                    "calls": r["calls"],
                    "accepted": r["accepted"],
                    "rejected": r["rejected"],
                    "accept_rate_pct": (
                        round((r["accepted"] / (r["accepted"] + r["rejected"])) * 100.0, 1)
                        if (r["accepted"] + r["rejected"]) > 0
                        else None
                    ),
                    "avg_duration_ms": round(r["avg_duration_ms"], 0),
                }
                for r in tool_rows
            ],
            "errors": [
                {"error_type": r["error_type"], "count": r["count"]}
                for r in error_rows
            ],
        }
        if interval == "week":
            # Preserve the historical response shape for weekly API consumers.
            result["weekly"] = [
                {"week_start": row["period_start"], "wau": row["active_users"], **{
                    key: value for key, value in row.items()
                    if key not in {"period_start", "active_users"}
                }}
                for row in periods
            ]
            result["insights"] = compute_adoption_insights(result)
        else:
            result["periods"] = periods
        return result

    async def get_user_detail(
        self,
        org_id: UUID,
        user_identifier: str,
        days: int = 30,
        dormant_days: int = 14,
        agent: str | list[str] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> dict[str, Any] | None:
        now = datetime.now(UTC)
        since_day, until_day, since_ts, until_ts, span_days = _resolve_date_window(
            days, start_date, end_date
        )
        prev_since_day = _safe_date_sub(since_day, timedelta(days=span_days))
        prev_since_ts = datetime.combine(prev_since_day, datetime.min.time(), tzinfo=UTC)
        cutoff_dormant = now - timedelta(days=dormant_days)
        weeks = max(8, math.ceil(span_days / 7))
        try:
            weekly_since_ts = until_ts - timedelta(weeks=weeks)
        except OverflowError:
            weekly_since_ts = datetime.min.replace(tzinfo=UTC)

        agent_vals = _normalize_filter_values(agent)
        agent_extra: list[Any] = (
            [agent_vals[0] if len(agent_vals) == 1 else agent_vals] if agent_vals else []
        )
        agent_4 = _sql_in_expr("agent_type", agent_vals, 4)
        agent_d_4 = _sql_in_expr("d.agent_type", agent_vals, 4)
        agent_5 = _sql_in_expr("agent_type", agent_vals, 5)
        until_day_extra: list[Any] = [until_day] if until_day is not None else []
        until_ts_extra: list[Any] = [until_ts] if until_ts is not None else []
        ud_4 = f"AND day <= ${4 + len(agent_extra)}" if until_day is not None else ""
        ud_d_4 = f"AND d.day <= ${4 + len(agent_extra)}" if until_day is not None else ""
        ut_4 = f"AND occurred_at < ${4 + len(agent_extra)}" if until_ts is not None else ""
        ut_5 = f"AND occurred_at < ${5 + len(agent_extra)}" if until_ts is not None else ""

        async with tenant_connection(self.pool, org_id) as conn:
            seat_row = await conn.fetchrow(
                """
                SELECT
                    user_identifier,
                    COALESCE(display_name, user_identifier) AS display_name,
                    team_name,
                    is_licensed,
                    monthly_seat_cost::float AS monthly_seat_cost,
                    first_seen_at,
                    last_seen_at,
                    (last_seen_at IS NULL OR last_seen_at < $3) AS is_dormant
                FROM seats
                WHERE org_id = $1 AND user_identifier = $2
                """,
                org_id,
                user_identifier,
                cutoff_dormant,
            )

            if seat_row is None:
                fallback = await conn.fetchrow(
                    """
                    SELECT
                        user_identifier,
                        team_name,
                        MIN(day) AS first_day,
                        MAX(day) AS last_day
                    FROM daily_user_stats
                    WHERE org_id = $1 AND user_identifier = $2
                    GROUP BY user_identifier, team_name
                    LIMIT 1
                    """,
                    org_id,
                    user_identifier,
                )
                if fallback is None:
                    return None
                first_seen = (
                    datetime.combine(fallback["first_day"], datetime.min.time(), tzinfo=UTC)
                    if fallback["first_day"]
                    else None
                )
                last_seen = (
                    datetime.combine(fallback["last_day"], datetime.min.time(), tzinfo=UTC)
                    if fallback["last_day"]
                    else None
                )
                profile = {
                    "user_identifier": fallback["user_identifier"],
                    "display_name": fallback["user_identifier"],
                    "team_name": fallback["team_name"] or "Unassigned",
                    "is_licensed": False,
                    "monthly_seat_cost": 0.0,
                    "first_seen_at": first_seen.isoformat() if first_seen else None,
                    "last_seen_at": last_seen.isoformat() if last_seen else None,
                    "status": "dormant" if (last_seen is None or last_seen < cutoff_dormant) else "active",
                }
            else:
                profile = {
                    "user_identifier": seat_row["user_identifier"],
                    "display_name": seat_row["display_name"],
                    "team_name": seat_row["team_name"],
                    "is_licensed": seat_row["is_licensed"],
                    "monthly_seat_cost": round(seat_row["monthly_seat_cost"], 2),
                    "first_seen_at": (
                        seat_row["first_seen_at"].isoformat() if seat_row["first_seen_at"] else None
                    ),
                    "last_seen_at": (
                        seat_row["last_seen_at"].isoformat() if seat_row["last_seen_at"] else None
                    ),
                    "status": "dormant" if seat_row["is_dormant"] else "active",
                }

            # Current and previous period rollups from daily_user_stats
            curr_stats = await conn.fetchrow(
                f"""
                SELECT
                    {_daily_cost_columns("d.")},
                    COALESCE(SUM(d.cost_usd), 0)::float AS total_cost_usd,
                    COALESCE(SUM(d.request_count), 0)::bigint AS total_requests,
                    COALESCE(SUM(d.error_count), 0)::bigint AS errors,
                    COALESCE(SUM(d.input_tokens), 0)::bigint AS input_tokens,
                    COALESCE(SUM(d.output_tokens), 0)::bigint AS output_tokens,
                    COALESCE(SUM(d.cache_read_tokens), 0)::bigint AS cache_read_tokens,
                    COALESCE(SUM(d.cache_creation_tokens), 0)::bigint AS cache_creation_tokens,
                    COALESCE(SUM(d.active_time_seconds), 0)::float AS active_time_seconds,
                    COALESCE(SUM(d.tool_calls), 0)::bigint AS tool_calls,
                    COALESCE(SUM(d.cache_read_tokens) FILTER (WHERE d.model <> '' AND mp.input_per_1m IS NOT NULL), 0)::bigint AS priced_cache_reads,
                    COALESCE(SUM(
                        CASE WHEN d.model <> '' THEN
                            d.cache_read_tokens * (mp.input_per_1m - mp.cache_read_per_1m) / 1000000.0
                        ELSE 0 END
                    ), 0)::float AS estimated_savings_usd
                FROM daily_user_stats d
                LEFT JOIN LATERAL (
                    SELECT input_per_1m, cache_read_per_1m
                    FROM model_pricing
                    WHERE lower(d.model) LIKE lower(model_pattern)
                    ORDER BY length(replace(model_pattern, '%', '')) DESC, model_pattern
                    LIMIT 1
                ) mp ON TRUE
                WHERE d.org_id = $1 AND d.user_identifier = $2 AND d.day >= $3 {agent_d_4} {ud_d_4}
                """,
                org_id,
                user_identifier,
                since_day,
                *agent_extra,
                *until_day_extra,
            )

            prev_stats = await conn.fetchrow(
                f"""
                SELECT
                    {_daily_cost_columns()},
                    COALESCE(SUM(cost_usd), 0)::float AS total_cost_usd,
                    COALESCE(SUM(request_count), 0)::bigint AS total_requests,
                    COALESCE(SUM(input_tokens), 0)::bigint AS input_tokens,
                    COALESCE(SUM(cache_read_tokens), 0)::bigint AS cache_read_tokens,
                    COALESCE(SUM(cache_creation_tokens), 0)::bigint AS cache_creation_tokens,
                    COALESCE(SUM(active_time_seconds), 0)::float AS active_time_seconds
                FROM daily_user_stats
                WHERE org_id = $1 AND user_identifier = $2 AND day >= $3 AND day < $4 {agent_5}
                """,
                org_id,
                user_identifier,
                prev_since_day,
                since_day,
                *agent_extra,
            )

            api_summary = await conn.fetchrow(
                f"""
                SELECT
                    COUNT(DISTINCT NULLIF(NULLIF(session_id, ''), 'unknown')) FILTER (WHERE occurred_at >= $3)::int AS curr_sessions,
                    COUNT(DISTINCT NULLIF(NULLIF(session_id, ''), 'unknown')) FILTER (WHERE occurred_at >= $4 AND occurred_at < $3)::int AS prev_sessions,
                    COALESCE(AVG(duration_ms) FILTER (WHERE occurred_at >= $3 AND event_type = 'api_request' AND duration_ms > 0), 0)::float AS avg_latency_ms
                FROM api_events
                WHERE org_id = $1 AND user_identifier = $2 AND occurred_at >= $4 {agent_5} {ut_5}
                """,
                org_id,
                user_identifier,
                since_ts,
                prev_since_ts,
                *agent_extra,
                *until_ts_extra,
            )

            daily_rows = await conn.fetch(
                f"""
                WITH daily_rollup AS (
                    SELECT
                        day,
                        {_daily_cost_columns()},
                    COALESCE(SUM(cost_usd), 0)::float AS cost_usd,
                        COALESCE(SUM(request_count), 0)::bigint AS requests,
                        COALESCE(SUM(error_count), 0)::bigint AS errors,
                        COALESCE(SUM(input_tokens), 0)::bigint AS input_tokens,
                        COALESCE(SUM(output_tokens), 0)::bigint AS output_tokens,
                        COALESCE(SUM(cache_read_tokens), 0)::bigint AS cache_read_tokens,
                        COALESCE(SUM(cache_creation_tokens), 0)::bigint AS cache_creation_tokens,
                        COALESCE(SUM(active_time_seconds), 0)::float AS active_time_seconds,
                        COALESCE(SUM(session_count), 0)::int AS metric_sessions
                    FROM daily_user_stats
                    WHERE org_id = $1 AND user_identifier = $2 AND day >= $3 {agent_4} {ud_4}
                    GROUP BY day
                ),
                daily_sessions AS (
                    SELECT
                        (occurred_at AT TIME ZONE 'UTC')::date AS day,
                        COUNT(DISTINCT NULLIF(NULLIF(session_id, ''), 'unknown'))::int AS distinct_sessions
                    FROM api_events
                    WHERE org_id = $1 AND user_identifier = $2 AND occurred_at >= ($3::date::timestamp AT TIME ZONE 'UTC') {agent_4} {f"AND occurred_at < ((${4 + len(agent_extra)}::date + 1)::timestamp AT TIME ZONE 'UTC')" if until_day is not None else ""}
                    GROUP BY 1
                )
                SELECT
                    COALESCE(r.day, s.day) AS day,
                    COALESCE(r.cost_usd, 0)::float AS cost_usd,
                    r.cost_requests, r.reported_cost_count, r.estimated_cost_count,
                    r.historical_cost_count,
                    COALESCE(r.requests, 0)::bigint AS requests,
                    COALESCE(r.errors, 0)::bigint AS errors,
                    COALESCE(r.input_tokens, 0)::bigint AS input_tokens,
                    COALESCE(r.output_tokens, 0)::bigint AS output_tokens,
                    COALESCE(r.cache_read_tokens, 0)::bigint AS cache_read_tokens,
                    COALESCE(r.cache_creation_tokens, 0)::bigint AS cache_creation_tokens,
                    COALESCE(r.active_time_seconds, 0)::float AS active_time_seconds,
                    GREATEST(COALESCE(s.distinct_sessions, 0), COALESCE(r.metric_sessions, 0))::int AS sessions
                FROM daily_rollup r
                FULL OUTER JOIN daily_sessions s ON r.day = s.day
                ORDER BY day ASC
                """,
                org_id,
                user_identifier,
                since_day,
                *agent_extra,
                *until_day_extra,
            )

            weekly_rows = await conn.fetch(
                f"""
                WITH weekly_api AS (
                    SELECT
                        {_week_start("occurred_at AT TIME ZONE 'UTC'")} AS week_start,
                        COUNT(DISTINCT NULLIF(NULLIF(session_id, ''), 'unknown'))::int AS distinct_sessions,
                        COUNT(*) FILTER (WHERE event_type = 'api_request')::int AS requests,
                        COUNT(*) FILTER (WHERE event_type = 'api_error')::int AS errors
                    FROM api_events
                    WHERE org_id = $1 AND user_identifier = $2 AND occurred_at >= $3 {agent_4} {ut_4}
                    GROUP BY 1
                ),
                weekly_rollup AS (
                    SELECT
                        {_week_start("day")} AS week_start,
                        {_daily_cost_columns()},
                    COALESCE(SUM(cost_usd), 0)::float AS cost_usd,
                        COALESCE(SUM(active_time_seconds), 0)::float AS active_seconds,
                        COALESCE(SUM(session_count), 0)::int AS metric_sessions
                    FROM daily_user_stats
                    WHERE org_id = $1 AND user_identifier = $2 AND day >= ($3::timestamptz AT TIME ZONE 'UTC')::date {agent_4}
                       {f"AND day < (${4 + len(agent_extra)}::timestamptz AT TIME ZONE 'UTC')::date" if until_ts is not None else ""}
                    GROUP BY 1
                )
                SELECT
                    COALESCE(a.week_start, r.week_start) AS week_start,
                    GREATEST(COALESCE(a.distinct_sessions, 0), COALESCE(r.metric_sessions, 0))::int AS sessions,
                    COALESCE(a.requests, 0)::int AS requests,
                    COALESCE(a.errors, 0)::int AS errors,
                    COALESCE(r.cost_usd, 0)::float AS cost_usd,
                    COALESCE(r.cost_requests, a.requests) AS cost_requests,
                    r.reported_cost_count, r.estimated_cost_count,
                    r.historical_cost_count,
                    COALESCE(r.active_seconds, 0)::float AS active_seconds
                FROM weekly_api a
                FULL OUTER JOIN weekly_rollup r ON a.week_start = r.week_start
                ORDER BY week_start ASC
                """,
                org_id,
                user_identifier,
                weekly_since_ts,
                *agent_extra,
                *until_ts_extra,
            )

            by_model_rows = await conn.fetch(
                f"""
                SELECT
                    model,
                    COALESCE(SUM(request_count), 0)::bigint AS requests,
                    {_daily_cost_columns()},
                    COALESCE(SUM(cost_usd), 0)::float AS cost_usd,
                    COALESCE(SUM(input_tokens + output_tokens + cache_read_tokens + cache_creation_tokens), 0)::bigint AS total_tokens
                FROM daily_user_stats
                WHERE org_id = $1 AND user_identifier = $2 AND day >= $3 AND model <> '' {agent_4} {ud_4}
                GROUP BY model
                ORDER BY cost_usd DESC
                """,
                org_id,
                user_identifier,
                since_day,
                *agent_extra,
                *until_day_extra,
            )

            surface_rows = await conn.fetch(
                f"""
                SELECT
                    client_surface,
                    COALESCE(SUM(request_count), 0)::bigint AS requests,
                    {_daily_cost_columns()},
                    COALESCE(SUM(cost_usd), 0)::float AS cost_usd
                FROM daily_user_stats
                WHERE org_id = $1 AND user_identifier = $2 AND day >= $3 AND model <> '' {agent_4} {ud_4}
                GROUP BY client_surface
                ORDER BY requests DESC
                """,
                org_id,
                user_identifier,
                since_day,
                *agent_extra,
                *until_day_extra,
            )

            tool_rows = await conn.fetch(
                f"""
                SELECT
                    tool_name,
                    COUNT(*)::int AS calls,
                    COUNT(*) FILTER (WHERE decision = 'accept')::int AS accepted,
                    COUNT(*) FILTER (WHERE decision = 'reject')::int AS rejected,
                    COALESCE(AVG(duration_ms), 0)::float AS avg_duration_ms
                FROM tool_events
                WHERE org_id = $1 AND user_identifier = $2 AND occurred_at >= $3 {agent_4} {ut_4}
                GROUP BY tool_name
                ORDER BY calls DESC
                LIMIT 15
                """,
                org_id,
                user_identifier,
                since_ts,
                *agent_extra,
                *until_ts_extra,
            )

            error_rows = await conn.fetch(
                f"""
                SELECT
                    COALESCE(error_type, 'unknown') AS error_type,
                    COUNT(*)::int AS count
                FROM api_events
                WHERE org_id = $1 AND user_identifier = $2 AND occurred_at >= $3 AND event_type = 'api_error' {agent_4} {ut_4}
                GROUP BY 1
                ORDER BY count DESC
                """,
                org_id,
                user_identifier,
                since_ts,
                *agent_extra,
                *until_ts_extra,
            )

        def _hit_ratio(inp: int, cc: int, cr: int) -> float:
            denom = inp + cc + cr
            return round((cr / denom) * 100.0, 1) if denom > 0 else 0.0

        def _pct_change(curr: float, prev: float) -> float | None:
            if prev <= 0:
                return None
            return round(((curr - prev) / prev) * 100.0, 1)

        curr_cost = curr_stats["total_cost_usd"]
        prev_cost = prev_stats["total_cost_usd"]
        curr_reqs = curr_stats["total_requests"]
        prev_reqs = prev_stats["total_requests"]
        curr_sessions = api_summary["curr_sessions"]
        prev_sessions = api_summary["prev_sessions"]
        curr_hours = round(curr_stats["active_time_seconds"] / 3600.0, 2)
        prev_hours = round(prev_stats["active_time_seconds"] / 3600.0, 2)

        curr_hit = _hit_ratio(
            curr_stats["input_tokens"],
            curr_stats["cache_creation_tokens"],
            curr_stats["cache_read_tokens"],
        )
        prev_prompt = (
            prev_stats["input_tokens"]
            + prev_stats["cache_creation_tokens"]
            + prev_stats["cache_read_tokens"]
        )
        prev_hit = (
            _hit_ratio(
                prev_stats["input_tokens"],
                prev_stats["cache_creation_tokens"],
                prev_stats["cache_read_tokens"],
            )
            if prev_prompt > 0
            else None
        )

        total_tokens = (
            curr_stats["input_tokens"]
            + curr_stats["output_tokens"]
            + curr_stats["cache_read_tokens"]
            + curr_stats["cache_creation_tokens"]
        )
        total_calls = curr_reqs + curr_stats["errors"]
        error_rate_pct = round((curr_stats["errors"] / total_calls) * 100.0, 2) if total_calls > 0 else 0.0

        return {
            "profile": profile,
            "days": span_days,
            "summary": {
                "total_cost_usd": round(curr_cost, 6),
                "cost_coverage": cost_coverage(curr_stats),
                "prev_cost_usd": round(prev_cost, 6),
                "cost_change_pct": (
                    _pct_change(curr_cost, prev_cost)
                    if not (cost_coverage(curr_stats)["unavailable"] or cost_coverage(prev_stats)["unavailable"])
                    else None
                ),
                "total_requests": curr_reqs,
                "prev_requests": prev_reqs,
                "requests_change_pct": _pct_change(float(curr_reqs), float(prev_reqs)),
                "sessions": curr_sessions,
                "prev_sessions": prev_sessions,
                "sessions_change_pct": _pct_change(float(curr_sessions), float(prev_sessions)),
                "active_hours": curr_hours,
                "prev_active_hours": prev_hours,
                "active_hours_change_pct": _pct_change(curr_hours, prev_hours),
                "total_tokens": total_tokens,
                "input_tokens": curr_stats["input_tokens"],
                "output_tokens": curr_stats["output_tokens"],
                "cache_read_tokens": curr_stats["cache_read_tokens"],
                "cache_creation_tokens": curr_stats["cache_creation_tokens"],
                "cache_hit_ratio_pct": curr_hit,
                "prev_cache_hit_ratio_pct": prev_hit,
                "estimated_savings_usd": round(curr_stats["estimated_savings_usd"], 6),
                "priced_cache_reads": curr_stats.get("priced_cache_reads", curr_stats["cache_read_tokens"]),
                "errors": curr_stats["errors"],
                "error_rate_pct": error_rate_pct,
                "avg_latency_ms": round(api_summary["avg_latency_ms"], 0),
                "tool_calls": curr_stats["tool_calls"],
            },
            "daily": [
                {
                    "day": r["day"].isoformat(),
                    "cost_usd": round(r["cost_usd"], 6),
                    "cost_coverage": cost_coverage(r),
                    "requests": r["requests"],
                    "sessions": r["sessions"],
                    "active_hours": round(r["active_time_seconds"] / 3600.0, 2),
                    "input_tokens": r["input_tokens"],
                    "output_tokens": r["output_tokens"],
                    "cache_read_tokens": r["cache_read_tokens"],
                    "cache_creation_tokens": r["cache_creation_tokens"],
                    "cache_hit_ratio_pct": _hit_ratio(
                        r["input_tokens"], r["cache_creation_tokens"], r["cache_read_tokens"]
                    ),
                    "errors": r["errors"],
                }
                for r in daily_rows
            ],
            "weekly": [
                {
                    "week_start": r["week_start"].isoformat(),
                    "sessions": r["sessions"],
                    "requests": r["requests"],
                    "cost_usd": round(r["cost_usd"], 6),
                    "cost_coverage": cost_coverage(r),
                    "active_hours": round(r["active_seconds"] / 3600.0, 1),
                    "errors": r["errors"],
                    "error_rate_pct": (
                        round((r["errors"] / (r["requests"] + r["errors"])) * 100.0, 2)
                        if (r["requests"] + r["errors"]) > 0
                        else 0.0
                    ),
                }
                for r in weekly_rows
            ],
            "by_model": [
                {
                    "model": r["model"],
                    "requests": r["requests"],
                    "cost_usd": round(r["cost_usd"], 6),
                    "cost_coverage": cost_coverage(r),
                    "total_tokens": r["total_tokens"],
                }
                for r in by_model_rows
            ],
            "surfaces": [
                {
                    "surface": r["client_surface"],
                    "requests": r["requests"],
                    "cost_usd": round(r["cost_usd"], 6),
                    "cost_coverage": cost_coverage(r),
                }
                for r in surface_rows
            ],
            "top_tools": [
                {
                    "tool_name": r["tool_name"],
                    "calls": r["calls"],
                    "accepted": r["accepted"],
                    "rejected": r["rejected"],
                    "accept_rate_pct": (
                        round((r["accepted"] / (r["accepted"] + r["rejected"])) * 100.0, 1)
                        if (r["accepted"] + r["rejected"]) > 0
                        else None
                    ),
                    "avg_duration_ms": round(r["avg_duration_ms"], 0),
                }
                for r in tool_rows
            ],
            "errors": [
                {"error_type": r["error_type"], "count": r["count"]}
                for r in error_rows
            ],
        }

    async def get_user_events(
        self,
        org_id: UUID,
        user_identifier: str,
        *,
        days: int = 30,
        agent: str | list[str] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        kind: str = "all",
        search: str | None = None,
        sort_by: str = "occurred_at",
        sort_dir: str = "desc",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        _since_day, _until_day, since_ts, until_ts, _span = _resolve_date_window(
            days, start_date, end_date
        )
        kind_norm = kind if kind in ("all", "api", "tool") else "all"

        sort_map = {
            "occurred_at": "occurred_at",
            "duration_ms": "duration_ms",
            "cost_usd": "cost_usd",
            "tokens": "total_tokens",
            "cache_hit_ratio_pct": "COALESCE(cache_hit_ratio_pct, -1)",
            "name": "LOWER(name)",
        }
        order_col = sort_map.get(sort_by, "occurred_at")
        order_dir = "ASC" if sort_dir.lower() == "asc" else "DESC"

        agent_vals = _normalize_filter_values(agent)
        params: list[Any] = [org_id, user_identifier, since_ts]
        agent_clause = _sql_in_clause("agent_type", agent_vals, params)
        until_clause = ""
        if until_ts is not None:
            params.append(until_ts)
            until_clause = f"AND occurred_at < ${len(params)}"

        search_clause = ""
        if search and search.strip():
            params.append(f"%{search.strip()}%")
            s_idx = len(params)
            search_clause = (
                f"WHERE name ILIKE ${s_idx} "
                f"OR session_id ILIKE ${s_idx} "
                f"OR agent_type ILIKE ${s_idx} "
                f"OR COALESCE(error_type, '') ILIKE ${s_idx} "
                f"OR COALESCE(decision, '') ILIKE ${s_idx}"
            )

        api_select = f"""
            SELECT
                'api'::text AS kind,
                occurred_at,
                session_id,
                agent_type,
                client_surface,
                model AS name,
                event_type,
                input_tokens::bigint AS input_tokens,
                output_tokens::bigint AS output_tokens,
                cache_read_tokens::bigint AS cache_read_tokens,
                cache_creation_tokens::bigint AS cache_creation_tokens,
                (input_tokens + output_tokens + cache_read_tokens + cache_creation_tokens)::bigint AS total_tokens,
                CASE
                    WHEN (input_tokens + cache_creation_tokens + cache_read_tokens) > 0
                    THEN ROUND(
                        (cache_read_tokens::numeric / (input_tokens + cache_creation_tokens + cache_read_tokens)) * 100.0,
                        1
                    )::float
                    ELSE NULL
                END AS cache_hit_ratio_pct,
                cost_usd::float AS cost_usd,
                CASE WHEN event_type = 'api_request' THEN
                    COALESCE(cost_source, CASE WHEN cost_usd > 0 THEN 'historical' ELSE 'unavailable' END)
                END AS cost_source,
                duration_ms::int AS duration_ms,
                status_code::int AS status_code,
                error_type::text AS error_type,
                NULL::text AS decision,
                NULL::boolean AS success
            FROM api_events
            WHERE org_id = $1 AND user_identifier = $2 AND occurred_at >= $3 {until_clause} {agent_clause}
        """

        tool_select = f"""
            SELECT
                'tool'::text AS kind,
                occurred_at,
                session_id,
                agent_type,
                NULL::text AS client_surface,
                tool_name AS name,
                'tool_call'::text AS event_type,
                0::bigint AS input_tokens,
                0::bigint AS output_tokens,
                0::bigint AS cache_read_tokens,
                0::bigint AS cache_creation_tokens,
                0::bigint AS total_tokens,
                NULL::float AS cache_hit_ratio_pct,
                0.0::float AS cost_usd,
                NULL::text AS cost_source,
                duration_ms::int AS duration_ms,
                NULL::int AS status_code,
                NULL::text AS error_type,
                decision::text AS decision,
                success::boolean AS success
            FROM tool_events
            WHERE org_id = $1 AND user_identifier = $2 AND occurred_at >= $3 {until_clause} {agent_clause}
        """

        if kind_norm == "api":
            union_sql = api_select
        elif kind_norm == "tool":
            union_sql = tool_select
        else:
            union_sql = f"{api_select}\nUNION ALL\n{tool_select}"

        params.append(limit)
        limit_idx = len(params)
        params.append(offset)
        offset_idx = len(params)

        async with tenant_connection(self.pool, org_id) as conn:
            rows = await conn.fetch(
                f"""
                WITH combined AS (
                    {union_sql}
                ),
                filtered AS (
                    SELECT * FROM combined {search_clause}
                )
                SELECT *, COUNT(*) OVER()::int AS total_count
                FROM filtered
                ORDER BY {order_col} {order_dir}, occurred_at DESC
                LIMIT ${limit_idx} OFFSET ${offset_idx}
                """,
                *params,
            )

        total = rows[0]["total_count"] if rows else 0
        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "events": [
                {
                    "kind": r["kind"],
                    "occurred_at": r["occurred_at"].isoformat(),
                    "session_id": r["session_id"],
                    "agent_type": r["agent_type"],
                    "client_surface": r["client_surface"],
                    "name": r["name"],
                    "event_type": r["event_type"],
                    "input_tokens": r["input_tokens"],
                    "output_tokens": r["output_tokens"],
                    "cache_read_tokens": r["cache_read_tokens"],
                    "cache_creation_tokens": r["cache_creation_tokens"],
                    "total_tokens": r["total_tokens"],
                    "cache_hit_ratio_pct": r["cache_hit_ratio_pct"],
                    "cost_usd": round(r["cost_usd"], 6),
                    "cost_source": r.get("cost_source"),
                    "duration_ms": r["duration_ms"],
                    "status_code": r["status_code"],
                    "error_type": r["error_type"],
                    "decision": r["decision"],
                    "success": r["success"],
                }
                for r in rows
            ],
        }

    async def update_user_profile(
        self,
        org_id: UUID,
        user_identifier: str,
        *,
        display_name: str | None = None,
        display_name_set: bool = False,
        team_name: str | None = None,
        team_name_set: bool = False,
        monthly_seat_cost: float | None = None,
        monthly_seat_cost_set: bool = False,
        is_licensed: bool | None = None,
        is_licensed_set: bool = False,
        dormant_days: int = 14,
        actor: str | None = None,
    ) -> dict[str, Any] | None:
        cutoff_dormant = datetime.now(UTC) - timedelta(days=dormant_days)
        cleaned_display = (display_name or "").strip() or None if display_name_set else None
        cleaned_team = (team_name or "").strip() or "Unassigned" if team_name_set else None
        cleaned_cost = (
            round(max(0.0, float(monthly_seat_cost)), 2)
            if (monthly_seat_cost_set and monthly_seat_cost is not None)
            else None
        )

        created_seat = False
        async with tenant_connection(self.pool, org_id) as conn:
            row = await conn.fetchrow(
                """
                WITH prev AS (
                    SELECT
                        display_name,
                        team_name,
                        monthly_seat_cost::float AS monthly_seat_cost,
                        is_licensed
                    FROM seats
                    WHERE org_id = $1 AND user_identifier = $2
                )
                UPDATE seats s
                SET
                    display_name = CASE WHEN $3::boolean THEN $4 ELSE s.display_name END,
                    team_name = CASE WHEN $5::boolean THEN $6 ELSE s.team_name END,
                    monthly_seat_cost = CASE WHEN $7::boolean THEN $8 ELSE s.monthly_seat_cost END,
                    is_licensed = CASE WHEN $9::boolean THEN $10 ELSE s.is_licensed END
                FROM prev
                WHERE s.org_id = $1 AND s.user_identifier = $2
                RETURNING
                    s.user_identifier,
                    COALESCE(s.display_name, s.user_identifier) AS display_name,
                    s.team_name,
                    s.is_licensed,
                    s.monthly_seat_cost::float AS monthly_seat_cost,
                    s.first_seen_at,
                    s.last_seen_at,
                    (s.last_seen_at IS NULL OR s.last_seen_at < $11) AS is_dormant,
                    COALESCE(prev.display_name, s.user_identifier) AS prev_display_name,
                    prev.team_name AS prev_team_name,
                    prev.monthly_seat_cost AS prev_monthly_seat_cost,
                    prev.is_licensed AS prev_is_licensed
                """,
                org_id,
                user_identifier,
                display_name_set,
                cleaned_display,
                team_name_set,
                cleaned_team or "Unassigned",
                monthly_seat_cost_set,
                cleaned_cost if cleaned_cost is not None else 0.0,
                is_licensed_set,
                bool(is_licensed) if is_licensed is not None else True,
                cutoff_dormant,
            )

            if row is None:
                fallback = await conn.fetchrow(
                    """
                    SELECT MIN(day) AS first_day, MAX(day) AS last_day
                    FROM daily_user_stats
                    WHERE org_id = $1 AND user_identifier = $2
                    HAVING COUNT(*) > 0
                    """,
                    org_id,
                    user_identifier,
                )
                if fallback is None:
                    return None
                created_seat = True
                first_seen = (
                    datetime.combine(fallback["first_day"], datetime.min.time(), tzinfo=UTC)
                    if fallback["first_day"]
                    else None
                )
                last_seen = (
                    datetime.combine(fallback["last_day"], datetime.min.time(), tzinfo=UTC)
                    if fallback["last_day"]
                    else None
                )
                row = await conn.fetchrow(
                    """
                    INSERT INTO seats (
                        org_id, user_identifier, display_name, team_name,
                        is_licensed, monthly_seat_cost, first_seen_at, last_seen_at
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                    ON CONFLICT (org_id, user_identifier) DO UPDATE SET
                        display_name = EXCLUDED.display_name,
                        team_name = EXCLUDED.team_name,
                        is_licensed = EXCLUDED.is_licensed,
                        monthly_seat_cost = EXCLUDED.monthly_seat_cost
                    RETURNING
                        user_identifier,
                        COALESCE(display_name, user_identifier) AS display_name,
                        team_name,
                        is_licensed,
                        monthly_seat_cost::float AS monthly_seat_cost,
                        first_seen_at,
                        last_seen_at,
                        (last_seen_at IS NULL OR last_seen_at < $9) AS is_dormant
                    """,
                    org_id,
                    user_identifier,
                    cleaned_display,
                    cleaned_team or "Unassigned",
                    bool(is_licensed) if is_licensed_set and is_licensed is not None else False,
                    cleaned_cost if cleaned_cost is not None else 0.0,
                    first_seen,
                    last_seen,
                    cutoff_dormant,
                )

        profile = {
            "user_identifier": row["user_identifier"],
            "display_name": row["display_name"],
            "team_name": row["team_name"],
            "is_licensed": row["is_licensed"],
            "monthly_seat_cost": round(row["monthly_seat_cost"], 2),
            "first_seen_at": row["first_seen_at"].isoformat() if row["first_seen_at"] else None,
            "last_seen_at": row["last_seen_at"].isoformat() if row["last_seen_at"] else None,
            "status": "dormant" if row["is_dormant"] else "active",
        }

        if actor is not None:
            row_keys = set(row.keys())
            diff: dict[str, Any] = {}
            summary_parts: list[str] = []

            if created_seat:
                diff["team_name"] = {"from": None, "to": profile["team_name"]}
                diff["monthly_seat_cost"] = {"from": None, "to": profile["monthly_seat_cost"]}
                diff["is_licensed"] = {"from": None, "to": profile["is_licensed"]}
                summary = (
                    f"Added seat profile for {user_identifier} "
                    f"(team: {profile['team_name']}, ${profile['monthly_seat_cost']:.2f}/mo)"
                )
                await self.record_audit_log(
                    org_id=org_id,
                    actor=actor,
                    category="account",
                    action="account.created",
                    entity_type="seat",
                    entity_id=user_identifier,
                    summary=summary,
                    changes=diff,
                )
            elif "prev_team_name" in row_keys:
                prev_display = row["prev_display_name"]
                prev_team = row["prev_team_name"]
                prev_cost = round(float(row["prev_monthly_seat_cost"]), 2)
                prev_licensed = bool(row["prev_is_licensed"])

                if display_name_set and profile["display_name"] != prev_display:
                    diff["display_name"] = {"from": prev_display, "to": profile["display_name"]}
                    summary_parts.append(
                        f'name "{prev_display}" → "{profile["display_name"]}"'
                    )
                if team_name_set and profile["team_name"] != prev_team:
                    diff["team_name"] = {"from": prev_team, "to": profile["team_name"]}
                    summary_parts.append(f'team "{prev_team}" → "{profile["team_name"]}"')
                if monthly_seat_cost_set and profile["monthly_seat_cost"] != prev_cost:
                    diff["monthly_seat_cost"] = {
                        "from": prev_cost,
                        "to": profile["monthly_seat_cost"],
                    }
                    summary_parts.append(
                        f"seat cost ${prev_cost:.2f} → ${profile['monthly_seat_cost']:.2f}/mo"
                    )
                if is_licensed_set and profile["is_licensed"] != prev_licensed:
                    diff["is_licensed"] = {"from": prev_licensed, "to": profile["is_licensed"]}
                    summary_parts.append(
                        "marked licensed" if profile["is_licensed"] else "marked unlicensed"
                    )

                if diff:
                    category = (
                        "budget"
                        if list(diff.keys()) == ["monthly_seat_cost"]
                        else "account"
                    )
                    await self.record_audit_log(
                        org_id=org_id,
                        actor=actor,
                        category=category,
                        action="account.updated",
                        entity_type="seat",
                        entity_id=user_identifier,
                        summary=f"Updated {user_identifier}: {', '.join(summary_parts)}",
                        changes=diff,
                    )

        return profile

    async def update_developer_seats(
        self,
        org_id: UUID,
        identifiers: list[str],
        *,
        team_name: str | None,
        monthly_seat_cost: Decimal | None,
        actor: str,
    ) -> int | None:
        """Patch existing seats atomically and audit changed fields once per batch."""
        unique_ids = list(dict.fromkeys(identifiers))
        async with tenant_connection(self.pool, org_id, transaction=True) as conn:
            existing = await conn.fetch(
                """
                SELECT user_identifier, team_name, monthly_seat_cost FROM seats
                WHERE org_id = $1 AND user_identifier = ANY($2::text[])
                ORDER BY user_identifier
                FOR UPDATE
                """,
                org_id,
                unique_ids,
            )
            if len(existing) != len(unique_ids):
                return None

            rows = await conn.fetch(
                """
                UPDATE seats
                SET team_name = COALESCE($3::text, team_name),
                    monthly_seat_cost = COALESCE($4::numeric, monthly_seat_cost)
                WHERE org_id = $1 AND user_identifier = ANY($2::text[])
                  AND (($3::text IS NOT NULL AND team_name IS DISTINCT FROM $3)
                    OR ($4::numeric IS NOT NULL AND monthly_seat_cost IS DISTINCT FROM $4))
                RETURNING user_identifier, team_name, monthly_seat_cost
                """,
                org_id,
                unique_ids,
                team_name,
                monthly_seat_cost,
            )
            if not rows:
                return 0

            previous = {row["user_identifier"]: row for row in existing}
            changes: dict[str, Any] = {}
            for key in ("team_name", "monthly_seat_cost"):
                before = {previous[row["user_identifier"]][key] for row in rows
                          if previous[row["user_identifier"]][key] != row[key]}
                if before:
                    old = [float(value) if isinstance(value, Decimal) else value
                           for value in sorted(before)]
                    value = rows[0][key]
                    changes[key] = {
                        "from": old[0] if len(old) == 1 else old,
                        "to": float(value) if isinstance(value, Decimal) else value,
                    }
            changes["affected_developers"] = {
                "from": None, "to": sorted(row["user_identifier"] for row in rows),
            }
            await self.record_audit_log(
                org_id=org_id,
                actor=actor,
                category="account" if "team_name" in changes else "budget",
                action="account.bulk_updated",
                entity_type="seat_group",
                entity_id="developer_seats",
                summary=f"Updated {len(rows)} developer seat{'s' if len(rows) != 1 else ''} in bulk",
                changes=changes,
                connection=conn,
            )
            return len(rows)

    async def list_ingest_keys(
        self,
        org_id: UUID,
        *,
        include_revoked: bool = False,
        days: int = 30,
    ) -> list[dict[str, Any]]:
        now = datetime.now(UTC)
        since_day, *_ = _resolve_date_window(days)
        day_24h = (now - timedelta(days=1)).date()
        day_7d = (now - timedelta(days=7)).date()
        day_30d = (now - timedelta(days=30)).date()
        revoked_clause = "" if include_revoked else "AND k.revoked_at IS NULL"

        async with tenant_connection(self.pool, org_id) as conn:
            rows = await conn.fetch(
                f"""
                WITH recent AS (
                    SELECT
                        key_id,
                        COALESCE(SUM(request_count) FILTER (WHERE day >= $2), 0)::bigint AS window_requests,
                        COALESCE(SUM(error_count) FILTER (WHERE day >= $2), 0)::bigint AS window_errors,
                        COALESCE(SUM(events_ingested) FILTER (WHERE day >= $2), 0)::bigint AS window_events,
                        COALESCE(SUM(bytes_ingested) FILTER (WHERE day >= $2), 0)::bigint AS window_bytes,
                        COALESCE(SUM(total_latency_ms) FILTER (WHERE day >= $2), 0)::bigint AS window_latency_ms,
                        COALESCE(MAX(max_latency_ms) FILTER (WHERE day >= $2), 0)::int AS window_max_latency_ms,
                        COUNT(*) FILTER (WHERE day >= $2 AND request_count > 0)::int AS active_days,
                        COALESCE(SUM(request_count) FILTER (WHERE day >= $3), 0)::bigint AS requests_24h,
                        COALESCE(SUM(request_count) FILTER (WHERE day >= $4), 0)::bigint AS requests_7d,
                        COALESCE(SUM(request_count) FILTER (WHERE day >= $5), 0)::bigint AS requests_30d
                    FROM ingest_key_daily_stats
                    WHERE org_id = $1 AND day >= LEAST($2, $5)
                    GROUP BY key_id
                )
                SELECT
                    k.id,
                    k.name,
                    k.key_prefix,
                    k.default_team,
                    k.created_at,
                    k.first_used_at,
                    k.last_used_at,
                    k.revoked_at,
                    k.expires_at,
                    k.request_count,
                    k.error_count,
                    k.events_ingested,
                    k.bytes_ingested,
                    k.total_latency_ms,
                    k.logs_requests,
                    k.metrics_requests,
                    k.traces_requests,
                    k.last_status_code,
                    k.last_signal,
                    COALESCE(r.window_requests, 0)::bigint AS window_requests,
                    COALESCE(r.window_errors, 0)::bigint AS window_errors,
                    COALESCE(r.window_events, 0)::bigint AS window_events,
                    COALESCE(r.window_bytes, 0)::bigint AS window_bytes,
                    COALESCE(r.window_latency_ms, 0)::bigint AS window_latency_ms,
                    COALESCE(r.window_max_latency_ms, 0)::int AS window_max_latency_ms,
                    COALESCE(r.active_days, 0)::int AS active_days,
                    COALESCE(r.requests_24h, 0)::bigint AS requests_24h,
                    COALESCE(r.requests_7d, 0)::bigint AS requests_7d,
                    COALESCE(r.requests_30d, 0)::bigint AS requests_30d
                FROM ingest_keys k
                LEFT JOIN recent r ON r.key_id = k.id
                WHERE k.org_id = $1 {revoked_clause}
                ORDER BY (k.revoked_at IS NOT NULL) ASC, k.last_used_at DESC NULLS LAST, k.created_at DESC
                """,
                org_id,
                since_day,
                day_24h,
                day_7d,
                day_30d,
            )

        out: list[dict[str, Any]] = []
        for r in rows:
            req_total = int(r["request_count"])
            err_total = int(r["error_count"])
            avg_latency = round(r["total_latency_ms"] / req_total, 1) if req_total > 0 else 0.0
            err_rate = round((err_total / req_total) * 100.0, 2) if req_total > 0 else 0.0

            win_req = int(r["window_requests"])
            win_err = int(r["window_errors"])
            win_avg_lat = (
                round(r["window_latency_ms"] / win_req, 1) if win_req > 0 else avg_latency
            )
            win_err_rate = round((win_err / win_req) * 100.0, 2) if win_req > 0 else 0.0
            active_days = int(r["active_days"])
            avg_daily_requests = round(win_req / active_days, 1) if active_days > 0 else 0.0

            out.append(
                {
                    "id": str(r["id"]),
                    "name": r["name"],
                    "key_prefix": r["key_prefix"],
                    "default_team": r["default_team"],
                    "status": _ingest_key_status(r, now),
                    "created_at": r["created_at"].isoformat(),
                    "first_used_at": r["first_used_at"].isoformat() if r["first_used_at"] else None,
                    "last_used_at": r["last_used_at"].isoformat() if r["last_used_at"] else None,
                    "revoked_at": r["revoked_at"].isoformat() if r["revoked_at"] else None,
                    "expires_at": r["expires_at"].isoformat() if r["expires_at"] else None,
                    "request_count": req_total,
                    "error_count": err_total,
                    "error_rate_pct": err_rate,
                    "events_ingested": int(r["events_ingested"]),
                    "bytes_ingested": int(r["bytes_ingested"]),
                    "avg_latency_ms": avg_latency,
                    "logs_requests": int(r["logs_requests"]),
                    "metrics_requests": int(r["metrics_requests"]),
                    "traces_requests": int(r["traces_requests"]),
                    "last_status_code": r["last_status_code"],
                    "last_signal": r["last_signal"],
                    "window_requests": win_req,
                    "window_errors": win_err,
                    "window_error_rate_pct": win_err_rate,
                    "window_events": int(r["window_events"]),
                    "window_bytes": int(r["window_bytes"]),
                    "window_avg_latency_ms": win_avg_lat,
                    "window_max_latency_ms": int(r["window_max_latency_ms"]),
                    "active_days": active_days,
                    "avg_daily_requests": avg_daily_requests,
                    "requests_24h": int(r["requests_24h"]),
                    "requests_7d": int(r["requests_7d"]),
                    "requests_30d": int(r["requests_30d"]),
                }
            )
        return out

    async def get_ingest_keys_overview(
        self,
        org_id: UUID,
        *,
        include_revoked: bool = True,
        days: int = 30,
    ) -> dict[str, Any]:
        keys = await self.list_ingest_keys(
            org_id, include_revoked=include_revoked, days=days
        )
        active_keys = sum(1 for k in keys if k["status"] == "active")
        unused_keys = sum(1 for k in keys if k["status"] == "unused")
        stale_keys = sum(1 for k in keys if k["status"] == "stale")
        expired_keys = sum(1 for k in keys if k["status"] == "expired")
        revoked_keys = sum(1 for k in keys if k["status"] == "revoked")

        total_requests = sum(k["request_count"] for k in keys)
        window_requests = sum(k["window_requests"] for k in keys)
        window_errors = sum(k["window_errors"] for k in keys)
        window_events = sum(k["window_events"] for k in keys)
        window_bytes = sum(k["window_bytes"] for k in keys)

        weighted_latency = sum(
            k["window_avg_latency_ms"] * k["window_requests"] for k in keys
        )
        avg_latency_ms = (
            round(weighted_latency / window_requests, 1) if window_requests > 0 else 0.0
        )
        error_rate_pct = (
            round((window_errors / window_requests) * 100.0, 2) if window_requests > 0 else 0.0
        )

        return {
            "days": days,
            "summary": {
                "total_keys": len(keys),
                "active_keys": active_keys,
                "unused_keys": unused_keys,
                "stale_keys": stale_keys,
                "expired_keys": expired_keys,
                "revoked_keys": revoked_keys,
                "total_requests": total_requests,
                "window_requests": window_requests,
                "window_errors": window_errors,
                "window_events": window_events,
                "window_bytes": window_bytes,
                "error_rate_pct": error_rate_pct,
                "avg_latency_ms": avg_latency_ms,
            },
            "keys": keys,
        }

    async def get_ingest_key_detail(
        self,
        org_id: UUID,
        key_id: UUID,
        *,
        days: int = 30,
    ) -> dict[str, Any] | None:
        now = datetime.now(UTC)
        since_day, *_ = _resolve_date_window(days)

        async with tenant_connection(self.pool, org_id) as conn:
            key_row = await conn.fetchrow(
                """
                SELECT
                    id, name, key_prefix, default_team,
                    created_at, first_used_at, last_used_at, revoked_at, expires_at,
                    request_count, error_count, events_ingested, bytes_ingested,
                    total_latency_ms, logs_requests, metrics_requests, traces_requests,
                    last_status_code, last_signal
                FROM ingest_keys
                WHERE id = $1 AND org_id = $2
                """,
                key_id,
                org_id,
            )
            if key_row is None:
                return None

            daily_rows = await conn.fetch(
                """
                SELECT
                    day,
                    request_count,
                    error_count,
                    events_ingested,
                    bytes_ingested,
                    total_latency_ms,
                    max_latency_ms,
                    logs_requests,
                    metrics_requests,
                    traces_requests
                FROM ingest_key_daily_stats
                WHERE key_id = $1 AND org_id = $2 AND day >= $3
                ORDER BY day ASC
                """,
                key_id,
                org_id,
                since_day,
            )

        req_total = int(key_row["request_count"])
        err_total = int(key_row["error_count"])
        avg_latency = (
            round(key_row["total_latency_ms"] / req_total, 1) if req_total > 0 else 0.0
        )
        err_rate = round((err_total / req_total) * 100.0, 2) if req_total > 0 else 0.0

        daily_out = []
        win_req = 0
        win_err = 0
        win_events = 0
        win_bytes = 0
        win_lat = 0
        win_max_lat = 0
        win_logs = 0
        win_metrics = 0
        win_traces = 0
        active_days = 0

        for r in daily_rows:
            d_req = int(r["request_count"])
            d_err = int(r["error_count"])
            d_ev = int(r["events_ingested"])
            d_bytes = int(r["bytes_ingested"])
            d_lat = int(r["total_latency_ms"])
            d_max_lat = int(r["max_latency_ms"])
            d_logs = int(r["logs_requests"])
            d_metrics = int(r["metrics_requests"])
            d_traces = int(r["traces_requests"])

            win_req += d_req
            win_err += d_err
            win_events += d_ev
            win_bytes += d_bytes
            win_lat += d_lat
            win_max_lat = max(win_max_lat, d_max_lat)
            win_logs += d_logs
            win_metrics += d_metrics
            win_traces += d_traces
            if d_req > 0:
                active_days += 1

            daily_out.append(
                {
                    "day": r["day"].isoformat(),
                    "requests": d_req,
                    "errors": d_err,
                    "error_rate_pct": round((d_err / d_req) * 100.0, 2) if d_req > 0 else 0.0,
                    "events_ingested": d_ev,
                    "bytes_ingested": d_bytes,
                    "avg_latency_ms": round(d_lat / d_req, 1) if d_req > 0 else 0.0,
                    "max_latency_ms": d_max_lat,
                    "logs_requests": d_logs,
                    "metrics_requests": d_metrics,
                    "traces_requests": d_traces,
                }
            )

        sig_total = win_logs + win_metrics + win_traces
        signals = [
            {
                "signal": "logs",
                "requests": win_logs,
                "share_pct": round((win_logs / sig_total) * 100.0, 1) if sig_total > 0 else 0.0,
            },
            {
                "signal": "metrics",
                "requests": win_metrics,
                "share_pct": round((win_metrics / sig_total) * 100.0, 1) if sig_total > 0 else 0.0,
            },
            {
                "signal": "traces",
                "requests": win_traces,
                "share_pct": round((win_traces / sig_total) * 100.0, 1) if sig_total > 0 else 0.0,
            },
        ]

        return {
            "days": days,
            "key": {
                "id": str(key_row["id"]),
                "name": key_row["name"],
                "key_prefix": key_row["key_prefix"],
                "default_team": key_row["default_team"],
                "status": _ingest_key_status(key_row, now),
                "created_at": key_row["created_at"].isoformat(),
                "first_used_at": (
                    key_row["first_used_at"].isoformat() if key_row["first_used_at"] else None
                ),
                "last_used_at": (
                    key_row["last_used_at"].isoformat() if key_row["last_used_at"] else None
                ),
                "revoked_at": (
                    key_row["revoked_at"].isoformat() if key_row["revoked_at"] else None
                ),
                "expires_at": key_row["expires_at"].isoformat() if key_row["expires_at"] else None,
                "request_count": req_total,
                "error_count": err_total,
                "error_rate_pct": err_rate,
                "events_ingested": int(key_row["events_ingested"]),
                "bytes_ingested": int(key_row["bytes_ingested"]),
                "avg_latency_ms": avg_latency,
                "logs_requests": int(key_row["logs_requests"]),
                "metrics_requests": int(key_row["metrics_requests"]),
                "traces_requests": int(key_row["traces_requests"]),
                "last_status_code": key_row["last_status_code"],
                "last_signal": key_row["last_signal"],
            },
            "window_summary": {
                "requests": win_req,
                "errors": win_err,
                "error_rate_pct": round((win_err / win_req) * 100.0, 2) if win_req > 0 else 0.0,
                "events_ingested": win_events,
                "bytes_ingested": win_bytes,
                "avg_latency_ms": round(win_lat / win_req, 1) if win_req > 0 else 0.0,
                "max_latency_ms": win_max_lat,
                "active_days": active_days,
                "avg_daily_requests": round(win_req / active_days, 1) if active_days > 0 else 0.0,
                "events_per_request": round(win_events / win_req, 1) if win_req > 0 else 0.0,
                "bytes_per_request": round(win_bytes / win_req, 0) if win_req > 0 else 0.0,
            },
            "signals": signals,
            "daily": daily_out,
        }

    async def record_audit_log(
        self,
        *,
        org_id: UUID,
        actor: str,
        category: str,
        action: str,
        entity_type: str,
        entity_id: str,
        summary: str,
        changes: dict[str, Any] | None = None,
        occurred_at: datetime | None = None,
        connection: asyncpg.Connection | None = None,
    ) -> None:
        """Persist an in-app audit log entry."""
        payload = json.dumps(changes or {})
        async with (tenant_connection(self.pool, org_id) if connection is None else nullcontext(connection)) as conn:
            execute_fn = getattr(conn, "execute", None)
            if execute_fn is None:
                return
            if occurred_at is not None:
                await execute_fn(
                    """
                    INSERT INTO audit_logs (
                        org_id, occurred_at, actor, category, action,
                        entity_type, entity_id, summary, changes
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb)
                    """,
                    org_id,
                    occurred_at,
                    actor,
                    category,
                    action,
                    entity_type,
                    entity_id,
                    summary,
                    payload,
                )
            else:
                await execute_fn(
                    """
                    INSERT INTO audit_logs (
                        org_id, actor, category, action,
                        entity_type, entity_id, summary, changes
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb)
                    """,
                    org_id,
                    actor,
                    category,
                    action,
                    entity_type,
                    entity_id,
                    summary,
                    payload,
                )

    async def get_audit_logs(
        self,
        org_id: UUID,
        *,
        days: int = 30,
        start_date: date | None = None,
        end_date: date | None = None,
        category: str | None = None,
        actor: str | None = None,
        search: str | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        _since_day, _until_day, since_ts, until_ts, span_days = _resolve_date_window(
            days, start_date, end_date
        )
        params: list[Any] = [org_id, since_ts]
        clauses = ["org_id = $1", "occurred_at >= $2"]
        summary_params: list[Any] = [org_id, since_ts]
        summary_until = ""
        if until_ts is not None:
            params.append(until_ts)
            clauses.append(f"occurred_at < ${len(params)}")
            summary_params.append(until_ts)
            summary_until = f"AND occurred_at < ${len(summary_params)}"

        if category:
            params.append(category)
            clauses.append(f"category = ${len(params)}")
        if actor:
            params.append(actor)
            clauses.append(f"actor = ${len(params)}")
        if search:
            params.append(f"%{search.strip()}%")
            idx = len(params)
            clauses.append(
                f"(summary ILIKE ${idx} OR entity_id ILIKE ${idx} OR action ILIKE ${idx} OR actor ILIKE ${idx})"
            )

        where_sql = " AND ".join(clauses)
        params.append(limit)
        limit_idx = len(params)

        async with tenant_connection(self.pool, org_id) as conn:
            rows = await conn.fetch(
                f"""
                SELECT
                    id,
                    occurred_at,
                    actor,
                    category,
                    action,
                    entity_type,
                    entity_id,
                    summary,
                    changes
                FROM audit_logs
                WHERE {where_sql}
                ORDER BY occurred_at DESC, id DESC
                LIMIT ${limit_idx}
                """,
                *params,
            )

            summary_rows = await conn.fetch(
                f"""
                SELECT
                    category,
                    COUNT(*)::int AS cnt,
                    MAX(occurred_at) AS latest_at
                FROM audit_logs
                WHERE org_id = $1 AND occurred_at >= $2 {summary_until}
                GROUP BY category
                """,
                *summary_params,
            )

            actor_rows = await conn.fetch(
                f"""
                SELECT DISTINCT actor
                FROM audit_logs
                WHERE org_id = $1 AND occurred_at >= $2 {summary_until}
                ORDER BY actor ASC
                """,
                *summary_params,
            )

        by_category: dict[str, int] = {
            "account": 0,
            "provider": 0,
            "api_key": 0,
            "budget": 0,
            "system": 0,
        }
        total_changes = 0
        latest_ts: datetime | None = None
        for r in summary_rows:
            cat = str(r["category"])
            cnt = int(r["cnt"])
            by_category[cat] = by_category.get(cat, 0) + cnt
            total_changes += cnt
            row_latest = r.get("latest_at")
            if row_latest is not None and (latest_ts is None or row_latest > latest_ts):
                latest_ts = row_latest

        entries: list[dict[str, Any]] = []
        for r in rows:
            raw_changes = r["changes"]
            if isinstance(raw_changes, str):
                try:
                    parsed_changes = json.loads(raw_changes)
                except json.JSONDecodeError:
                    parsed_changes = {}
            elif isinstance(raw_changes, dict):
                parsed_changes = raw_changes
            else:
                parsed_changes = {}

            entries.append(
                {
                    "id": str(r["id"]),
                    "occurred_at": r["occurred_at"].isoformat(),
                    "actor": r["actor"],
                    "category": r["category"],
                    "action": r["action"],
                    "entity_type": r["entity_type"],
                    "entity_id": r["entity_id"],
                    "summary": r["summary"],
                    "changes": parsed_changes,
                }
            )

        actors = [str(r["actor"]) for r in actor_rows]
        latest_change_at = latest_ts.isoformat() if latest_ts is not None else None

        return {
            "days": span_days,
            "summary": {
                "total_changes": total_changes,
                "by_category": by_category,
                "unique_actors": len(actors),
                "latest_change_at": latest_change_at,
            },
            "actors": actors,
            "changes": entries,
        }

    async def get_deep_insights(
        self,
        org_id: UUID,
        days: int = 30,
        team: str | list[str] | None = None,
        agent: str | list[str] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        timezone: str = "UTC",
        section: InsightSection | None = None,
    ) -> dict[str, Any]:
        """Return the analytics for one Insights page, or the full legacy payload."""
        since_day, until_day, since_ts, until_ts, span_days = _resolve_date_window(
            days, start_date, end_date
        )
        team_vals = _normalize_filter_values(team)
        agent_vals = _normalize_filter_values(agent)

        event_params: list[Any] = [org_id, since_ts]
        roster_join = ""
        event_team_f = ""
        if team_vals:
            roster_join = "LEFT JOIN seats s USING (org_id, user_identifier)"
            event_team_f = _sql_in_clause(
                "COALESCE(NULLIF(s.team_name, ''), NULLIF(e.team_name, ''), 'Unassigned')",
                team_vals,
                event_params,
            )
        event_agent_f = _sql_in_clause("e.agent_type", agent_vals, event_params)
        event_until_f = ""
        if until_ts is not None:
            event_params.append(until_ts)
            event_until_f = f"AND e.occurred_at < ${len(event_params)}"

        result: dict[str, Any] = {"days": span_days}
        async with tenant_connection(self.pool, org_id) as conn:
            if section in (None, "productivity"):
                # 1. Productivity metrics (loc_added, loc_removed, commits, prs) from activity_metrics
                prod_daily_rows = await conn.fetch(
                    f"""
                    SELECT
                        DATE(occurred_at AT TIME ZONE 'UTC') AS day,
                        COALESCE(SUM(value) FILTER (WHERE metric_name = 'loc_added'), 0) AS loc_added,
                        COALESCE(SUM(value) FILTER (WHERE metric_name = 'loc_removed'), 0) AS loc_removed,
                        COALESCE(SUM(value) FILTER (WHERE metric_name = 'commits'), 0) AS commits,
                        COALESCE(SUM(value) FILTER (WHERE metric_name = 'prs'), 0) AS prs
                    FROM activity_metrics e {roster_join}
                    WHERE e.org_id = $1
                      AND occurred_at >= $2
                      {event_until_f}
                      {event_team_f}
                      {event_agent_f}
                      AND metric_name IN ('loc_added', 'loc_removed', 'commits', 'prs')
                    GROUP BY 1
                    ORDER BY 1 ASC
                    """,
                    *event_params,
                )

                prod_team_rows = await conn.fetch(
                    f"""
                    SELECT
                        COALESCE(NULLIF(s.team_name, ''), NULLIF(e.team_name, ''), 'Unassigned') AS team_name,
                        COALESCE(SUM(value) FILTER (WHERE metric_name = 'loc_added'), 0) AS loc_added,
                        COALESCE(SUM(value) FILTER (WHERE metric_name = 'loc_removed'), 0) AS loc_removed,
                        COALESCE(SUM(value) FILTER (WHERE metric_name = 'commits'), 0) AS commits,
                        COALESCE(SUM(value) FILTER (WHERE metric_name = 'prs'), 0) AS prs
                    FROM activity_metrics e
                    LEFT JOIN seats s USING (org_id, user_identifier)
                    WHERE e.org_id = $1
                      AND occurred_at >= $2
                      {event_until_f}
                      {event_team_f}
                      {event_agent_f}
                      AND metric_name IN ('loc_added', 'loc_removed', 'commits', 'prs')
                    GROUP BY 1
                    ORDER BY loc_added DESC
                    """,
                    *event_params,
                )

                # Format Productivity
                total_loc_added = sum(int(r["loc_added"] or 0) for r in prod_daily_rows)
                total_loc_removed = sum(int(r["loc_removed"] or 0) for r in prod_daily_rows)
                total_commits = sum(int(r["commits"] or 0) for r in prod_daily_rows)
                total_prs = sum(int(r["prs"] or 0) for r in prod_daily_rows)
                net_loc = total_loc_added - total_loc_removed
                loc_per_commit = round(total_loc_added / total_commits, 1) if total_commits > 0 else 0.0
                result["productivity"] = {
                    "summary": {
                        "loc_added": total_loc_added,
                        "loc_removed": total_loc_removed,
                        "net_loc": net_loc,
                        "commits": total_commits,
                        "prs": total_prs,
                        "loc_per_commit": loc_per_commit,
                    },
                    "daily": [
                        {
                            "day": r["day"].isoformat(),
                            "loc_added": int(r["loc_added"] or 0),
                            "loc_removed": int(r["loc_removed"] or 0),
                            "commits": int(r["commits"] or 0),
                            "prs": int(r["prs"] or 0),
                        }
                        for r in prod_daily_rows
                    ],
                    "by_team": [
                        {
                            "team_name": str(r["team_name"] or "Unassigned"),
                            "loc_added": int(r["loc_added"] or 0),
                            "loc_removed": int(r["loc_removed"] or 0),
                            "net_loc": int(r["loc_added"] or 0) - int(r["loc_removed"] or 0),
                            "commits": int(r["commits"] or 0),
                            "prs": int(r["prs"] or 0),
                        }
                        for r in prod_team_rows
                    ],
                }

            if section in (None, "mcp"):
                # 2. MCP Server analytics from tool_events (MCP:<server> and mcp__<server>__<tool>)
                total_tools_row = await conn.fetchrow(
                    f"""
                    SELECT COUNT(*) AS total_tool_calls
                    FROM tool_events e {roster_join}
                    WHERE e.org_id = $1 AND occurred_at >= $2 {event_until_f} {event_team_f} {event_agent_f}
                    """,
                    *event_params,
                )

                mcp_rows = await conn.fetch(
                    f"""
                    WITH parsed_mcp AS (
                        SELECT
                            CASE
                                WHEN tool_name ILIKE 'MCP:%' THEN LOWER(SPLIT_PART(SUBSTRING(tool_name FROM 5), ':', 1))
                                WHEN LEFT(LOWER(tool_name), 5) = 'mcp__' THEN LOWER(SPLIT_PART(SUBSTRING(tool_name FROM 6), '__', 1))
                                ELSE NULL
                            END AS server_name,
                            user_identifier,
                            decision,
                            success,
                            duration_ms
                        FROM tool_events e {roster_join}
                        WHERE e.org_id = $1
                          AND occurred_at >= $2
                          {event_until_f}
                          {event_team_f}
                          {event_agent_f}
                          AND (tool_name ILIKE 'MCP:%' OR tool_name ILIKE 'mcp__%')
                    )
                    SELECT
                        server_name,
                        COUNT(*) AS calls,
                        SUM(COUNT(*)) OVER () AS total_mcp_calls,
                        COUNT(*) OVER () AS total_servers,
                        COUNT(DISTINCT user_identifier) AS unique_users,
                        COUNT(*) FILTER (WHERE decision = 'accept') AS accepted,
                        COUNT(*) FILTER (WHERE decision = 'reject') AS rejected,
                        COUNT(*) FILTER (WHERE success IS TRUE) AS succeeded,
                        COUNT(*) FILTER (WHERE success IS NOT NULL) AS success_known,
                        COALESCE(AVG(duration_ms), 0) AS avg_duration_ms
                    FROM parsed_mcp
                    WHERE server_name IS NOT NULL AND server_name <> ''
                    GROUP BY server_name
                    ORDER BY calls DESC
                    LIMIT 25
                    """,
                    *event_params,
                )

                # Format MCP Servers
                total_tool_calls = int(total_tools_row["total_tool_calls"] or 0) if total_tools_row else 0
                total_mcp_calls = int(mcp_rows[0]["total_mcp_calls"]) if mcp_rows else 0
                total_servers = int(mcp_rows[0]["total_servers"]) if mcp_rows else 0
                mcp_share_pct = (
                    round((total_mcp_calls / total_tool_calls) * 100.0, 1) if total_tool_calls > 0 else 0.0
                )
                mcp_servers = []
                for r in mcp_rows:
                    acc = int(r["accepted"] or 0)
                    rej = int(r["rejected"] or 0)
                    dec_total = acc + rej
                    succ = int(r["succeeded"] or 0)
                    succ_known = int(r["success_known"] or 0)
                    mcp_servers.append(
                        {
                            "server_name": str(r["server_name"]),
                            "calls": int(r["calls"] or 0),
                            "unique_users": int(r["unique_users"] or 0),
                            "accepted": acc,
                            "rejected": rej,
                            "accept_rate_pct": round((acc / dec_total) * 100.0, 1) if dec_total > 0 else None,
                            "success_rate_pct": (
                                round((succ / succ_known) * 100.0, 1) if succ_known > 0 else None
                            ),
                            "avg_duration_ms": round(float(r["avg_duration_ms"] or 0.0), 0),
                        }
                    )
                result["mcp"] = {
                    "summary": {
                        "total_mcp_calls": total_mcp_calls,
                        "total_tool_calls": total_tool_calls,
                        "mcp_share_pct": mcp_share_pct,
                        "unique_servers": total_servers,
                    },
                    "servers": mcp_servers,
                }

            if section in (None, "productivity"):
                # 3. Session depth & duration distribution from api_events
                sess_summary_row = await conn.fetchrow(
                    f"""
                    WITH per_session AS (
                        SELECT
                            session_id,
                            COUNT(*) AS turns,
                            COALESCE(SUM(cost_usd), 0) AS cost_usd,
                            BOOL_AND(COALESCE(cost_source <> 'unavailable', cost_usd > 0)) AS fully_priced,
                            COALESCE(SUM(input_tokens + output_tokens + cache_read_tokens + cache_creation_tokens), 0) AS tokens,
                            EXTRACT(EPOCH FROM (MAX(occurred_at) - MIN(occurred_at))) / 60.0 AS duration_min
                        FROM api_events e {roster_join}
                        WHERE e.org_id = $1
                          AND occurred_at >= $2
                          AND event_type = 'api_request'
                          AND session_id IS NOT NULL
                          AND session_id <> ''
                          AND session_id <> 'unknown'
                          {event_until_f}
                          {event_team_f}
                          {event_agent_f}
                        GROUP BY session_id
                    )
                    SELECT
                        COUNT(*) AS total_sessions,
                        COALESCE(AVG(turns), 0) AS avg_turns,
                        COALESCE(PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY turns), 0) AS median_turns,
                        COALESCE(PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY turns), 0) AS p90_turns,
                        COALESCE(AVG(cost_usd) FILTER (WHERE fully_priced), 0) AS avg_cost_usd,
                        COUNT(*) FILTER (WHERE fully_priced) AS priced_sessions,
                        COALESCE(AVG(tokens), 0) AS avg_tokens,
                        COALESCE(AVG(duration_min), 0) AS avg_duration_min
                    FROM per_session
                    """,
                    *event_params,
                )

                sess_bucket_rows = await conn.fetch(
                    f"""
                    WITH per_session AS (
                        SELECT
                            session_id,
                            COUNT(*) AS turns,
                            COALESCE(SUM(cost_usd), 0) AS cost_usd,
                            BOOL_AND(COALESCE(cost_source <> 'unavailable', cost_usd > 0)) AS fully_priced
                        FROM api_events e {roster_join}
                        WHERE e.org_id = $1
                          AND occurred_at >= $2
                          AND event_type = 'api_request'
                          AND session_id IS NOT NULL
                          AND session_id <> ''
                          AND session_id <> 'unknown'
                          {event_until_f}
                          {event_team_f}
                          {event_agent_f}
                        GROUP BY session_id
                    ),
                    bucketed AS (
                        SELECT
                            CASE
                                WHEN turns <= 2 THEN '1-2 turns'
                                WHEN turns <= 5 THEN '3-5 turns'
                                WHEN turns <= 15 THEN '6-15 turns'
                                WHEN turns <= 30 THEN '16-30 turns'
                                ELSE '31+ turns'
                            END AS bucket,
                            CASE
                                WHEN turns <= 2 THEN 1
                                WHEN turns <= 5 THEN 2
                                WHEN turns <= 15 THEN 3
                                WHEN turns <= 30 THEN 4
                                ELSE 5
                            END AS sort_order,
                            cost_usd,
                            fully_priced
                        FROM per_session
                    )
                    SELECT
                        bucket,
                        sort_order,
                        COUNT(*) AS sessions,
                        COUNT(*) FILTER (WHERE fully_priced) AS priced_sessions,
                        COALESCE(AVG(cost_usd) FILTER (WHERE fully_priced), 0) AS avg_cost_usd
                    FROM bucketed
                    GROUP BY bucket, sort_order
                    ORDER BY sort_order ASC
                    """,
                    *event_params,
                )
                result["session_depth"] = {
                    "summary": {
                        "total_sessions": int(sess_summary_row["total_sessions"] or 0)
                        if sess_summary_row
                        else 0,
                        "avg_turns": round(float(sess_summary_row["avg_turns"] or 0.0), 1)
                        if sess_summary_row
                        else 0.0,
                        "median_turns": round(float(sess_summary_row["median_turns"] or 0.0), 1)
                        if sess_summary_row
                        else 0.0,
                        "p90_turns": round(float(sess_summary_row["p90_turns"] or 0.0), 1)
                        if sess_summary_row
                        else 0.0,
                        "priced_sessions": int(sess_summary_row.get("priced_sessions") or 0)
                        if sess_summary_row else 0,
                        "avg_cost_usd": round(float(sess_summary_row["avg_cost_usd"] or 0.0), 4)
                        if sess_summary_row
                        else 0.0,
                        "avg_tokens": round(float(sess_summary_row["avg_tokens"] or 0.0), 0)
                        if sess_summary_row
                        else 0.0,
                        "avg_duration_min": round(float(sess_summary_row["avg_duration_min"] or 0.0), 1)
                        if sess_summary_row
                        else 0.0,
                    },
                    "buckets": [
                        {
                            "bucket": str(r["bucket"]),
                            "sessions": int(r["sessions"]),
                            "priced_sessions": int(r.get("priced_sessions") or 0),
                            "avg_cost_usd": round(float(r["avg_cost_usd"] or 0.0), 4),
                        }
                        for r in sess_bucket_rows
                    ],
                }

            if section in (None, "adoption"):
                # 4. Time-of-Day x Day-of-Week Activity Cadence Heatmap (configured timezone)
                tz_name = timezone or "UTC"
                hm_params = [*event_params, tz_name]
                tz_idx = len(hm_params)
                heatmap_rows = await conn.fetch(
                    f"""
                    SELECT
                        EXTRACT(DOW FROM occurred_at AT TIME ZONE ${tz_idx})::INT AS dow,
                        EXTRACT(HOUR FROM occurred_at AT TIME ZONE ${tz_idx})::INT AS hour,
                        COUNT(*) AS requests,
                        COUNT(DISTINCT user_identifier) AS active_users
                    FROM api_events e {roster_join}
                    WHERE e.org_id = $1
                      AND occurred_at >= $2
                      AND event_type = 'api_request'
                      {event_until_f}
                      {event_team_f}
                      {event_agent_f}
                    GROUP BY 1, 2
                    ORDER BY 1, 2
                    """,
                    *hm_params,
                )

                # Format Heatmap
                heatmap_cells = [
                    {
                        "dow": int(r["dow"]),
                        "hour": int(r["hour"]),
                        "requests": int(r["requests"]),
                        "active_users": int(r["active_users"]),
                    }
                    for r in heatmap_rows
                ]
                peak_cell = max(heatmap_cells, key=lambda c: c["requests"], default=None)
                result["heatmap"] = {
                    "timezone": tz_name,
                    "cells": heatmap_cells,
                    "peak_dow": peak_cell["dow"] if peak_cell else None,
                    "peak_hour": peak_cell["hour"] if peak_cell else None,
                    "peak_requests": peak_cell["requests"] if peak_cell else 0,
                }

            if section in (None, "adoption"):
                # 5. Adoption Maturity Cohorts (Power / Regular / Casual / Dormant)
                coh_params: list[Any] = [org_id, since_day]
                coh_team_f = _sql_in_clause("s.team_name", team_vals, coh_params)
                coh_agent_f = _sql_in_clause("agent_type", agent_vals, coh_params)
                coh_until_f = ""
                if until_day is not None:
                    coh_params.append(until_day)
                    coh_until_f = f"AND day <= ${len(coh_params)}"

                cohort_rows = await conn.fetch(
                    f"""
                    WITH user_activity AS (
                        SELECT
                            user_identifier,
                            COUNT(DISTINCT day) FILTER (WHERE request_count > 0) AS active_days,
                            COALESCE(SUM(request_count), 0) AS requests,
                            COALESCE(SUM(cost_usd), 0) AS cost_usd
                        FROM daily_user_stats
                        WHERE org_id = $1
                          AND day >= $2
                          {coh_until_f}
                          {coh_agent_f}
                        GROUP BY user_identifier
                    )
                    SELECT
                        s.team_name,
                        COALESCE(u.active_days, 0) AS active_days,
                        COALESCE(u.requests, 0) AS requests,
                        COALESCE(u.cost_usd, 0) AS cost_usd
                    FROM seats s
                    LEFT JOIN user_activity u ON u.user_identifier = s.user_identifier
                    WHERE s.org_id = $1 {coh_team_f}
                    """,
                    *coh_params,
                )

                # Format Adoption Maturity Cohorts
                tier_meta = {
                    "power": {"label": "Power Users", "users": 0, "requests": 0, "cost_usd": 0.0},
                    "regular": {"label": "Regular", "users": 0, "requests": 0, "cost_usd": 0.0},
                    "casual": {"label": "Casual", "users": 0, "requests": 0, "cost_usd": 0.0},
                    "dormant": {"label": "Dormant", "users": 0, "requests": 0, "cost_usd": 0.0},
                }
                team_cohorts: dict[str, dict[str, int]] = {}
                total_seats = len(cohort_rows)
                for r in cohort_rows:
                    ad = int(r["active_days"] or 0)
                    reqs = int(r["requests"] or 0)
                    cost = float(r["cost_usd"] or 0.0)
                    tname = str(r["team_name"] or "Unassigned")
                    if ad >= 10 or reqs >= 50:
                        tier = "power"
                    elif ad >= 3:
                        tier = "regular"
                    elif ad >= 1:
                        tier = "casual"
                    else:
                        tier = "dormant"
                    tier_meta[tier]["users"] += 1
                    tier_meta[tier]["requests"] += reqs
                    tier_meta[tier]["cost_usd"] += cost
                    tc = team_cohorts.setdefault(
                        tname, {"power": 0, "regular": 0, "casual": 0, "dormant": 0, "total": 0}
                    )
                    tc[tier] += 1
                    tc["total"] += 1

                cohort_summary = [
                    {
                        "tier": tier,
                        "label": meta["label"],
                        "users": meta["users"],
                        "pct": round((meta["users"] / total_seats) * 100.0, 1) if total_seats > 0 else 0.0,
                        "total_requests": meta["requests"],
                        "total_cost_usd": round(meta["cost_usd"], 2),
                    }
                    for tier, meta in tier_meta.items()
                ]
                cohort_by_team = [
                    {"team_name": tname, **counts}
                    for tname, counts in sorted(
                        team_cohorts.items(), key=lambda kv: kv[1]["power"], reverse=True
                    )
                ]
                result["cohorts"] = {
                    "total_seats": total_seats,
                    "summary": cohort_summary,
                    "by_team": cohort_by_team,
                }

            if section in (None, "spend"):
                # 6. Reasoning / Thinking Token Split (api_events)
                reasoning_rows = await conn.fetch(
                    f"""
                    SELECT
                        model,
                        agent_type,
                        COALESCE(SUM(reasoning_tokens), 0) AS reasoning_tokens,
                        COALESCE(SUM(output_tokens), 0) AS output_tokens,
                        COUNT(*) AS requests,
                        SUM(SUM(reasoning_tokens)) OVER () AS total_reasoning_tokens,
                        SUM(SUM(output_tokens)) OVER () AS total_output_tokens,
                        SUM(COUNT(*) FILTER (WHERE reasoning_tokens > 0)) OVER () AS reasoning_requests
                    FROM api_events e {roster_join}
                    WHERE e.org_id = $1
                      AND occurred_at >= $2
                      AND event_type = 'api_request'
                      {event_until_f}
                      {event_team_f}
                      {event_agent_f}
                    GROUP BY model, agent_type
                    ORDER BY reasoning_tokens DESC, output_tokens DESC
                    LIMIT 15
                    """,
                    *event_params,
                )

                # Format Reasoning / Thinking Token Split
                reasoning_totals = reasoning_rows[0] if reasoning_rows else {}
                total_reasoning_tok = int(reasoning_totals.get("total_reasoning_tokens") or 0)
                total_output_tok = int(reasoning_totals.get("total_output_tokens") or 0)
                total_reasoning_reqs = int(reasoning_totals.get("reasoning_requests") or 0)
                reasoning_share_pct = (
                    round((total_reasoning_tok / total_output_tok) * 100.0, 1)
                    if total_output_tok > 0
                    else 0.0
                )
                reasoning_by_model = []
                for r in reasoning_rows:
                    rtok = int(r["reasoning_tokens"] or 0)
                    otok = int(r["output_tokens"] or 0)
                    reasoning_by_model.append(
                        {
                            "model": str(r["model"]),
                            "agent_type": str(r["agent_type"]),
                            "reasoning_tokens": rtok,
                            "output_tokens": otok,
                            "reasoning_share_pct": (
                                round((rtok / otok) * 100.0, 1) if otok > 0 else 0.0
                            ),
                            "requests": int(r["requests"] or 0),
                        }
                    )
                result["reasoning"] = {
                    "summary": {
                        "total_reasoning_tokens": total_reasoning_tok,
                        "total_output_tokens": total_output_tok,
                        "reasoning_share_pct": reasoning_share_pct,
                        "requests_with_reasoning": total_reasoning_reqs,
                    },
                    "by_model": reasoning_by_model,
                }

            if section in (None, "reliability"):
                # 7. Client Version Drift (IT Fleet Hygiene)
                version_rows = await conn.fetch(
                    f"""
                    SELECT
                        agent_type,
                        client_surface,
                        COALESCE(NULLIF(client_version, ''), 'unknown') AS client_version,
                        COUNT(DISTINCT user_identifier) AS active_users,
                        COUNT(*) AS requests,
                        MAX(occurred_at) AS last_seen_at
                    FROM api_events e {roster_join}
                    WHERE e.org_id = $1
                      AND occurred_at >= $2
                      AND event_type = 'api_request'
                      {event_until_f}
                      {event_team_f}
                      {event_agent_f}
                    GROUP BY 1, 2, 3
                    ORDER BY agent_type ASC, active_users DESC, requests DESC
                    LIMIT 40
                    """,
                    *event_params,
                )

                # Format Client Version Drift
                client_versions = [
                    {
                        "agent_type": str(r["agent_type"]),
                        "client_surface": str(r["client_surface"] or "unknown"),
                        "client_version": str(r["client_version"] or "unknown"),
                        "active_users": int(r["active_users"] or 0),
                        "requests": int(r["requests"] or 0),
                        "last_seen_at": r["last_seen_at"].isoformat() if r["last_seen_at"] else None,
                    }
                    for r in version_rows
                ]
                result["client_versions"] = client_versions

            if section in (None, "reliability"):
                # 8. Model Latency Percentiles (P50 / P95 / P99) & Rate-Limit Reliability
                latency_summary_row = await conn.fetchrow(
                    f"""
                    SELECT
                        COUNT(*) FILTER (WHERE event_type = 'api_request') AS requests,
                        COUNT(*) FILTER (WHERE event_type = 'api_error') AS errors,
                        COUNT(*) FILTER (
                            WHERE event_type = 'api_error'
                              AND (error_type IN ('rate_limit', 'overloaded') OR status_code IN (429, 529))
                        ) AS rate_limit_errors,
                        COALESCE(
                            PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY duration_ms)
                            FILTER (WHERE event_type = 'api_request' AND duration_ms > 0),
                            0
                        ) AS p50_ms,
                        COALESCE(
                            PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY duration_ms)
                            FILTER (WHERE event_type = 'api_request' AND duration_ms > 0),
                            0
                        ) AS p95_ms,
                        COALESCE(
                            PERCENTILE_CONT(0.99) WITHIN GROUP (ORDER BY duration_ms)
                            FILTER (WHERE event_type = 'api_request' AND duration_ms > 0),
                            0
                        ) AS p99_ms
                    FROM api_events e {roster_join}
                    WHERE e.org_id = $1
                      AND occurred_at >= $2
                      {event_until_f}
                      {event_team_f}
                      {event_agent_f}
                    """,
                    *event_params,
                )

                latency_model_rows = await conn.fetch(
                    f"""
                    SELECT
                        model,
                        agent_type,
                        COUNT(*) FILTER (WHERE event_type = 'api_request') AS requests,
                        COUNT(*) FILTER (WHERE event_type = 'api_error') AS errors,
                        COUNT(*) FILTER (
                            WHERE event_type = 'api_error'
                              AND (error_type IN ('rate_limit', 'overloaded') OR status_code IN (429, 529))
                        ) AS rate_limit_errors,
                        COALESCE(
                            PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY duration_ms)
                            FILTER (WHERE event_type = 'api_request' AND duration_ms > 0),
                            0
                        ) AS p50_ms,
                        COALESCE(
                            PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY duration_ms)
                            FILTER (WHERE event_type = 'api_request' AND duration_ms > 0),
                            0
                        ) AS p95_ms,
                        COALESCE(
                            PERCENTILE_CONT(0.99) WITHIN GROUP (ORDER BY duration_ms)
                            FILTER (WHERE event_type = 'api_request' AND duration_ms > 0),
                            0
                        ) AS p99_ms
                    FROM api_events e {roster_join}
                    WHERE e.org_id = $1
                      AND occurred_at >= $2
                      {event_until_f}
                      {event_team_f}
                      {event_agent_f}
                    GROUP BY model, agent_type
                    ORDER BY requests DESC, errors DESC
                    LIMIT 25
                    """,
                    *event_params,
                )

                # Format Latency Percentiles & Rate-Limit Reliability
                lat_reqs = int(latency_summary_row["requests"] or 0) if latency_summary_row else 0
                lat_errs = int(latency_summary_row["errors"] or 0) if latency_summary_row else 0
                lat_rl_errs = (
                    int(latency_summary_row["rate_limit_errors"] or 0) if latency_summary_row else 0
                )
                lat_total = lat_reqs + lat_errs
                latency_by_model = []
                for r in latency_model_rows:
                    m_reqs = int(r["requests"] or 0)
                    m_errs = int(r["errors"] or 0)
                    m_rl = int(r["rate_limit_errors"] or 0)
                    m_tot = m_reqs + m_errs
                    latency_by_model.append(
                        {
                            "model": str(r["model"]),
                            "agent_type": str(r["agent_type"]),
                            "requests": m_reqs,
                            "errors": m_errs,
                            "rate_limit_errors": m_rl,
                            "error_rate_pct": round((m_errs / m_tot) * 100.0, 2) if m_tot > 0 else 0.0,
                            "p50_ms": round(float(r["p50_ms"] or 0.0), 0),
                            "p95_ms": round(float(r["p95_ms"] or 0.0), 0),
                            "p99_ms": round(float(r["p99_ms"] or 0.0), 0),
                        }
                    )
                result["latency_reliability"] = {
                    "summary": {
                        "total_requests": lat_reqs,
                        "total_errors": lat_errs,
                        "rate_limit_errors": lat_rl_errs,
                        "error_rate_pct": (
                            round((lat_errs / lat_total) * 100.0, 2) if lat_total > 0 else 0.0
                        ),
                        "p50_ms": round(float(latency_summary_row["p50_ms"] or 0.0), 0)
                        if latency_summary_row
                        else 0.0,
                        "p95_ms": round(float(latency_summary_row["p95_ms"] or 0.0), 0)
                        if latency_summary_row
                        else 0.0,
                        "p99_ms": round(float(latency_summary_row["p99_ms"] or 0.0), 0)
                        if latency_summary_row
                        else 0.0,
                    },
                    "by_model": latency_by_model,
                }

            if section in (None, "spend"):
                # 9. Model Right-Sizing / Cost Optimization Score (frontier models on 1-2 turn sessions)
                right_sizing_rows = await conn.fetch(
                    f"""
                    WITH frontier_sessions AS (
                        SELECT
                            session_id,
                            model,
                            agent_type,
                            COUNT(*) AS turns,
                            COALESCE(SUM(cost_usd), 0) AS cost_usd,
                            BOOL_AND(COALESCE(cost_source <> 'unavailable', cost_usd > 0)) AS fully_priced
                        FROM api_events e {roster_join}
                        WHERE e.org_id = $1
                          AND occurred_at >= $2
                          AND event_type = 'api_request'
                          AND session_id IS NOT NULL
                          AND session_id <> ''
                          AND session_id <> 'unknown'
                          AND (
                              model ILIKE '%opus%'
                              OR model ILIKE '%gpt-5%'
                              OR model ILIKE '%o3%'
                              OR model ILIKE '%pro%'
                          )
                          {event_until_f}
                          {event_team_f}
                          {event_agent_f}
                        GROUP BY session_id, model, agent_type
                    )
                    SELECT
                        model,
                        agent_type,
                        COUNT(*) AS total_sessions,
                        COUNT(*) FILTER (WHERE turns <= 2) AS short_sessions,
                        COUNT(*) FILTER (WHERE turns <= 2 AND fully_priced) AS priced_short_sessions,
                        COALESCE(SUM(cost_usd) FILTER (WHERE turns <= 2 AND fully_priced), 0) AS short_cost_usd,
                        SUM(COUNT(*)) OVER () AS total_frontier_sessions,
                        SUM(COUNT(*) FILTER (WHERE turns <= 2)) OVER () AS total_short_sessions,
                        SUM(COUNT(*) FILTER (WHERE turns <= 2 AND fully_priced)) OVER () AS total_priced_short_sessions,
                        SUM(SUM(cost_usd) FILTER (WHERE turns <= 2 AND fully_priced)) OVER () AS total_short_cost_usd
                    FROM frontier_sessions
                    GROUP BY model, agent_type
                    ORDER BY short_cost_usd DESC, short_sessions DESC
                    LIMIT 15
                    """,
                    *event_params,
                )

                # Format Model Right-Sizing / Cost Optimization Score
                month_scale = 30.0 / max(span_days, 1)
                rs_totals = right_sizing_rows[0] if right_sizing_rows else {}
                rs_total_sessions = int(rs_totals.get("total_frontier_sessions") or 0)
                rs_short_sessions = int(rs_totals.get("total_short_sessions") or 0)
                rs_short_cost = float(rs_totals.get("total_short_cost_usd") or 0.0)
                rs_est_savings = round(rs_short_cost * 0.70 * month_scale, 2)
                rs_candidates = [
                    {
                        "model": str(r["model"]),
                        "agent_type": str(r["agent_type"]),
                        "total_sessions": int(r["total_sessions"] or 0),
                        "short_sessions": int(r["short_sessions"] or 0),
                        "priced_short_sessions": int(r.get("priced_short_sessions") or 0),
                        "short_cost_usd": round(float(r["short_cost_usd"] or 0.0), 2),
                        "estimated_monthly_savings_usd": round(
                            float(r["short_cost_usd"] or 0.0) * 0.70 * month_scale, 2
                        ),
                    }
                    for r in right_sizing_rows
                    if int(r["short_sessions"] or 0) > 0
                ]
                result["right_sizing"] = {
                    "summary": {
                        "frontier_total_sessions": rs_total_sessions,
                        "frontier_short_sessions": rs_short_sessions,
                        "priced_short_sessions": int(rs_totals.get("total_priced_short_sessions") or 0),
                        "short_session_pct": (
                            round((rs_short_sessions / rs_total_sessions) * 100.0, 1)
                            if rs_total_sessions > 0
                            else 0.0
                        ),
                        "frontier_short_cost_usd": round(rs_short_cost, 2),
                        "estimated_monthly_savings_usd": rs_est_savings,
                    },
                    "candidates": rs_candidates,
                }

            if section in (None, "mcp"):
                # 10. Tool Latency & Error Hotspots (tool_events)
                tool_hotspot_rows = await conn.fetch(
                    f"""
                    SELECT
                        tool_name,
                        COUNT(*) AS calls,
                        COUNT(*) FILTER (WHERE success IS FALSE) AS failure_count,
                        COUNT(*) FILTER (WHERE success IS NOT NULL) AS success_known,
                        COUNT(*) FILTER (WHERE decision = 'reject') AS reject_count,
                        COUNT(*) FILTER (WHERE decision IN ('accept', 'reject')) AS decision_known,
                        COALESCE(AVG(duration_ms) FILTER (WHERE duration_ms > 0), 0) AS avg_duration_ms,
                        COALESCE(
                            PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY duration_ms)
                            FILTER (WHERE duration_ms > 0),
                            0
                        ) AS p95_duration_ms
                    FROM tool_events e {roster_join}
                    WHERE e.org_id = $1
                      AND occurred_at >= $2
                      {event_until_f}
                      {event_team_f}
                      {event_agent_f}
                    GROUP BY tool_name
                    ORDER BY failure_count DESC, p95_duration_ms DESC, calls DESC
                    LIMIT 25
                    """,
                    *event_params,
                )

                # Format Tool Latency & Error Hotspots
                tool_hotspots = []
                for r in tool_hotspot_rows:
                    t_calls = int(r["calls"] or 0)
                    t_fail = int(r["failure_count"] or 0)
                    t_sk = int(r["success_known"] or 0)
                    t_rej = int(r["reject_count"] or 0)
                    t_dk = int(r["decision_known"] or 0)
                    tool_hotspots.append(
                        {
                            "tool_name": str(r["tool_name"]),
                            "calls": t_calls,
                            "failure_count": t_fail,
                            "failure_rate_pct": round((t_fail / t_sk) * 100.0, 1) if t_sk > 0 else 0.0,
                            "reject_count": t_rej,
                            "reject_rate_pct": round((t_rej / t_dk) * 100.0, 1) if t_dk > 0 else 0.0,
                            "avg_duration_ms": round(float(r["avg_duration_ms"] or 0.0), 0),
                            "p95_duration_ms": round(float(r["p95_duration_ms"] or 0.0), 0),
                        }
                    )
                result["tool_hotspots"] = tool_hotspots

        return result

    # ── Application Settings ──────────────────────────────────────────────────

    async def get_app_settings(self, org_id: UUID) -> dict[str, Any]:
        """Return workspace-scoped application settings (localization & defaults)."""
        async with tenant_connection(self.pool, org_id) as conn:
            row = await conn.fetchrow(
                "SELECT name, app_settings FROM organizations WHERE id = $1",
                org_id,
            )
        org_name = str(row["name"]) if row and row["name"] else "Default Organization"
        merged = normalize_app_settings(row["app_settings"] if row else None)
        return {
            "org_name": org_name,
            "storage_timezone": "UTC",
            "settings": merged,
        }

    async def update_app_settings(
        self,
        org_id: UUID,
        updates: dict[str, Any],
        org_name: str | None = None,
        *,
        connection: asyncpg.Connection | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Persist validated application settings for an organization and return (before, after)."""
        async with (tenant_connection(self.pool, org_id) if connection is None else nullcontext(connection)) as conn:
            prev_row = await conn.fetchrow(
                "SELECT name, app_settings FROM organizations WHERE id = $1 FOR UPDATE",
                org_id,
            )
            prev_org_name = (
                str(prev_row["name"]) if prev_row and prev_row["name"] else "Default Organization"
            )
            prev_settings = normalize_app_settings(prev_row["app_settings"] if prev_row else None)

            next_settings = dict(prev_settings)
            for key, val in updates.items():
                if key in DEFAULT_APP_SETTINGS and val is not None:
                    next_settings[key] = val

            next_org_name = prev_org_name
            if org_name is not None and org_name.strip():
                next_org_name = org_name.strip()

            await conn.execute(
                """
                UPDATE organizations
                SET name = $2,
                    app_settings = $3::jsonb
                WHERE id = $1
                """,
                org_id,
                next_org_name,
                json.dumps(next_settings),
            )

        before = {
            "org_name": prev_org_name,
            "storage_timezone": "UTC",
            "settings": prev_settings,
        }
        after = {
            "org_name": next_org_name,
            "storage_timezone": "UTC",
            "settings": next_settings,
        }
        return before, after

    # ── Platform / Instance Self-Observability ────────────────────────────────

    async def get_platform_health(
        self,
        org_id: UUID,
        *,
        days: int = 30,
        start_date: date | None = None,
        end_date: date | None = None,
        runtime: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Aggregate HTTP bandwidth, pipeline messages, DLQ, admin logins, and snapshots for Metis."""
        since_day, until_day, since_ts, until_ts, window_days = _resolve_date_window(
            days, start_date, end_date
        )

        async with tenant_connection(self.pool, org_id) as conn:
            http_summary_row = await conn.fetchrow(
                """
                SELECT
                    COALESCE(SUM(request_count), 0)::bigint AS total_requests,
                    COALESCE(SUM(status_2xx), 0)::bigint AS status_2xx,
                    COALESCE(SUM(status_4xx), 0)::bigint AS status_4xx,
                    COALESCE(SUM(status_5xx), 0)::bigint AS status_5xx,
                    COALESCE(SUM(bytes_in), 0)::bigint AS bytes_in,
                    COALESCE(SUM(bytes_out), 0)::bigint AS bytes_out,
                    COALESCE(SUM(total_duration_ms), 0)::bigint AS total_duration_ms,
                    COALESCE(MAX(max_duration_ms), 0)::int AS max_duration_ms,
                    COALESCE(SUM(rate_limited_count), 0)::bigint AS rate_limited_count
                FROM platform_http_hourly
                WHERE org_id = $1 AND bucket_hour >= $2 AND bucket_hour < $3
                """,
                org_id,
                since_ts,
                until_ts,
            )

            pipeline_summary_row = await conn.fetchrow(
                """
                SELECT
                    COALESCE(SUM(messages_received), 0)::bigint AS messages_received,
                    COALESCE(SUM(messages_published), 0)::bigint AS messages_published,
                    COALESCE(SUM(messages_consumed), 0)::bigint AS messages_consumed,
                    COALESCE(SUM(messages_deduplicated), 0)::bigint AS messages_deduplicated,
                    COALESCE(SUM(dlq_count), 0)::bigint AS dlq_count,
                    COALESCE(SUM(publish_timeouts), 0)::bigint AS publish_timeouts,
                    COALESCE(SUM(offset_commit_failures), 0)::bigint AS offset_commit_failures,
                    COALESCE(SUM(flush_batches), 0)::bigint AS flush_batches,
                    COALESCE(SUM(flush_errors), 0)::bigint AS flush_errors,
                    COALESCE(SUM(total_flush_ms), 0)::bigint AS total_flush_ms,
                    COALESCE(MAX(max_flush_ms), 0)::int AS max_flush_ms,
                    COALESCE(MAX(max_queue_depth), 0)::int AS max_queue_depth,
                    COALESCE(MAX(max_lag_sec), 0)::double precision AS max_lag_sec
                FROM platform_pipeline_hourly
                WHERE org_id = $1 AND bucket_hour >= $2 AND bucket_hour < $3
                """,
                org_id,
                since_ts,
                until_ts,
            )

            auth_summary_row = await conn.fetchrow(
                """
                SELECT
                    COUNT(*) FILTER (WHERE event_type = 'login_success')::bigint AS login_success_count,
                    COUNT(*) FILTER (WHERE event_type = 'login_failure')::bigint AS login_failure_count,
                    COUNT(*) FILTER (WHERE event_type = 'logout')::bigint AS logout_count,
                    COUNT(DISTINCT client_ip) FILTER (WHERE event_type IN ('login_success', 'login_failure'))::bigint AS unique_login_ips
                FROM platform_auth_events
                WHERE org_id = $1 AND occurred_at >= $2 AND occurred_at < $3
                """,
                org_id,
                since_ts,
                until_ts,
            )

            daily_rows = await conn.fetch(
                """
                WITH days AS (
                    SELECT generate_series($2::date, $3::date, interval '1 day')::date AS day
                ),
                h AS (
                    SELECT
                        (bucket_hour AT TIME ZONE 'UTC')::date AS day,
                        SUM(request_count)::bigint AS requests,
                        SUM(status_4xx + status_5xx)::bigint AS errors,
                        SUM(status_5xx)::bigint AS errors_5xx,
                        SUM(bytes_in)::bigint AS bytes_in,
                        SUM(bytes_out)::bigint AS bytes_out,
                        SUM(total_duration_ms)::bigint AS total_duration_ms,
                        SUM(rate_limited_count)::bigint AS rate_limited
                    FROM platform_http_hourly
                    WHERE org_id = $1 AND bucket_hour >= $4 AND bucket_hour < $5
                    GROUP BY 1
                ),
                p AS (
                    SELECT
                        (bucket_hour AT TIME ZONE 'UTC')::date AS day,
                        SUM(messages_received)::bigint AS messages_received,
                        SUM(messages_consumed)::bigint AS messages_consumed,
                        SUM(messages_deduplicated)::bigint AS messages_deduplicated,
                        SUM(dlq_count)::bigint AS dlq_count,
                        MAX(max_queue_depth)::int AS max_queue_depth
                    FROM platform_pipeline_hourly
                    WHERE org_id = $1 AND bucket_hour >= $4 AND bucket_hour < $5
                    GROUP BY 1
                ),
                a AS (
                    SELECT
                        (occurred_at AT TIME ZONE 'UTC')::date AS day,
                        COUNT(*) FILTER (WHERE event_type = 'login_success')::bigint AS login_success,
                        COUNT(*) FILTER (WHERE event_type = 'login_failure')::bigint AS login_failure
                    FROM platform_auth_events
                    WHERE org_id = $1 AND occurred_at >= $4 AND occurred_at < $5
                    GROUP BY 1
                )
                SELECT
                    d.day,
                    COALESCE(h.requests, 0)::bigint AS requests,
                    COALESCE(h.errors, 0)::bigint AS errors,
                    COALESCE(h.errors_5xx, 0)::bigint AS errors_5xx,
                    COALESCE(h.bytes_in, 0)::bigint AS bytes_in,
                    COALESCE(h.bytes_out, 0)::bigint AS bytes_out,
                    COALESCE(h.total_duration_ms, 0)::bigint AS total_duration_ms,
                    COALESCE(h.rate_limited, 0)::bigint AS rate_limited,
                    COALESCE(p.messages_received, 0)::bigint AS messages_received,
                    COALESCE(p.messages_consumed, 0)::bigint AS messages_consumed,
                    COALESCE(p.messages_deduplicated, 0)::bigint AS messages_deduplicated,
                    COALESCE(p.dlq_count, 0)::bigint AS dlq_count,
                    COALESCE(p.max_queue_depth, 0)::int AS max_queue_depth,
                    COALESCE(a.login_success, 0)::bigint AS login_success,
                    COALESCE(a.login_failure, 0)::bigint AS login_failure
                FROM days d
                LEFT JOIN h ON h.day = d.day
                LEFT JOIN p ON p.day = d.day
                LEFT JOIN a ON a.day = d.day
                ORDER BY d.day ASC
                """,
                org_id,
                since_day,
                until_day,
                since_ts,
                until_ts,
            )

            route_rows = await conn.fetch(
                """
                SELECT
                    route_group,
                    SUM(request_count)::bigint AS requests,
                    SUM(status_2xx)::bigint AS status_2xx,
                    SUM(status_4xx)::bigint AS status_4xx,
                    SUM(status_5xx)::bigint AS status_5xx,
                    SUM(bytes_in)::bigint AS bytes_in,
                    SUM(bytes_out)::bigint AS bytes_out,
                    SUM(total_duration_ms)::bigint AS total_duration_ms,
                    MAX(max_duration_ms)::int AS max_duration_ms,
                    SUM(rate_limited_count)::bigint AS rate_limited_count
                FROM platform_http_hourly
                WHERE org_id = $1 AND bucket_hour >= $2 AND bucket_hour < $3
                GROUP BY route_group
                ORDER BY requests DESC
                """,
                org_id,
                since_ts,
                until_ts,
            )

            dlq_status_row = await conn.fetchrow(
                """
                SELECT
                    COUNT(*)::bigint AS total,
                    COUNT(*) FILTER (WHERE status = 'quarantined')::bigint AS quarantined,
                    COUNT(*) FILTER (WHERE status = 'acknowledged')::bigint AS acknowledged,
                    COUNT(*) FILTER (WHERE status = 'resolved')::bigint AS resolved
                FROM platform_dlq_events
                WHERE org_id = $1 AND occurred_at >= $2 AND occurred_at < $3
                """,
                org_id,
                since_ts,
                until_ts,
            )

            dlq_by_error_rows = await conn.fetch(
                """
                SELECT error_type, signal, COUNT(*)::bigint AS count
                FROM platform_dlq_events
                WHERE org_id = $1 AND occurred_at >= $2 AND occurred_at < $3
                GROUP BY error_type, signal
                ORDER BY count DESC
                LIMIT 20
                """,
                org_id,
                since_ts,
                until_ts,
            )

            dlq_event_rows = await conn.fetch(
                """
                SELECT
                    id, occurred_at, source_topic, source_partition, source_offset,
                    error_type, signal, payload_bytes, payload_omitted, status
                FROM platform_dlq_events
                WHERE org_id = $1 AND occurred_at >= $2 AND occurred_at < $3
                ORDER BY occurred_at DESC
                LIMIT 100
                """,
                org_id,
                since_ts,
                until_ts,
            )

            auth_event_rows = await conn.fetch(
                """
                SELECT
                    id, occurred_at, event_type, actor, client_ip,
                    user_agent, auth_mode, failure_reason
                FROM platform_auth_events
                WHERE org_id = $1 AND occurred_at >= $2 AND occurred_at < $3
                ORDER BY occurred_at DESC
                LIMIT 100
                """,
                org_id,
                since_ts,
                until_ts,
            )

            snapshot_rows = await conn.fetch(
                """
                SELECT
                    captured_at, process_uptime_sec, memory_rss_mb,
                    cpu_user_sec, cpu_sys_sec, db_pool_size, db_pool_free,
                    db_pool_max, db_ping_ms, queue_depth, queue_capacity,
                    stream_connected, worker_state, db_size_bytes
                FROM (
                    SELECT *
                    FROM platform_instance_snapshots
                    WHERE org_id = $1 AND captured_at >= $2 AND captured_at < $3
                    ORDER BY captured_at DESC
                    LIMIT 96
                ) sub
                ORDER BY captured_at ASC
                """,
                org_id,
                since_ts,
                until_ts,
            )

        total_reqs = int(http_summary_row["total_requests"] or 0)
        s4 = int(http_summary_row["status_4xx"] or 0)
        s5 = int(http_summary_row["status_5xx"] or 0)
        bytes_in = int(http_summary_row["bytes_in"] or 0)
        bytes_out = int(http_summary_row["bytes_out"] or 0)
        total_dur_ms = int(http_summary_row["total_duration_ms"] or 0)
        avg_lat_ms = round(total_dur_ms / total_reqs, 1) if total_reqs > 0 else 0.0
        err_rate_pct = round(((s4 + s5) / total_reqs) * 100.0, 2) if total_reqs > 0 else 0.0

        flush_batches = int(pipeline_summary_row["flush_batches"] or 0)
        total_flush_ms = int(pipeline_summary_row["total_flush_ms"] or 0)
        avg_flush_ms = round(total_flush_ms / flush_batches, 1) if flush_batches > 0 else 0.0

        summary = {
            "total_requests": total_reqs,
            "status_2xx": int(http_summary_row["status_2xx"] or 0),
            "error_4xx": s4,
            "error_5xx": s5,
            "error_rate_pct": err_rate_pct,
            "rate_limited_count": int(http_summary_row["rate_limited_count"] or 0),
            "avg_latency_ms": avg_lat_ms,
            "max_latency_ms": int(http_summary_row["max_duration_ms"] or 0),
            "bytes_in": bytes_in,
            "bytes_out": bytes_out,
            "total_bandwidth_bytes": bytes_in + bytes_out,
            "messages_received": int(pipeline_summary_row["messages_received"] or 0),
            "messages_published": int(pipeline_summary_row["messages_published"] or 0),
            "messages_consumed": int(pipeline_summary_row["messages_consumed"] or 0),
            "messages_deduplicated": int(pipeline_summary_row["messages_deduplicated"] or 0),
            "dlq_count": int(pipeline_summary_row["dlq_count"] or 0),
            "publish_timeouts": int(pipeline_summary_row["publish_timeouts"] or 0),
            "offset_commit_failures": int(pipeline_summary_row["offset_commit_failures"] or 0),
            "flush_batches": flush_batches,
            "flush_errors": int(pipeline_summary_row["flush_errors"] or 0),
            "avg_flush_ms": avg_flush_ms,
            "max_flush_ms": int(pipeline_summary_row["max_flush_ms"] or 0),
            "max_queue_depth": int(pipeline_summary_row["max_queue_depth"] or 0),
            "max_lag_sec": round(float(pipeline_summary_row["max_lag_sec"] or 0.0), 2),
            "login_success_count": int(auth_summary_row["login_success_count"] or 0),
            "login_failure_count": int(auth_summary_row["login_failure_count"] or 0),
            "logout_count": int(auth_summary_row["logout_count"] or 0),
            "unique_login_ips": int(auth_summary_row["unique_login_ips"] or 0),
        }

        daily_list = []
        for r in daily_rows:
            reqs = int(r["requests"] or 0)
            dur = int(r["total_duration_ms"] or 0)
            daily_list.append(
                {
                    "day": r["day"].isoformat(),
                    "requests": reqs,
                    "errors": int(r["errors"] or 0),
                    "errors_5xx": int(r["errors_5xx"] or 0),
                    "bytes_in": int(r["bytes_in"] or 0),
                    "bytes_out": int(r["bytes_out"] or 0),
                    "avg_latency_ms": round(dur / reqs, 1) if reqs > 0 else 0.0,
                    "rate_limited": int(r["rate_limited"] or 0),
                    "messages_received": int(r["messages_received"] or 0),
                    "messages_consumed": int(r["messages_consumed"] or 0),
                    "messages_deduplicated": int(r["messages_deduplicated"] or 0),
                    "dlq_count": int(r["dlq_count"] or 0),
                    "max_queue_depth": int(r["max_queue_depth"] or 0),
                    "login_success": int(r["login_success"] or 0),
                    "login_failure": int(r["login_failure"] or 0),
                }
            )

        by_route = []
        for r in route_rows:
            reqs = int(r["requests"] or 0)
            r4 = int(r["status_4xx"] or 0)
            r5 = int(r["status_5xx"] or 0)
            dur = int(r["total_duration_ms"] or 0)
            by_route.append(
                {
                    "route_group": str(r["route_group"]),
                    "requests": reqs,
                    "status_2xx": int(r["status_2xx"] or 0),
                    "status_4xx": r4,
                    "status_5xx": r5,
                    "error_rate_pct": round(((r4 + r5) / reqs) * 100.0, 2) if reqs > 0 else 0.0,
                    "bytes_in": int(r["bytes_in"] or 0),
                    "bytes_out": int(r["bytes_out"] or 0),
                    "avg_latency_ms": round(dur / reqs, 1) if reqs > 0 else 0.0,
                    "max_latency_ms": int(r["max_duration_ms"] or 0),
                    "rate_limited_count": int(r["rate_limited_count"] or 0),
                }
            )

        dlq_summary = {
            "total": int(dlq_status_row["total"] or 0),
            "quarantined": int(dlq_status_row["quarantined"] or 0),
            "acknowledged": int(dlq_status_row["acknowledged"] or 0),
            "resolved": int(dlq_status_row["resolved"] or 0),
            "by_error_type": [
                {
                    "error_type": str(r["error_type"]),
                    "signal": str(r["signal"]),
                    "count": int(r["count"] or 0),
                }
                for r in dlq_by_error_rows
            ],
        }

        dlq_events = [
            {
                "id": int(r["id"]),
                "occurred_at": r["occurred_at"].isoformat(),
                "source_topic": str(r["source_topic"]),
                "source_partition": int(r["source_partition"]),
                "source_offset": int(r["source_offset"]),
                "error_type": str(r["error_type"]),
                "signal": str(r["signal"]),
                "payload_bytes": int(r["payload_bytes"]),
                "payload_omitted": bool(r["payload_omitted"]),
                "status": str(r["status"]),
            }
            for r in dlq_event_rows
        ]

        auth_events = [
            {
                "id": int(r["id"]),
                "occurred_at": r["occurred_at"].isoformat(),
                "event_type": str(r["event_type"]),
                "actor": str(r["actor"]),
                "client_ip": sanitize_client_network(r["client_ip"]),
                "user_agent": sanitize_user_agent(r["user_agent"]),
                "auth_mode": str(r["auth_mode"]),
                "failure_reason": r["failure_reason"],
            }
            for r in auth_event_rows
        ]

        snapshots = [
            {
                "captured_at": r["captured_at"].isoformat(),
                "process_uptime_sec": int(r["process_uptime_sec"] or 0),
                "memory_rss_mb": round(float(r["memory_rss_mb"] or 0.0), 1),
                "cpu_user_sec": round(float(r["cpu_user_sec"] or 0.0), 2),
                "cpu_sys_sec": round(float(r["cpu_sys_sec"] or 0.0), 2),
                "db_pool_size": int(r["db_pool_size"] or 0),
                "db_pool_free": int(r["db_pool_free"] or 0),
                "db_pool_in_use": max(0, int(r["db_pool_size"] or 0) - int(r["db_pool_free"] or 0)),
                "db_pool_max": int(r["db_pool_max"] or 0),
                "db_ping_ms": round(float(r["db_ping_ms"] or 0.0), 2),
                "queue_depth": int(r["queue_depth"] or 0),
                "queue_capacity": int(r["queue_capacity"] or 0),
                "stream_connected": bool(r["stream_connected"]),
                "worker_state": str(r["worker_state"]),
                "db_size_bytes": int(r["db_size_bytes"] or 0),
            }
            for r in snapshot_rows
        ]

        payload: dict[str, Any] = {
            "window_days": window_days,
            "runtime": runtime or {},
            "summary": summary,
            "daily": daily_list,
            "by_route": by_route,
            "dlq_summary": dlq_summary,
            "dlq_events": dlq_events,
            "auth_events": auth_events,
            "snapshots": snapshots,
        }
        payload["insights"] = compute_platform_health_insights(payload, window_days)
        return payload

    async def update_dlq_event_status(
        self,
        org_id: UUID,
        event_id: int,
        new_status: str,
        *,
        connection: asyncpg.Connection | None = None,
    ) -> dict[str, Any] | None:
        """Update the triage status of a DLQ event scoped by org_id; returns before/after dict or None."""
        async with (tenant_connection(self.pool, org_id) if connection is None else nullcontext(connection)) as conn:
            row = await conn.fetchrow(
                """
                WITH prev AS (
                    SELECT id, status, error_type, signal, source_topic
                    FROM platform_dlq_events
                    WHERE id = $1 AND org_id = $2
                    FOR UPDATE
                )
                UPDATE platform_dlq_events e
                SET status = $3
                FROM prev
                WHERE e.id = prev.id AND e.org_id = $2
                RETURNING
                    e.id, e.status, e.error_type, e.signal, e.source_topic,
                    prev.status AS prev_status
                """,
                event_id,
                org_id,
                new_status,
            )
        if row is None:
            return None
        return {
            "id": int(row["id"]),
            "status": str(row["status"]),
            "prev_status": str(row["prev_status"]),
            "error_type": str(row["error_type"]),
            "signal": str(row["signal"]),
            "source_topic": str(row["source_topic"]),
        }
