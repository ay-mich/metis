from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import asyncpg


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
        team: str | None = None,
        agent: str | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        cutoff_7d = now - timedelta(days=7)
        cutoff_30d = now - timedelta(days=30)
        cutoff_dormant = now - timedelta(days=dormant_days)
        since_day = (now - timedelta(days=days)).date()

        async with self.pool.acquire() as conn:
            params: list[Any] = [org_id, since_day, cutoff_dormant]
            team_filter = ""
            if team:
                params.append(team)
                team_filter = f"AND s.team_name = ${len(params)}"
            agent_filter = ""
            if agent:
                params.append(agent)
                agent_filter = f"AND agent_type = ${len(params)}"

            if agent:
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
                    WHERE org_id = $1 AND day >= $2 {agent_filter}
                    GROUP BY user_identifier
                ),
                distinct_sessions AS (
                    SELECT
                        user_identifier,
                        COUNT(DISTINCT session_id) AS session_count
                    FROM api_events
                    WHERE org_id = $1 AND occurred_at >= $2::timestamptz {agent_filter}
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

        return {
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
        team: str | None = None,
        agent: str | None = None,
    ) -> dict[str, Any]:
        since_day = (datetime.now(UTC) - timedelta(days=days)).date()
        params: list[Any] = [org_id, since_day]
        team_join_clause = ""
        if team:
            params.append(team)
            team_idx = len(params)
            team_join_clause = f"AND COALESCE(s.team_name, d.team_name) = ${team_idx}"
        agent_d_clause = ""
        if agent:
            params.append(agent)
            agent_idx = len(params)
            agent_d_clause = f"AND d.agent_type = ${agent_idx}"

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
                WHERE d.org_id = $1 AND d.day >= $2 AND d.model <> '' {team_join_clause} {agent_d_clause}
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
                WHERE d.org_id = $1 AND d.day >= $2 AND d.model <> '' {team_join_clause} {agent_d_clause}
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
                WHERE d.org_id = $1 AND d.day >= $2 AND d.model <> '' {team_join_clause} {agent_d_clause}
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
                WHERE d.org_id = $1 AND d.day >= $2 AND d.model <> ''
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
                WHERE d.org_id = $1 AND d.day >= $2 AND d.model <> ''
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

        return {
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

    async def get_cache_efficiency(
        self,
        org_id: UUID,
        days: int = 30,
        team: str | None = None,
        agent: str | None = None,
    ) -> dict[str, Any]:
        since_day = (datetime.now(UTC) - timedelta(days=days)).date()
        params: list[Any] = [org_id, since_day]
        team_join_clause = ""
        if team:
            params.append(team)
            team_idx = len(params)
            team_join_clause = f"AND COALESCE(s.team_name, d.team_name) = ${team_idx}"
        agent_clause = ""
        if agent:
            params.append(agent)
            agent_clause = f"AND d.agent_type = ${len(params)}"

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
                WHERE d.org_id = $1 AND d.day >= $2 AND d.model <> '' {team_join_clause} {agent_clause}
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
                WHERE d.org_id = $1 AND d.day >= $2 AND d.model <> '' {team_join_clause} {agent_clause}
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
                WHERE d.org_id = $1 AND d.day >= $2 AND d.model <> ''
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

        return {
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

    async def get_weekly_adoption(
        self,
        org_id: UUID,
        weeks: int = 8,
        team: str | None = None,
        agent: str | None = None,
    ) -> dict[str, Any]:
        since_ts = datetime.now(UTC) - timedelta(weeks=weeks)
        since_day = since_ts.date()
        params_day: list[Any] = [org_id, since_day]
        params_ts: list[Any] = [org_id, since_ts]
        team_e_clause = ""
        team_d_clause = ""
        if team:
            params_day.append(team)
            params_ts.append(team)
            team_idx = len(params_ts)
            team_e_clause = f"AND COALESCE(s.team_name, e.team_name) = ${team_idx}"
            team_d_clause = f"AND COALESCE(s.team_name, d.team_name) = ${team_idx}"
        agent_e_clause = ""
        agent_d_clause = ""
        if agent:
            params_day.append(agent)
            params_ts.append(agent)
            agent_idx = len(params_ts)
            agent_e_clause = f"AND e.agent_type = ${agent_idx}"
            agent_d_clause = f"AND d.agent_type = ${agent_idx}"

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
                    WHERE e.org_id = $1 AND e.occurred_at >= $2 {team_e_clause} {agent_e_clause}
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
                    WHERE d.org_id = $1 AND d.day >= $2::date {team_d_clause} {agent_d_clause}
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
                WHERE d.org_id = $1 AND d.day >= $2 AND d.model <> '' {team_d_clause} {agent_d_clause}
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
                WHERE e.org_id = $1 AND e.occurred_at >= $2 {team_e_clause} {agent_e_clause}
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
                WHERE e.org_id = $1 AND e.occurred_at >= $2 AND e.event_type = 'api_error' {team_e_clause} {agent_e_clause}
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

        return {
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

    async def get_user_detail(
        self,
        org_id: UUID,
        user_identifier: str,
        days: int = 30,
        dormant_days: int = 14,
        agent: str | None = None,
    ) -> dict[str, Any] | None:
        now = datetime.now(UTC)
        since_day = (now - timedelta(days=days)).date()
        prev_since_day = (now - timedelta(days=days * 2)).date()
        since_ts = now - timedelta(days=days)
        prev_since_ts = now - timedelta(days=days * 2)
        cutoff_dormant = now - timedelta(days=dormant_days)
        weeks = max(8, math.ceil(days / 7))
        weekly_since_ts = now - timedelta(weeks=weeks)
        agent_extra: list[Any] = [agent] if agent else []
        agent_4 = "AND agent_type = $4" if agent else ""
        agent_d_4 = "AND d.agent_type = $4" if agent else ""
        agent_5 = "AND agent_type = $5" if agent else ""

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
                WHERE d.org_id = $1 AND d.user_identifier = $2 AND d.day >= $3 {agent_d_4}
                """,
                org_id,
                user_identifier,
                since_day,
                *agent_extra,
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
                WHERE org_id = $1 AND user_identifier = $2 AND occurred_at >= $4 {agent_5}
                """,
                org_id,
                user_identifier,
                since_ts,
                prev_since_ts,
                *agent_extra,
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
                    WHERE org_id = $1 AND user_identifier = $2 AND day >= $3 {agent_4}
                    GROUP BY day
                ),
                daily_sessions AS (
                    SELECT
                        occurred_at::date AS day,
                        COUNT(DISTINCT session_id)::int AS distinct_sessions
                    FROM api_events
                    WHERE org_id = $1 AND user_identifier = $2 AND occurred_at >= $3::timestamptz {agent_4}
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
                    WHERE org_id = $1 AND user_identifier = $2 AND occurred_at >= $3 {agent_4}
                    GROUP BY 1
                ),
                weekly_rollup AS (
                    SELECT
                        date_trunc('week', day)::date AS week_start,
                        COALESCE(SUM(cost_usd), 0)::float AS cost_usd,
                        COALESCE(SUM(active_time_seconds), 0)::float AS active_seconds,
                        COALESCE(SUM(session_count), 0)::int AS metric_sessions
                    FROM daily_user_stats
                    WHERE org_id = $1 AND user_identifier = $2 AND day >= $3::date {agent_4}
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
            )

            by_model_rows = await conn.fetch(
                f"""
                SELECT
                    model,
                    COALESCE(SUM(request_count), 0)::bigint AS requests,
                    COALESCE(SUM(cost_usd), 0)::float AS cost_usd,
                    COALESCE(SUM(input_tokens + output_tokens + cache_read_tokens + cache_creation_tokens), 0)::bigint AS total_tokens
                FROM daily_user_stats
                WHERE org_id = $1 AND user_identifier = $2 AND day >= $3 AND model <> '' {agent_4}
                GROUP BY model
                ORDER BY cost_usd DESC
                """,
                org_id,
                user_identifier,
                since_day,
                *agent_extra,
            )

            surface_rows = await conn.fetch(
                f"""
                SELECT
                    client_surface,
                    COALESCE(SUM(request_count), 0)::bigint AS requests,
                    COALESCE(SUM(cost_usd), 0)::float AS cost_usd
                FROM daily_user_stats
                WHERE org_id = $1 AND user_identifier = $2 AND day >= $3 AND model <> '' {agent_4}
                GROUP BY client_surface
                ORDER BY requests DESC
                """,
                org_id,
                user_identifier,
                since_day,
                *agent_extra,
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
                WHERE org_id = $1 AND user_identifier = $2 AND occurred_at >= $3 {agent_4}
                GROUP BY tool_name
                ORDER BY calls DESC
                LIMIT 15
                """,
                org_id,
                user_identifier,
                since_ts,
                *agent_extra,
            )

            error_rows = await conn.fetch(
                f"""
                SELECT
                    COALESCE(error_type, 'unknown') AS error_type,
                    COUNT(*)::int AS count
                FROM api_events
                WHERE org_id = $1 AND user_identifier = $2 AND occurred_at >= $3 AND event_type = 'api_error' {agent_4}
                GROUP BY 1
                ORDER BY count DESC
                """,
                org_id,
                user_identifier,
                since_ts,
                *agent_extra,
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
    ) -> dict[str, Any] | None:
        cutoff_dormant = datetime.now(UTC) - timedelta(days=dormant_days)
        cleaned_display = (display_name or "").strip() or None if display_name_set else None
        cleaned_team = (team_name or "").strip() or "Unassigned" if team_name_set else None
        cleaned_cost = (
            round(max(0.0, float(monthly_seat_cost)), 2)
            if (monthly_seat_cost_set and monthly_seat_cost is not None)
            else None
        )

        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE seats
                SET
                    display_name = CASE WHEN $3::boolean THEN $4 ELSE display_name END,
                    team_name = CASE WHEN $5::boolean THEN $6 ELSE team_name END,
                    monthly_seat_cost = CASE WHEN $7::boolean THEN $8 ELSE monthly_seat_cost END,
                    is_licensed = CASE WHEN $9::boolean THEN $10 ELSE is_licensed END
                WHERE org_id = $1 AND user_identifier = $2
                RETURNING
                    user_identifier,
                    COALESCE(display_name, user_identifier) AS display_name,
                    team_name,
                    is_licensed,
                    monthly_seat_cost::float AS monthly_seat_cost,
                    first_seen_at,
                    last_seen_at,
                    (last_seen_at IS NULL OR last_seen_at < $11) AS is_dormant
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

        return {
            "user_identifier": row["user_identifier"],
            "display_name": row["display_name"],
            "team_name": row["team_name"],
            "is_licensed": row["is_licensed"],
            "monthly_seat_cost": round(row["monthly_seat_cost"], 2),
            "first_seen_at": row["first_seen_at"].isoformat() if row["first_seen_at"] else None,
            "last_seen_at": row["last_seen_at"].isoformat() if row["last_seen_at"] else None,
            "status": "dormant" if row["is_dormant"] else "active",
        }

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
