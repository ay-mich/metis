from __future__ import annotations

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
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        cutoff_7d = now - timedelta(days=7)
        cutoff_30d = now - timedelta(days=30)
        cutoff_dormant = now - timedelta(days=dormant_days)
        since_day = (now - timedelta(days=days)).date()

        async with self.pool.acquire() as conn:
            team_filter = "AND s.team_name = $4" if team else ""
            params: list[Any] = [org_id, since_day, cutoff_dormant]
            if team:
                params.append(team)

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
                    WHERE org_id = $1 AND day >= $2
                    GROUP BY user_identifier
                ),
                distinct_sessions AS (
                    SELECT
                        user_identifier,
                        COUNT(DISTINCT session_id) AS session_count
                    FROM api_events
                    WHERE org_id = $1 AND occurred_at >= $2::timestamptz
                    GROUP BY user_identifier
                )
                SELECT
                    s.user_identifier,
                    COALESCE(s.display_name, s.user_identifier) AS display_name,
                    s.team_name,
                    s.is_licensed,
                    s.monthly_seat_cost::float AS monthly_seat_cost,
                    s.first_seen_at,
                    s.last_seen_at,
                    COALESCE(ps.requests, 0)::int AS requests,
                    COALESCE(ds.session_count, 0)::int AS sessions,
                    COALESCE(ps.cost_usd, 0)::float AS cost_usd,
                    COALESCE(ps.active_time_seconds, 0)::float AS active_time_seconds,
                    COALESCE(ps.total_tokens, 0)::bigint AS total_tokens,
                    (s.last_seen_at IS NULL OR s.last_seen_at < $3) AS is_dormant
                FROM seats s
                LEFT JOIN period_stats ps ON ps.user_identifier = s.user_identifier
                LEFT JOIN distinct_sessions ds ON ds.user_identifier = s.user_identifier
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
        self, org_id: UUID, days: int = 30, team: str | None = None
    ) -> dict[str, Any]:
        since_day = (datetime.now(UTC) - timedelta(days=days)).date()
        team_clause = "AND team_name = $3" if team else ""
        params: list[Any] = [org_id, since_day] + ([team] if team else [])

        async with self.pool.acquire() as conn:
            totals = await conn.fetchrow(
                f"""
                SELECT
                    COALESCE(SUM(cost_usd), 0)::float AS total_cost_usd,
                    COALESCE(SUM(request_count), 0)::bigint AS total_requests,
                    COALESCE(SUM(input_tokens), 0)::bigint AS input_tokens,
                    COALESCE(SUM(output_tokens), 0)::bigint AS output_tokens,
                    COALESCE(SUM(cache_read_tokens), 0)::bigint AS cache_read_tokens,
                    COALESCE(SUM(cache_creation_tokens), 0)::bigint AS cache_creation_tokens
                FROM daily_user_stats
                WHERE org_id = $1 AND day >= $2 AND model <> '' {team_clause}
                """,
                *params,
            )

            daily_rows = await conn.fetch(
                f"""
                SELECT
                    day,
                    COALESCE(SUM(cost_usd), 0)::float AS cost_usd,
                    COALESCE(SUM(input_tokens), 0)::bigint AS input_tokens,
                    COALESCE(SUM(output_tokens), 0)::bigint AS output_tokens,
                    COALESCE(SUM(cache_read_tokens), 0)::bigint AS cache_read_tokens,
                    COALESCE(SUM(cache_creation_tokens), 0)::bigint AS cache_creation_tokens
                FROM daily_user_stats
                WHERE org_id = $1 AND day >= $2 AND model <> '' {team_clause}
                GROUP BY day
                ORDER BY day ASC
                """,
                *params,
            )

            by_model_rows = await conn.fetch(
                f"""
                SELECT
                    model,
                    COALESCE(SUM(request_count), 0)::bigint AS requests,
                    COALESCE(SUM(cost_usd), 0)::float AS cost_usd,
                    COALESCE(SUM(input_tokens), 0)::bigint AS input_tokens,
                    COALESCE(SUM(output_tokens), 0)::bigint AS output_tokens,
                    COALESCE(SUM(cache_read_tokens), 0)::bigint AS cache_read_tokens,
                    COALESCE(SUM(cache_creation_tokens), 0)::bigint AS cache_creation_tokens
                FROM daily_user_stats
                WHERE org_id = $1 AND day >= $2 AND model <> '' {team_clause}
                GROUP BY model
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
                    {"AND COALESCE(s.team_name, d.team_name) = $3" if team else ""}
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
                    {"AND COALESCE(s.team_name, d.team_name) = $3" if team else ""}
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
        self, org_id: UUID, days: int = 30, team: str | None = None
    ) -> dict[str, Any]:
        since_day = (datetime.now(UTC) - timedelta(days=days)).date()
        team_clause = "AND d.team_name = $3" if team else ""
        params: list[Any] = [org_id, since_day] + ([team] if team else [])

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
                LEFT JOIN LATERAL (
                    SELECT input_per_1m, cache_read_per_1m
                    FROM model_pricing
                    WHERE lower(d.model) LIKE lower(model_pattern)
                    LIMIT 1
                ) mp ON TRUE
                WHERE d.org_id = $1 AND d.day >= $2 AND d.model <> '' {team_clause}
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
                WHERE d.org_id = $1 AND d.day >= $2 AND d.model <> '' {team_clause}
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
                    {"AND COALESCE(s.team_name, d.team_name) = $3" if team else ""}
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
        self, org_id: UUID, weeks: int = 8, team: str | None = None
    ) -> dict[str, Any]:
        since_ts = datetime.now(UTC) - timedelta(weeks=weeks)
        since_day = since_ts.date()
        team_clause = "AND team_name = $3" if team else ""
        params_day: list[Any] = [org_id, since_day] + ([team] if team else [])
        params_ts: list[Any] = [org_id, since_ts] + ([team] if team else [])

        async with self.pool.acquire() as conn:
            # Weekly active users + distinct sessions from api_events (guaranteed zero double-counting)
            weekly_rows = await conn.fetch(
                f"""
                WITH weekly_api AS (
                    SELECT
                        date_trunc('week', occurred_at)::date AS week_start,
                        COUNT(DISTINCT user_identifier)::int AS wau,
                        COUNT(DISTINCT session_id)::int AS distinct_sessions,
                        COUNT(*) FILTER (WHERE event_type = 'api_request')::int AS requests,
                        COUNT(*) FILTER (WHERE event_type = 'api_error')::int AS errors
                    FROM api_events
                    WHERE org_id = $1 AND occurred_at >= $2 {team_clause}
                    GROUP BY 1
                ),
                weekly_time AS (
                    SELECT
                        date_trunc('week', day)::date AS week_start,
                        COALESCE(SUM(active_time_seconds), 0)::float AS active_seconds,
                        COALESCE(SUM(session_count), 0)::int AS metric_sessions
                    FROM daily_user_stats
                    WHERE org_id = $1 AND day >= $2::date {team_clause}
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
                    client_surface,
                    COUNT(DISTINCT user_identifier)::int AS users,
                    COALESCE(SUM(request_count), 0)::bigint AS requests
                FROM daily_user_stats
                WHERE org_id = $1 AND day >= $2 AND model <> '' {team_clause}
                GROUP BY client_surface
                ORDER BY requests DESC
                """,
                *params_day,
            )

            tool_rows = await conn.fetch(
                f"""
                SELECT
                    tool_name,
                    COUNT(*)::int AS calls,
                    COUNT(*) FILTER (WHERE decision = 'accept')::int AS accepted,
                    COUNT(*) FILTER (WHERE decision = 'reject')::int AS rejected,
                    COUNT(*) FILTER (WHERE success IS TRUE)::int AS succeeded,
                    COALESCE(AVG(duration_ms), 0)::float AS avg_duration_ms
                FROM tool_events
                WHERE org_id = $1 AND occurred_at >= $2 {team_clause}
                GROUP BY tool_name
                ORDER BY calls DESC
                LIMIT 15
                """,
                *params_ts,
            )

            error_rows = await conn.fetch(
                f"""
                SELECT
                    COALESCE(error_type, 'unknown') AS error_type,
                    COUNT(*)::int AS count
                FROM api_events
                WHERE org_id = $1 AND occurred_at >= $2 AND event_type = 'api_error' {team_clause}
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

    async def list_ingest_keys(self, org_id: UUID) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT id, name, key_prefix, default_team, last_used_at, created_at
                FROM ingest_keys
                WHERE org_id = $1 AND revoked_at IS NULL
                ORDER BY created_at DESC
                """,
                org_id,
            )
        return [
            {
                "id": str(r["id"]),
                "name": r["name"],
                "key_prefix": r["key_prefix"],
                "default_team": r["default_team"],
                "last_used_at": r["last_used_at"].isoformat() if r["last_used_at"] else None,
                "created_at": r["created_at"].isoformat(),
            }
            for r in rows
        ]
