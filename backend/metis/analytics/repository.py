from __future__ import annotations

import json
import math
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

import asyncpg

from metis.analytics.insights import (
    compute_adoption_insights,
    compute_cache_insights,
    compute_seat_insights,
    compute_spend_insights,
)

DEFAULT_APP_SETTINGS: dict[str, Any] = {
    "timezone": "UTC",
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


def _resolve_date_window(
    days: int,
    start_date: date | None = None,
    end_date: date | None = None,
) -> tuple[date, date | None, datetime, datetime | None, int]:
    now = datetime.now(UTC)
    if start_date is not None:
        end_d = end_date if (end_date is not None and end_date >= start_date) else now.date()
        since_day = start_date
        until_day: date | None = end_d
        since_ts = datetime.combine(start_date, datetime.min.time(), tzinfo=UTC)
        until_ts: datetime | None = datetime.combine(
            end_d + timedelta(days=1), datetime.min.time(), tzinfo=UTC
        )
        span_days = max(1, (end_d - start_date).days + 1)
        return since_day, until_day, since_ts, until_ts, span_days
    since_day = (now - timedelta(days=days)).date()
    since_ts = now - timedelta(days=days)
    return since_day, None, since_ts, None, days


class AnalyticsRepository:
    """PostgreSQL implementation of Metis analytics queries.

    Structured behind a single repository class so the event-table backend can
    later be swapped to ClickHouse/TimescaleDB if multi-tenant SaaS scale demands it.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        self.pool = pool

    async def get_teams(self, org_id: UUID) -> list[str]:
        async with self.pool.acquire() as conn:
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
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        cutoff_7d = now - timedelta(days=7)
        cutoff_30d = now - timedelta(days=30)
        cutoff_dormant = now - timedelta(days=dormant_days)
        since_day, until_day, _since_ts, until_ts, _span = _resolve_date_window(
            days, start_date, end_date
        )
        team_vals = _normalize_filter_values(team)
        agent_vals = _normalize_filter_values(agent)

        async with self.pool.acquire() as conn:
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

            rows = await conn.fetch(
                f"""
                WITH period_stats AS (
                    SELECT
                        user_identifier,
                        SUM(request_count) AS requests,
                        SUM(cost_usd) AS cost_usd,
                        SUM(active_time_seconds) AS active_time_seconds,
                        SUM(input_tokens + output_tokens + cache_read_tokens + cache_creation_tokens) AS total_tokens
                    FROM daily_user_stats
                    WHERE org_id = $1 AND day >= $2 {until_day_filter} {agent_filter}
                    GROUP BY user_identifier
                ),
                distinct_sessions AS (
                    SELECT
                        user_identifier,
                        COUNT(DISTINCT session_id) AS session_count
                    FROM api_events
                    WHERE org_id = $1 AND occurred_at >= $2::timestamptz {until_ts_filter} {agent_filter}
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
                    COALESCE(ps.active_time_seconds, 0)::float AS active_time_seconds,
                    COALESCE(ps.total_tokens, 0)::bigint AS total_tokens,
                    {dormant_expr}
                FROM seats s
                LEFT JOIN period_stats ps ON ps.user_identifier = s.user_identifier
                LEFT JOIN distinct_sessions ds ON ds.user_identifier = s.user_identifier
                {agent_seen_join}
                WHERE s.org_id = $1 {team_filter}
                ORDER BY is_dormant DESC, cost_usd DESC, s.user_identifier ASC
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
            if last_seen and last_seen >= cutoff_7d:
                active_7d += 1
            if last_seen and last_seen >= cutoff_30d:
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
        result["insights"] = compute_seat_insights(result, days=days)
        return result

    async def import_roster(self, org_id: UUID, rows: list[dict[str, Any]]) -> int:
        if not rows:
            return 0
        records = [
            (
                org_id,
                r["email"].strip().lower(),
                (r.get("display_name") or "").strip() or None,
                (r.get("team_name") or "Unassigned").strip() or "Unassigned",
                float(r.get("monthly_seat_cost") or 0),
            )
            for r in rows
            if r.get("email", "").strip()
        ]
        if not records:
            return 0

        async with self.pool.acquire() as conn:
            await conn.executemany(
                """
                INSERT INTO seats (
                    org_id, user_identifier, display_name, team_name,
                    is_licensed, monthly_seat_cost
                )
                VALUES ($1, $2, $3, $4, TRUE, $5)
                ON CONFLICT (org_id, user_identifier) DO UPDATE SET
                    display_name = COALESCE(EXCLUDED.display_name, seats.display_name),
                    team_name = EXCLUDED.team_name,
                    is_licensed = TRUE,
                    monthly_seat_cost = EXCLUDED.monthly_seat_cost
                """,
                records,
            )
        return len(records)

    async def get_spend_and_tokens(
        self,
        org_id: UUID,
        days: int = 30,
        team: str | list[str] | None = None,
        agent: str | list[str] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> dict[str, Any]:
        since_day, until_day, _since_ts, _until_ts, _span = _resolve_date_window(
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

        async with self.pool.acquire() as conn:
            totals = await conn.fetchrow(
                f"""
                SELECT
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

            by_user_rows = await conn.fetch(
                f"""
                SELECT
                    d.user_identifier,
                    COALESCE(s.display_name, d.user_identifier) AS display_name,
                    COALESCE(s.team_name, d.team_name) AS team_name,
                    COALESCE(SUM(d.request_count), 0)::bigint AS requests,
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
                LIMIT 50
                """,
                *params,
            )

        total_tokens = (
            totals["input_tokens"]
            + totals["output_tokens"]
            + totals["cache_read_tokens"]
            + totals["cache_creation_tokens"]
        )

        result: dict[str, Any] = {
            "summary": {
                "total_cost_usd": round(totals["total_cost_usd"], 2),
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
                    "cost_usd": round(r["cost_usd"], 2),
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
                    "cost_usd": round(r["cost_usd"], 2),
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
                    "cost_usd": round(r["cost_usd"], 2),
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
                    "cost_usd": round(r["cost_usd"], 2),
                    "input_tokens": r["input_tokens"],
                    "output_tokens": r["output_tokens"],
                    "cache_read_tokens": r["cache_read_tokens"],
                    "cache_creation_tokens": r["cache_creation_tokens"],
                }
                for r in by_user_rows
            ],
        }
        result["insights"] = compute_spend_insights(result, days=days)
        return result

    async def get_cache_efficiency(
        self,
        org_id: UUID,
        days: int = 30,
        team: str | list[str] | None = None,
        agent: str | list[str] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> dict[str, Any]:
        since_day, until_day, _since_ts, _until_ts, _span = _resolve_date_window(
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

        async with self.pool.acquire() as conn:
            # Join model_pricing to compute exact USD saved:
            # cache_read_tokens * (input_per_1m - cache_read_per_1m) / 1e6
            summary_row = await conn.fetchrow(
                f"""
                SELECT
                    COALESCE(SUM(d.input_tokens), 0)::bigint AS input_tokens,
                    COALESCE(SUM(d.cache_creation_tokens), 0)::bigint AS cache_creation_tokens,
                    COALESCE(SUM(d.cache_read_tokens), 0)::bigint AS cache_read_tokens,
                    COALESCE(SUM(
                        d.cache_read_tokens * COALESCE(mp.input_per_1m - mp.cache_read_per_1m, 2.70) / 1000000.0
                    ), 0)::float AS estimated_savings_usd
                FROM daily_user_stats d
                LEFT JOIN seats s
                    ON s.org_id = d.org_id AND s.user_identifier = d.user_identifier
                LEFT JOIN LATERAL (
                    SELECT input_per_1m, cache_read_per_1m
                    FROM model_pricing
                    WHERE lower(d.model) LIKE lower(model_pattern)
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

            by_user_rows = await conn.fetch(
                f"""
                SELECT
                    d.user_identifier,
                    COALESCE(s.display_name, d.user_identifier) AS display_name,
                    COALESCE(s.team_name, d.team_name) AS team_name,
                    COALESCE(SUM(d.input_tokens), 0)::bigint AS input_tokens,
                    COALESCE(SUM(d.cache_creation_tokens), 0)::bigint AS cache_creation_tokens,
                    COALESCE(SUM(d.cache_read_tokens), 0)::bigint AS cache_read_tokens,
                    COALESCE(SUM(
                        d.cache_read_tokens * COALESCE(mp.input_per_1m - mp.cache_read_per_1m, 2.70) / 1000000.0
                    ), 0)::float AS estimated_savings_usd
                FROM daily_user_stats d
                LEFT JOIN seats s
                    ON s.org_id = d.org_id AND s.user_identifier = d.user_identifier
                LEFT JOIN LATERAL (
                    SELECT input_per_1m, cache_read_per_1m
                    FROM model_pricing
                    WHERE lower(d.model) LIKE lower(model_pattern)
                    LIMIT 1
                ) mp ON TRUE
                WHERE d.org_id = $1 AND d.day >= $2 {until_clause} AND d.model <> ''
                    {team_join_clause} {agent_clause}
                GROUP BY d.user_identifier, COALESCE(s.display_name, d.user_identifier), COALESCE(s.team_name, d.team_name)
                HAVING SUM(d.input_tokens + d.cache_creation_tokens + d.cache_read_tokens) > 0
                ORDER BY (SUM(d.cache_read_tokens)::float / NULLIF(SUM(d.input_tokens + d.cache_creation_tokens + d.cache_read_tokens), 0)) ASC
                LIMIT 50
                """,
                *params,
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
                "estimated_savings_usd": round(summary_row["estimated_savings_usd"], 2),
                "cache_read_tokens": summary_row["cache_read_tokens"],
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
                    "estimated_savings_usd": round(r["estimated_savings_usd"], 2),
                    "cache_read_tokens": r["cache_read_tokens"],
                    "total_prompt_tokens": (
                        r["input_tokens"] + r["cache_creation_tokens"] + r["cache_read_tokens"]
                    ),
                }
                for r in by_user_rows
            ],
        }
        result["insights"] = compute_cache_insights(result, days=days)
        return result

    async def get_weekly_adoption(
        self,
        org_id: UUID,
        weeks: int = 8,
        team: str | list[str] | None = None,
        agent: str | list[str] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> dict[str, Any]:
        since_day, until_day, since_ts, until_ts, _span = _resolve_date_window(
            weeks * 7, start_date, end_date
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
            until_wt_clause = f"AND d.day < ${u_idx}::date"

        async with self.pool.acquire() as conn:
            # Weekly active users + distinct sessions from api_events (guaranteed zero double-counting)
            weekly_rows = await conn.fetch(
                f"""
                WITH weekly_api AS (
                    SELECT
                        date_trunc('week', e.occurred_at)::date AS week_start,
                        COUNT(DISTINCT e.user_identifier)::int AS wau,
                        COUNT(DISTINCT e.session_id)::int AS distinct_sessions,
                        COUNT(*) FILTER (WHERE e.event_type = 'api_request')::int AS requests,
                        COUNT(*) FILTER (WHERE e.event_type = 'api_error')::int AS errors
                    FROM api_events e
                    LEFT JOIN seats s
                        ON s.org_id = e.org_id AND s.user_identifier = e.user_identifier
                    WHERE e.org_id = $1 AND e.occurred_at >= $2 {until_e_clause} {team_e_clause} {agent_e_clause}
                    GROUP BY 1
                ),
                weekly_time AS (
                    SELECT
                        date_trunc('week', d.day)::date AS week_start,
                        COALESCE(SUM(d.active_time_seconds), 0)::float AS active_seconds,
                        COALESCE(SUM(d.session_count), 0)::int AS metric_sessions
                    FROM daily_user_stats d
                    LEFT JOIN seats s
                        ON s.org_id = d.org_id AND s.user_identifier = d.user_identifier
                    WHERE d.org_id = $1 AND d.day >= $2::date {until_wt_clause} {team_d_clause} {agent_d_clause}
                    GROUP BY 1
                )
                SELECT
                    COALESCE(a.week_start, t.week_start) AS week_start,
                    COALESCE(a.wau, 0)::int AS wau,
                    GREATEST(COALESCE(a.distinct_sessions, 0), COALESCE(t.metric_sessions, 0))::int AS sessions,
                    COALESCE(a.requests, 0)::int AS requests,
                    COALESCE(a.errors, 0)::int AS errors,
                    COALESCE(t.active_seconds, 0)::float AS active_seconds
                FROM weekly_api a
                FULL OUTER JOIN weekly_time t ON a.week_start = t.week_start
                ORDER BY week_start ASC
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

        weekly_out = []
        for r in weekly_rows:
            total_calls = r["requests"] + r["errors"]
            err_rate = round((r["errors"] / total_calls) * 100.0, 2) if total_calls > 0 else 0.0
            sessions_per_user = round(r["sessions"] / r["wau"], 1) if r["wau"] > 0 else 0.0
            weekly_out.append(
                {
                    "week_start": r["week_start"].isoformat(),
                    "wau": r["wau"],
                    "sessions": r["sessions"],
                    "sessions_per_user": sessions_per_user,
                    "active_hours": round(r["active_seconds"] / 3600.0, 1),
                    "requests": r["requests"],
                    "errors": r["errors"],
                    "error_rate_pct": err_rate,
                }
            )

        result: dict[str, Any] = {
            "weekly": weekly_out,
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
        result["insights"] = compute_adoption_insights(result)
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
        prev_since_day = since_day - timedelta(days=span_days)
        prev_since_ts = since_ts - timedelta(days=span_days)
        cutoff_dormant = now - timedelta(days=dormant_days)
        weeks = max(8, math.ceil(span_days / 7))
        weekly_since_ts = (until_ts or now) - timedelta(weeks=weeks)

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

        async with self.pool.acquire() as conn:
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
                    COALESCE(SUM(d.cost_usd), 0)::float AS total_cost_usd,
                    COALESCE(SUM(d.request_count), 0)::bigint AS total_requests,
                    COALESCE(SUM(d.error_count), 0)::bigint AS errors,
                    COALESCE(SUM(d.input_tokens), 0)::bigint AS input_tokens,
                    COALESCE(SUM(d.output_tokens), 0)::bigint AS output_tokens,
                    COALESCE(SUM(d.cache_read_tokens), 0)::bigint AS cache_read_tokens,
                    COALESCE(SUM(d.cache_creation_tokens), 0)::bigint AS cache_creation_tokens,
                    COALESCE(SUM(d.active_time_seconds), 0)::float AS active_time_seconds,
                    COALESCE(SUM(d.tool_calls), 0)::bigint AS tool_calls,
                    COALESCE(SUM(
                        CASE WHEN d.model <> '' THEN
                            d.cache_read_tokens * COALESCE(mp.input_per_1m - mp.cache_read_per_1m, 2.70) / 1000000.0
                        ELSE 0 END
                    ), 0)::float AS estimated_savings_usd
                FROM daily_user_stats d
                LEFT JOIN LATERAL (
                    SELECT input_per_1m, cache_read_per_1m
                    FROM model_pricing
                    WHERE lower(d.model) LIKE lower(model_pattern)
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
                    COUNT(DISTINCT session_id) FILTER (WHERE occurred_at >= $3)::int AS curr_sessions,
                    COUNT(DISTINCT session_id) FILTER (WHERE occurred_at >= $4 AND occurred_at < $3)::int AS prev_sessions,
                    COALESCE(AVG(duration_ms) FILTER (WHERE occurred_at >= $3 AND event_type = 'api_request'), 0)::float AS avg_latency_ms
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
                        occurred_at::date AS day,
                        COUNT(DISTINCT session_id)::int AS distinct_sessions
                    FROM api_events
                    WHERE org_id = $1 AND user_identifier = $2 AND occurred_at >= $3::timestamptz {agent_4} {f"AND occurred_at < (${4 + len(agent_extra)}::date + 1)::timestamptz" if until_day is not None else ""}
                    GROUP BY 1
                )
                SELECT
                    COALESCE(r.day, s.day) AS day,
                    COALESCE(r.cost_usd, 0)::float AS cost_usd,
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
                        date_trunc('week', occurred_at)::date AS week_start,
                        COUNT(DISTINCT session_id)::int AS distinct_sessions,
                        COUNT(*) FILTER (WHERE event_type = 'api_request')::int AS requests,
                        COUNT(*) FILTER (WHERE event_type = 'api_error')::int AS errors
                    FROM api_events
                    WHERE org_id = $1 AND user_identifier = $2 AND occurred_at >= $3 {agent_4} {ut_4}
                    GROUP BY 1
                ),
                weekly_rollup AS (
                    SELECT
                        date_trunc('week', day)::date AS week_start,
                        COALESCE(SUM(cost_usd), 0)::float AS cost_usd,
                        COALESCE(SUM(active_time_seconds), 0)::float AS active_seconds,
                        COALESCE(SUM(session_count), 0)::int AS metric_sessions
                    FROM daily_user_stats
                    WHERE org_id = $1 AND user_identifier = $2 AND day >= $3::date {agent_4} {f"AND day < ${4 + len(agent_extra)}::date" if until_ts is not None else ""}
                    GROUP BY 1
                )
                SELECT
                    COALESCE(a.week_start, r.week_start) AS week_start,
                    GREATEST(COALESCE(a.distinct_sessions, 0), COALESCE(r.metric_sessions, 0))::int AS sessions,
                    COALESCE(a.requests, 0)::int AS requests,
                    COALESCE(a.errors, 0)::int AS errors,
                    COALESCE(r.cost_usd, 0)::float AS cost_usd,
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
            "days": days,
            "summary": {
                "total_cost_usd": round(curr_cost, 2),
                "prev_cost_usd": round(prev_cost, 2),
                "cost_change_pct": _pct_change(curr_cost, prev_cost),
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
                "estimated_savings_usd": round(curr_stats["estimated_savings_usd"], 2),
                "errors": curr_stats["errors"],
                "error_rate_pct": error_rate_pct,
                "avg_latency_ms": round(api_summary["avg_latency_ms"], 0),
                "tool_calls": curr_stats["tool_calls"],
            },
            "daily": [
                {
                    "day": r["day"].isoformat(),
                    "cost_usd": round(r["cost_usd"], 2),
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
                    "cost_usd": round(r["cost_usd"], 2),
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
                    "cost_usd": round(r["cost_usd"], 2),
                    "total_tokens": r["total_tokens"],
                }
                for r in by_model_rows
            ],
            "surfaces": [
                {
                    "surface": r["client_surface"],
                    "requests": r["requests"],
                    "cost_usd": round(r["cost_usd"], 2),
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

        async with self.pool.acquire() as conn:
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
        async with self.pool.acquire() as conn:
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

    async def list_ingest_keys(
        self,
        org_id: UUID,
        *,
        include_revoked: bool = False,
        days: int = 30,
    ) -> list[dict[str, Any]]:
        now = datetime.now(UTC)
        since_day = (now - timedelta(days=days)).date()
        day_24h = (now - timedelta(days=1)).date()
        day_7d = (now - timedelta(days=7)).date()
        day_30d = (now - timedelta(days=30)).date()
        stale_cutoff = now - timedelta(days=14)
        revoked_clause = "" if include_revoked else "AND k.revoked_at IS NULL"

        async with self.pool.acquire() as conn:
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

            if r["revoked_at"] is not None:
                key_status = "revoked"
            elif r["last_used_at"] is None:
                key_status = "unused"
            elif r["last_used_at"] < stale_cutoff:
                key_status = "stale"
            else:
                key_status = "active"

            out.append(
                {
                    "id": str(r["id"]),
                    "name": r["name"],
                    "key_prefix": r["key_prefix"],
                    "default_team": r["default_team"],
                    "status": key_status,
                    "created_at": r["created_at"].isoformat(),
                    "first_used_at": r["first_used_at"].isoformat() if r["first_used_at"] else None,
                    "last_used_at": r["last_used_at"].isoformat() if r["last_used_at"] else None,
                    "revoked_at": r["revoked_at"].isoformat() if r["revoked_at"] else None,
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
        since_day = (now - timedelta(days=days)).date()
        stale_cutoff = now - timedelta(days=14)

        async with self.pool.acquire() as conn:
            key_row = await conn.fetchrow(
                """
                SELECT
                    id, name, key_prefix, default_team,
                    created_at, first_used_at, last_used_at, revoked_at,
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

        if key_row["revoked_at"] is not None:
            key_status = "revoked"
        elif key_row["last_used_at"] is None:
            key_status = "unused"
        elif key_row["last_used_at"] < stale_cutoff:
            key_status = "stale"
        else:
            key_status = "active"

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
                "status": key_status,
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
    ) -> None:
        """Persist an in-app audit log entry."""
        payload = json.dumps(changes or {})
        async with self.pool.acquire() as conn:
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
        _since_day, _until_day, since_ts, until_ts, _span = _resolve_date_window(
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

        async with self.pool.acquire() as conn:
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
                    COUNT(*)::int AS cnt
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
        for r in summary_rows:
            cat = str(r["category"])
            cnt = int(r["cnt"])
            by_category[cat] = by_category.get(cat, 0) + cnt
            total_changes += cnt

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
        latest_change_at = entries[0]["occurred_at"] if entries else None

        return {
            "days": days,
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
    ) -> dict[str, Any]:
        """Return OTLP-native deep analytics: Productivity (LOC/Commits/PRs),
        MCP Server analytics, Session Depth distribution, Time-of-Day Cadence Heatmap,
        and Adoption Maturity Cohorts (Power / Regular / Casual / Dormant).
        """
        since_day, until_day, since_ts, until_ts, span_days = _resolve_date_window(
            days, start_date, end_date
        )
        team_vals = _normalize_filter_values(team)
        agent_vals = _normalize_filter_values(agent)

        async with self.pool.acquire() as conn:
            # 1. Productivity metrics (loc_added, loc_removed, commits, prs) from activity_metrics
            prod_params: list[Any] = [org_id, since_ts]
            prod_team_f = _sql_in_clause("team_name", team_vals, prod_params)
            prod_agent_f = _sql_in_clause("agent_type", agent_vals, prod_params)
            prod_until_f = ""
            if until_ts is not None:
                prod_params.append(until_ts)
                prod_until_f = f"AND occurred_at < ${len(prod_params)}"

            prod_daily_rows = await conn.fetch(
                f"""
                SELECT
                    DATE(occurred_at AT TIME ZONE 'UTC') AS day,
                    COALESCE(SUM(value) FILTER (WHERE metric_name = 'loc_added'), 0) AS loc_added,
                    COALESCE(SUM(value) FILTER (WHERE metric_name = 'loc_removed'), 0) AS loc_removed,
                    COALESCE(SUM(value) FILTER (WHERE metric_name = 'commits'), 0) AS commits,
                    COALESCE(SUM(value) FILTER (WHERE metric_name = 'prs'), 0) AS prs
                FROM activity_metrics
                WHERE org_id = $1
                  AND occurred_at >= $2
                  {prod_until_f}
                  {prod_team_f}
                  {prod_agent_f}
                  AND metric_name IN ('loc_added', 'loc_removed', 'commits', 'prs')
                GROUP BY 1
                ORDER BY 1 ASC
                """,
                *prod_params,
            )

            prod_team_rows = await conn.fetch(
                f"""
                SELECT
                    team_name,
                    COALESCE(SUM(value) FILTER (WHERE metric_name = 'loc_added'), 0) AS loc_added,
                    COALESCE(SUM(value) FILTER (WHERE metric_name = 'loc_removed'), 0) AS loc_removed,
                    COALESCE(SUM(value) FILTER (WHERE metric_name = 'commits'), 0) AS commits,
                    COALESCE(SUM(value) FILTER (WHERE metric_name = 'prs'), 0) AS prs
                FROM activity_metrics
                WHERE org_id = $1
                  AND occurred_at >= $2
                  {prod_until_f}
                  {prod_team_f}
                  {prod_agent_f}
                  AND metric_name IN ('loc_added', 'loc_removed', 'commits', 'prs')
                GROUP BY team_name
                ORDER BY loc_added DESC
                """,
                *prod_params,
            )

            # 2. MCP Server analytics from tool_events (MCP:<server> and mcp__<server>__<tool>)
            mcp_params: list[Any] = [org_id, since_ts]
            mcp_team_f = _sql_in_clause("team_name", team_vals, mcp_params)
            mcp_agent_f = _sql_in_clause("agent_type", agent_vals, mcp_params)
            mcp_until_f = ""
            if until_ts is not None:
                mcp_params.append(until_ts)
                mcp_until_f = f"AND occurred_at < ${len(mcp_params)}"

            total_tools_row = await conn.fetchrow(
                f"""
                SELECT COUNT(*) AS total_tool_calls
                FROM tool_events
                WHERE org_id = $1 AND occurred_at >= $2 {mcp_until_f} {mcp_team_f} {mcp_agent_f}
                """,
                *mcp_params,
            )

            mcp_rows = await conn.fetch(
                f"""
                WITH parsed_mcp AS (
                    SELECT
                        CASE
                            WHEN tool_name ILIKE 'MCP:%' THEN LOWER(SPLIT_PART(SUBSTRING(tool_name FROM 5), ':', 1))
                            WHEN tool_name ILIKE 'mcp__%' THEN LOWER(SPLIT_PART(SUBSTRING(tool_name FROM 6), '__', 1))
                            ELSE NULL
                        END AS server_name,
                        user_identifier,
                        decision,
                        success,
                        duration_ms
                    FROM tool_events
                    WHERE org_id = $1
                      AND occurred_at >= $2
                      {mcp_until_f}
                      {mcp_team_f}
                      {mcp_agent_f}
                      AND (tool_name ILIKE 'MCP:%' OR tool_name ILIKE 'mcp__%')
                )
                SELECT
                    server_name,
                    COUNT(*) AS calls,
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
                *mcp_params,
            )

            # 3. Session depth & duration distribution from api_events
            sess_params: list[Any] = [org_id, since_ts]
            sess_team_f = _sql_in_clause("team_name", team_vals, sess_params)
            sess_agent_f = _sql_in_clause("agent_type", agent_vals, sess_params)
            sess_until_f = ""
            if until_ts is not None:
                sess_params.append(until_ts)
                sess_until_f = f"AND occurred_at < ${len(sess_params)}"

            sess_summary_row = await conn.fetchrow(
                f"""
                WITH per_session AS (
                    SELECT
                        session_id,
                        COUNT(*) AS turns,
                        COALESCE(SUM(cost_usd), 0) AS cost_usd,
                        COALESCE(SUM(input_tokens + output_tokens + cache_read_tokens + cache_creation_tokens), 0) AS tokens,
                        EXTRACT(EPOCH FROM (MAX(occurred_at) - MIN(occurred_at))) / 60.0 AS duration_min
                    FROM api_events
                    WHERE org_id = $1
                      AND occurred_at >= $2
                      AND event_type = 'api_request'
                      AND session_id IS NOT NULL
                      AND session_id <> ''
                      AND session_id <> 'unknown'
                      {sess_until_f}
                      {sess_team_f}
                      {sess_agent_f}
                    GROUP BY session_id
                )
                SELECT
                    COUNT(*) AS total_sessions,
                    COALESCE(AVG(turns), 0) AS avg_turns,
                    COALESCE(PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY turns), 0) AS median_turns,
                    COALESCE(PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY turns), 0) AS p90_turns,
                    COALESCE(AVG(cost_usd), 0) AS avg_cost_usd,
                    COALESCE(AVG(tokens), 0) AS avg_tokens,
                    COALESCE(AVG(duration_min), 0) AS avg_duration_min
                FROM per_session
                """,
                *sess_params,
            )

            sess_bucket_rows = await conn.fetch(
                f"""
                WITH per_session AS (
                    SELECT
                        session_id,
                        COUNT(*) AS turns,
                        COALESCE(SUM(cost_usd), 0) AS cost_usd
                    FROM api_events
                    WHERE org_id = $1
                      AND occurred_at >= $2
                      AND event_type = 'api_request'
                      AND session_id IS NOT NULL
                      AND session_id <> ''
                      AND session_id <> 'unknown'
                      {sess_until_f}
                      {sess_team_f}
                      {sess_agent_f}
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
                        cost_usd
                    FROM per_session
                )
                SELECT
                    bucket,
                    sort_order,
                    COUNT(*) AS sessions,
                    COALESCE(AVG(cost_usd), 0) AS avg_cost_usd
                FROM bucketed
                GROUP BY bucket, sort_order
                ORDER BY sort_order ASC
                """,
                *sess_params,
            )

            # 4. Time-of-Day x Day-of-Week Activity Cadence Heatmap (configured timezone)
            tz_name = timezone or "UTC"
            hm_params = [*sess_params, tz_name]
            tz_idx = len(hm_params)
            heatmap_rows = await conn.fetch(
                f"""
                SELECT
                    EXTRACT(DOW FROM occurred_at AT TIME ZONE ${tz_idx})::INT AS dow,
                    EXTRACT(HOUR FROM occurred_at AT TIME ZONE ${tz_idx})::INT AS hour,
                    COUNT(*) AS requests,
                    COUNT(DISTINCT user_identifier) AS active_users
                FROM api_events
                WHERE org_id = $1
                  AND occurred_at >= $2
                  AND event_type = 'api_request'
                  {sess_until_f}
                  {sess_team_f}
                  {sess_agent_f}
                GROUP BY 1, 2
                ORDER BY 1, 2
                """,
                *hm_params,
            )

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

            # 6. Reasoning / Thinking Token Split (api_events)
            reasoning_rows = await conn.fetch(
                f"""
                SELECT
                    model,
                    agent_type,
                    COALESCE(SUM(reasoning_tokens), 0) AS reasoning_tokens,
                    COALESCE(SUM(output_tokens), 0) AS output_tokens,
                    COUNT(*) AS requests,
                    COUNT(*) FILTER (WHERE reasoning_tokens > 0) AS reasoning_requests
                FROM api_events
                WHERE org_id = $1
                  AND occurred_at >= $2
                  AND event_type = 'api_request'
                  {sess_until_f}
                  {sess_team_f}
                  {sess_agent_f}
                GROUP BY model, agent_type
                ORDER BY reasoning_tokens DESC, output_tokens DESC
                LIMIT 15
                """,
                *sess_params,
            )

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
                FROM api_events
                WHERE org_id = $1
                  AND occurred_at >= $2
                  AND event_type = 'api_request'
                  {sess_until_f}
                  {sess_team_f}
                  {sess_agent_f}
                GROUP BY 1, 2, 3
                ORDER BY agent_type ASC, active_users DESC, requests DESC
                LIMIT 40
                """,
                *sess_params,
            )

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
                FROM api_events
                WHERE org_id = $1
                  AND occurred_at >= $2
                  {sess_until_f}
                  {sess_team_f}
                  {sess_agent_f}
                """,
                *sess_params,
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
                FROM api_events
                WHERE org_id = $1
                  AND occurred_at >= $2
                  {sess_until_f}
                  {sess_team_f}
                  {sess_agent_f}
                GROUP BY model, agent_type
                ORDER BY requests DESC, errors DESC
                LIMIT 25
                """,
                *sess_params,
            )

            # 9. Model Right-Sizing / Cost Optimization Score (frontier models on 1-2 turn sessions)
            right_sizing_rows = await conn.fetch(
                f"""
                WITH frontier_sessions AS (
                    SELECT
                        session_id,
                        model,
                        agent_type,
                        COUNT(*) AS turns,
                        COALESCE(SUM(cost_usd), 0) AS cost_usd
                    FROM api_events
                    WHERE org_id = $1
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
                      {sess_until_f}
                      {sess_team_f}
                      {sess_agent_f}
                    GROUP BY session_id, model, agent_type
                )
                SELECT
                    model,
                    agent_type,
                    COUNT(*) AS total_sessions,
                    COUNT(*) FILTER (WHERE turns <= 2) AS short_sessions,
                    COALESCE(SUM(cost_usd) FILTER (WHERE turns <= 2), 0) AS short_cost_usd
                FROM frontier_sessions
                GROUP BY model, agent_type
                ORDER BY short_cost_usd DESC, short_sessions DESC
                LIMIT 15
                """,
                *sess_params,
            )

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
                FROM tool_events
                WHERE org_id = $1
                  AND occurred_at >= $2
                  {mcp_until_f}
                  {mcp_team_f}
                  {mcp_agent_f}
                GROUP BY tool_name
                ORDER BY failure_count DESC, p95_duration_ms DESC, calls DESC
                LIMIT 25
                """,
                *mcp_params,
            )

        # Format Productivity
        total_loc_added = sum(int(r["loc_added"] or 0) for r in prod_daily_rows)
        total_loc_removed = sum(int(r["loc_removed"] or 0) for r in prod_daily_rows)
        total_commits = sum(int(r["commits"] or 0) for r in prod_daily_rows)
        total_prs = sum(int(r["prs"] or 0) for r in prod_daily_rows)
        net_loc = total_loc_added - total_loc_removed
        loc_per_commit = round(total_loc_added / total_commits, 1) if total_commits > 0 else 0.0

        # Format MCP Servers
        total_tool_calls = int(total_tools_row["total_tool_calls"] or 0) if total_tools_row else 0
        total_mcp_calls = sum(int(r["calls"] or 0) for r in mcp_rows)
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

        # Format Reasoning / Thinking Token Split
        total_reasoning_tok = sum(int(r["reasoning_tokens"] or 0) for r in reasoning_rows)
        total_output_tok = sum(int(r["output_tokens"] or 0) for r in reasoning_rows)
        total_reasoning_reqs = sum(int(r["reasoning_requests"] or 0) for r in reasoning_rows)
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

        # Format Model Right-Sizing / Cost Optimization Score
        month_scale = 30.0 / max(span_days, 1)
        rs_total_sessions = sum(int(r["total_sessions"] or 0) for r in right_sizing_rows)
        rs_short_sessions = sum(int(r["short_sessions"] or 0) for r in right_sizing_rows)
        rs_short_cost = sum(float(r["short_cost_usd"] or 0.0) for r in right_sizing_rows)
        rs_est_savings = round(rs_short_cost * 0.70 * month_scale, 2)
        rs_candidates = [
            {
                "model": str(r["model"]),
                "agent_type": str(r["agent_type"]),
                "total_sessions": int(r["total_sessions"] or 0),
                "short_sessions": int(r["short_sessions"] or 0),
                "short_cost_usd": round(float(r["short_cost_usd"] or 0.0), 2),
                "estimated_monthly_savings_usd": round(
                    float(r["short_cost_usd"] or 0.0) * 0.70 * month_scale, 2
                ),
            }
            for r in right_sizing_rows
            if int(r["short_sessions"] or 0) > 0
        ]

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

        return {
            "days": span_days,
            "productivity": {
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
                        "team_name": str(r["team_name"]),
                        "loc_added": int(r["loc_added"] or 0),
                        "loc_removed": int(r["loc_removed"] or 0),
                        "net_loc": int(r["loc_added"] or 0) - int(r["loc_removed"] or 0),
                        "commits": int(r["commits"] or 0),
                        "prs": int(r["prs"] or 0),
                    }
                    for r in prod_team_rows
                ],
            },
            "mcp": {
                "summary": {
                    "total_mcp_calls": total_mcp_calls,
                    "total_tool_calls": total_tool_calls,
                    "mcp_share_pct": mcp_share_pct,
                    "unique_servers": len(mcp_servers),
                },
                "servers": mcp_servers,
            },
            "session_depth": {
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
                        "avg_cost_usd": round(float(r["avg_cost_usd"] or 0.0), 4),
                    }
                    for r in sess_bucket_rows
                ],
            },
            "heatmap": {
                "timezone": tz_name,
                "cells": heatmap_cells,
                "peak_dow": peak_cell["dow"] if peak_cell else None,
                "peak_hour": peak_cell["hour"] if peak_cell else None,
                "peak_requests": peak_cell["requests"] if peak_cell else 0,
            },
            "cohorts": {
                "total_seats": total_seats,
                "summary": cohort_summary,
                "by_team": cohort_by_team,
            },
            "reasoning": {
                "summary": {
                    "total_reasoning_tokens": total_reasoning_tok,
                    "total_output_tokens": total_output_tok,
                    "reasoning_share_pct": reasoning_share_pct,
                    "requests_with_reasoning": total_reasoning_reqs,
                },
                "by_model": reasoning_by_model,
            },
            "client_versions": client_versions,
            "latency_reliability": {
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
            },
            "right_sizing": {
                "summary": {
                    "frontier_total_sessions": rs_total_sessions,
                    "frontier_short_sessions": rs_short_sessions,
                    "short_session_pct": (
                        round((rs_short_sessions / rs_total_sessions) * 100.0, 1)
                        if rs_total_sessions > 0
                        else 0.0
                    ),
                    "frontier_short_cost_usd": round(rs_short_cost, 2),
                    "estimated_monthly_savings_usd": rs_est_savings,
                },
                "candidates": rs_candidates,
            },
            "tool_hotspots": tool_hotspots,
        }

    # ── Application Settings ──────────────────────────────────────────────────

    async def get_app_settings(self, org_id: UUID) -> dict[str, Any]:
        """Return workspace-scoped application settings (localization & defaults)."""
        async with self.pool.acquire() as conn:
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
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Persist validated application settings for an organization and return (before, after)."""
        async with self.pool.acquire() as conn:
            prev_row = await conn.fetchrow(
                "SELECT name, app_settings FROM organizations WHERE id = $1",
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
