from __future__ import annotations

import json
import math
from contextlib import nullcontext
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

import asyncpg
from starlette.concurrency import run_in_threadpool

from metis.analytics.content_analysis import (
    INTENT_LABELS,
    LENGTH_BUCKETS,
    analyze_prompt_samples,
    classify_prompt_intent,
    count_sensitive_captures,
    has_code_context,
)
from metis.analytics.insights import (
    compute_adoption_insights,
    compute_cache_insights,
    compute_content_capture_insights,
    compute_mcp_insights,
    compute_platform_health_insights,
    compute_productivity_insights,
    compute_reliability_insights,
    compute_seat_insights,
    compute_spend_insights,
)
from metis.analytics.report_calendar import (
    SQL_ZONE,
    report_connection,
    report_midnight,
    report_rollup,
    report_zone,
)
from metis.config import settings
from metis.ingest.allowlist import REDACTED_CREDENTIAL_MARKER, redact_credential_text
from metis.ingest.genai_metrics import EXPORTER_METRIC_GROUPS
from metis.ingest.otlp import SCHEMA_OBSERVED_NAMES
from metis.platform_telemetry import sanitize_client_network, sanitize_user_agent
from metis.pricing import (
    lock_pricing_workspaces,
    matching_rate,
    workspace_pattern_match_sql,
)
from metis.tenant import tenant_connection


def _active_time_totals(rows: list[asyncpg.Record], start: date, end: date) -> tuple[float, float]:
    matched = [r for r in rows if start <= r["day"] <= end]
    return sum(r["measured"] for r in matched), sum(r["estimated"] for r in matched)


def _active_time_source(measured: float, estimated: float) -> str:
    if measured and estimated:
        return "mixed"
    if measured:
        return "measured"
    return "estimated" if estimated else "unavailable"

AdoptionInterval = Literal["day", "week", "month"]
InsightSection = Literal[
    "spend", "adoption", "productivity", "mcp", "reliability", "reliability_overview", "reliability_exporter",
]
ToolEventOutcome = Literal["all", "failed", "accepted", "rejected"]

_TOOL_EVENT_TEAM = "COALESCE(NULLIF(s.team_name, ''), NULLIF(e.team_name, ''), 'Unassigned')"
_TOOL_EVENT_ROSTER = "LEFT JOIN seats s ON s.org_id = e.org_id AND s.user_identifier = e.user_identifier"
_TOOL_EVENT_OUTCOME_FILTER = {
    "all": "",
    "failed": "AND e.success IS FALSE",
    "accepted": "AND e.decision = 'accept'",
    "rejected": "AND e.decision = 'reject'",
}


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
    timezone: str = "UTC",
) -> tuple[date, date, datetime, datetime, int]:
    """Return workspace calendar dates and an equivalent half-open UTC window."""
    today = datetime.now(report_zone(timezone)).date()
    if start_date is None:
        until_day = end_date or today
        since_day = _safe_date_sub(until_day, timedelta(days=days - 1))
    else:
        since_day = start_date
        until_day = max(start_date, end_date or today)
    since_ts = report_midnight(since_day, timezone)
    try:
        until_ts = report_midnight(until_day + timedelta(days=1), timezone)
    except OverflowError:
        until_ts = datetime.max.replace(tzinfo=UTC)
    return since_day, until_day, since_ts, until_ts, (until_day - since_day).days + 1


_CAPTURE_TEAM = "COALESCE(NULLIF(s.team_name, ''), NULLIF(cc.team_name, ''), 'Unassigned')"
_CAPTURE_FROM = (
    "FROM content_captures cc "
    "LEFT JOIN seats s ON s.org_id = cc.org_id AND s.user_identifier = cc.user_identifier"
)


# Both raw events and daily rollups use the workspace's configured week boundary.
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
            ("subscription_cost_count", "subscription_cost_count"),
        )
    )


def cost_coverage(row: Any) -> dict[str, int]:
    reported = int(row.get("reported_cost_count") or 0)
    estimated = int(row.get("estimated_cost_count") or 0)
    historical = int(row.get("historical_cost_count") or 0)
    subscription = int(row.get("subscription_cost_count") or 0)
    return {
        "reported": reported,
        "estimated": estimated,
        "historical": historical,
        "subscription": subscription,
        "unavailable": max(0, int(row.get("cost_requests") or 0) - reported - estimated - historical - subscription),
    }


def _seat_fee_ctes(
    *,
    user_clause: str = "",
    agent_clause: str = "",
    group_by_user: bool = True,
) -> str:
    """Build SQL CTEs resolving each user's configured workspace provider subscriptions."""
    distinct_cols = "user_identifier, agent_type" if group_by_user else "agent_type"
    sub_select_user = "dp.user_identifier," if group_by_user else ""
    sub_group = "GROUP BY dp.user_identifier" if group_by_user else ""
    default_seat_cost = float(DEFAULT_APP_SETTINGS["default_seat_cost_usd"])
    return f"""
        workspace_sub_meta AS (
            SELECT
                EXISTS(
                    SELECT 1 FROM workspace_provider_subscriptions WHERE org_id = $1
                ) AS has_provider_subs,
                COALESCE(
                    NULLIF((SELECT app_settings->>'default_seat_cost_usd' FROM organizations WHERE id = $1), '')::numeric(10, 2)::float,
                    {default_seat_cost}
                ) AS default_seat_cost_usd
        ),
        distinct_providers AS (
            SELECT DISTINCT {distinct_cols}
            FROM daily_user_stats
            WHERE org_id = $1 {user_clause} {agent_clause}
        ),
        user_provider_subs AS (
            SELECT
                {sub_select_user}
                COALESCE(SUM(wps.monthly_seat_cost_usd), 0)::float AS provider_seat_cost,
                COUNT(wps.agent_type)::int AS matched_sub_count,
                COALESCE(
                    json_agg(
                        json_build_object(
                            'agent_type', wps.agent_type,
                            'plan_name', wps.plan_name,
                            'monthly_seat_cost_usd', wps.monthly_seat_cost_usd::float,
                            'billing_cycle', wps.billing_cycle
                        )
                        ORDER BY wps.agent_type
                    ) FILTER (WHERE wps.agent_type IS NOT NULL),
                    '[]'::json
                )::text AS provider_subscriptions
            FROM distinct_providers dp
            JOIN workspace_provider_subscriptions wps
              ON wps.org_id = $1 AND wps.agent_type = dp.agent_type
            {sub_group}
        )"""


def _agent_seen_cte(agent_clause: str, user_clause: str = "") -> str:
    sources = " UNION ALL ".join(
        f"SELECT user_identifier, MIN(occurred_at) AS first_seen_at, "
        f"MAX(occurred_at) AS last_seen_at FROM {table} "
        f"WHERE org_id = $1 {agent_clause} {user_clause} GROUP BY user_identifier"
        for table in ("api_events", "tool_events", "activity_metrics")
    )
    return f""",
        agent_seen AS (
            SELECT user_identifier, MIN(first_seen_at) AS first_seen_at, MAX(last_seen_at) AS last_seen_at
            FROM ({sources}) AS sightings GROUP BY user_identifier
        )"""


def _effective_seat_fee_select(
    seat_alias: str = "s", sub_alias: str = "ups", meta_alias: str = "wsm"
) -> str:
    """Return SQL expressions for effective monthly seat fee, source, and breakdown."""
    return f"""
        {seat_alias}.custom_seat_cost_override,
        COALESCE({sub_alias}.provider_subscriptions, '[]') AS provider_subscriptions,
        CASE
            WHEN {seat_alias}.custom_seat_cost_override THEN {seat_alias}.monthly_seat_cost::float
            WHEN COALESCE({sub_alias}.matched_sub_count, 0) > 0 THEN COALESCE({sub_alias}.provider_seat_cost, 0)::float
            WHEN {meta_alias}.has_provider_subs THEN 0.0
            ELSE {meta_alias}.default_seat_cost_usd
        END AS monthly_seat_cost,
        CASE
            WHEN {seat_alias}.custom_seat_cost_override THEN 'custom_override'
            WHEN {meta_alias}.has_provider_subs THEN 'provider_subscription'
            ELSE 'workspace_default'
        END AS seat_cost_source"""


def _parse_provider_subs(raw: Any) -> list[dict[str, Any]]:
    if not raw:
        return []
    if isinstance(raw, str):
        return list(json.loads(raw))
    return list(raw)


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
        *,
        timezone: str = "UTC",
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        cutoff_7d = now - timedelta(days=7)
        cutoff_30d = now - timedelta(days=30)
        cutoff_60d = now - timedelta(days=60)
        cutoff_dormant = now - timedelta(days=dormant_days)
        since_day, until_day, since_ts, until_ts, _span_days = _resolve_date_window(
            days, start_date, end_date, timezone
        )
        team_vals = _normalize_filter_values(team)
        agent_vals = _normalize_filter_values(agent)

        async with report_connection(self.pool, org_id, timezone) as conn:
            params: list[Any] = [org_id, since_day, cutoff_dormant]
            team_filter = _sql_in_clause("s.team_name", team_vals, params)
            agent_filter = _sql_in_clause("agent_type", agent_vals, params)
            params.extend([until_day, until_ts, since_ts])
            until_day_param, until_ts_param, since_ts_param = (f"${i}" for i in range(len(params) - 2, len(params) + 1))
            stats = report_rollup(timezone, "$2::date", f"({until_day_param}::date + 1)", activity=True)

            if agent_vals:
                agent_seen_cte = _agent_seen_cte(agent_filter)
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
            params.extend([cutoff_60d.date(), cutoff_30d.date()])
            cutoff_60d_param = f"${len(params) - 1}::date"
            cutoff_30d_param = f"${len(params)}::date"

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
                    FROM {stats} AS daily_stats
                    WHERE org_id = $1 AND day >= $2 AND day <= {until_day_param} {agent_filter}
                    GROUP BY user_identifier
                ),
                prior_30d_active AS (
                    SELECT DISTINCT user_identifier
                    FROM daily_user_stats
                    WHERE org_id = $1
                      AND day >= {cutoff_60d_param}
                      AND day < {cutoff_30d_param}
                      AND (request_count > 0 OR tool_calls > 0 OR session_count > 0)
                      {agent_filter}
                ),
                distinct_sessions AS (
                    SELECT
                        user_identifier,
                        COUNT(DISTINCT NULLIF(NULLIF(session_id, ''), 'unknown')) AS session_count
                    FROM api_events
                    WHERE org_id = $1 AND occurred_at >= {since_ts_param} AND occurred_at < {until_ts_param} {agent_filter}
                    GROUP BY user_identifier
                ),
                {_seat_fee_ctes(agent_clause=agent_filter, group_by_user=True)}{agent_seen_cte}
                SELECT
                    s.user_identifier,
                    COALESCE(s.display_name, s.user_identifier) AS display_name,
                    s.team_name,
                    s.is_licensed,
                    {_effective_seat_fee_select()},
                    {first_seen_expr} AS first_seen_at,
                    {last_seen_expr} AS last_seen_at,
                    COALESCE(ps.requests, 0)::int AS requests,
                    COALESCE(ds.session_count, 0)::int AS sessions,
                    COALESCE(ps.cost_usd, 0)::float AS cost_usd,
                    ps.cost_requests, ps.reported_cost_count, ps.estimated_cost_count,
                    ps.historical_cost_count, ps.subscription_cost_count,
                    COALESCE(ps.active_time_seconds, 0)::float AS active_time_seconds,
                    COALESCE(ps.total_tokens, 0)::bigint AS total_tokens,
                    {dormant_expr},
                    (p30.user_identifier IS NOT NULL) AS was_active_prev_30d
                FROM seats s
                CROSS JOIN workspace_sub_meta wsm
                LEFT JOIN period_stats ps ON ps.user_identifier = s.user_identifier
                LEFT JOIN prior_30d_active p30 ON p30.user_identifier = s.user_identifier
                LEFT JOIN distinct_sessions ds ON ds.user_identifier = s.user_identifier
                LEFT JOIN user_provider_subs ups ON ups.user_identifier = s.user_identifier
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
        prev_active_30d = 0
        dormant_count = 0
        reclaimable_monthly_usd = 0.0
        total_monthly_seat_spend_usd = 0.0
        seats_out: list[dict[str, Any]] = []

        for r in rows:
            row_map = dict(r)
            last_seen = row_map["last_seen_at"]
            effective_seat_cost = float(row_map["monthly_seat_cost"])
            if row_map["is_licensed"]:
                licensed_total += 1
                total_monthly_seat_spend_usd += effective_seat_cost
                if row_map.get("was_active_prev_30d"):
                    prev_active_30d += 1
            if row_map["is_licensed"] and last_seen and last_seen >= cutoff_7d:
                active_7d += 1
            if row_map["is_licensed"] and last_seen and last_seen >= cutoff_30d:
                active_30d += 1
            if row_map["is_dormant"] and row_map["is_licensed"]:
                dormant_count += 1
                reclaimable_monthly_usd += effective_seat_cost

            seats_out.append(
                {
                    "user_identifier": row_map["user_identifier"],
                    "display_name": row_map["display_name"],
                    "team_name": row_map["team_name"],
                    "is_licensed": row_map["is_licensed"],
                    "monthly_seat_cost": round(effective_seat_cost, 2),
                    "seat_cost_source": row_map.get("seat_cost_source") or "workspace_default",
                    "custom_seat_cost_override": bool(row_map.get("custom_seat_cost_override", False)),
                    "provider_subscriptions": _parse_provider_subs(row_map.get("provider_subscriptions")),
                    "first_seen_at": row_map["first_seen_at"].isoformat() if row_map["first_seen_at"] else None,
                    "last_seen_at": last_seen.isoformat() if last_seen else None,
                    "requests": row_map["requests"],
                    "sessions": row_map["sessions"],
                    "cost_usd": round(row_map["cost_usd"], 4),
                    "cost_coverage": cost_coverage(row_map),
                    "active_hours": round(row_map["active_time_seconds"] / 3600.0, 2),
                    "total_tokens": row_map["total_tokens"],
                    "status": "dormant" if row_map["is_dormant"] else "active",
                }
            )

        utilization_pct = (
            round((active_30d / licensed_total) * 100.0, 1) if licensed_total > 0 else 0.0
        )
        prev_utilization_pct = (
            round((prev_active_30d / licensed_total) * 100.0, 1) if licensed_total > 0 else 0.0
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
                "total_monthly_seat_spend_usd": round(total_monthly_seat_spend_usd, 2),
            },
            "previous_summary": {
                "active_30d": prev_active_30d,
                "utilization_pct": prev_utilization_pct,
            },
            "seats": seats_out,
        }
        result["insights"] = compute_seat_insights(result)
        return result

    async def import_roster(
        self,
        org_id: UUID,
        rows: list[dict[str, Any]],
        *,
        actor: str | None = None,
        enforce_seat_limit: bool = True,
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

        from metis.cloud.billing import SeatLimitExceededError, get_org_seat_limit
        from metis.config import settings

        names, teams, costs = zip(*records.values(), strict=True)
        async with tenant_connection(self.pool, org_id, transaction=True) as conn:
            if enforce_seat_limit and settings.billing_enabled:
                await conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtext('metis.seats:' || $1::text))",
                    str(org_id),
                )
            seat_limit = await get_org_seat_limit(conn, org_id) if enforce_seat_limit else None
            if seat_limit is not None:
                existing_other_licensed = int(
                    await conn.fetchval(
                        """
                        SELECT COUNT(*)
                        FROM seats
                        WHERE org_id = $1
                          AND is_licensed = TRUE
                          AND NOT (user_identifier = ANY($2::text[]))
                        """,
                        org_id,
                        list(records),
                    )
                    or 0
                )
                total_after = existing_other_licensed + len(records)
                if total_after > seat_limit:
                    current_licensed = int(
                        await conn.fetchval(
                            "SELECT COUNT(*) FROM seats WHERE org_id = $1 AND is_licensed = TRUE",
                            org_id,
                        )
                        or 0
                    )
                    raise SeatLimitExceededError(
                        seat_limit=seat_limit,
                        current_seats=current_licensed,
                        requested_seats=total_after,
                    )
            default_seat_cost = float(DEFAULT_APP_SETTINGS["default_seat_cost_usd"])
            command = await conn.execute(
                f"""
                WITH org_defaults AS (
                    SELECT COALESCE(
                        NULLIF(
                            (SELECT app_settings->>'default_seat_cost_usd' FROM organizations WHERE id = $1),
                            ''
                        )::numeric(10, 2),
                        {default_seat_cost:.2f}
                    ) AS default_seat_cost_usd
                )
                INSERT INTO seats (
                    org_id, user_identifier, display_name, team_name,
                    is_licensed, monthly_seat_cost, custom_seat_cost_override
                )
                SELECT
                    $1,
                    imported.email,
                    imported.name,
                    imported.team,
                    TRUE,
                    CASE
                        WHEN imported.seat_cost::numeric(10, 2) > 0 THEN imported.seat_cost::numeric(10, 2)
                        ELSE org_defaults.default_seat_cost_usd
                    END,
                    (imported.seat_cost::numeric(10, 2) > 0)
                FROM unnest($2::text[], $3::text[], $4::text[], $5::float8[])
                     AS imported(email, name, team, seat_cost)
                CROSS JOIN org_defaults
                ORDER BY imported.email
                ON CONFLICT (org_id, user_identifier) DO UPDATE SET
                    display_name = COALESCE(EXCLUDED.display_name, seats.display_name),
                    team_name = EXCLUDED.team_name,
                    is_licensed = TRUE,
                    monthly_seat_cost = EXCLUDED.monthly_seat_cost,
                    custom_seat_cost_override = EXCLUDED.custom_seat_cost_override
                WHERE (
                    seats.display_name,
                    seats.team_name,
                    seats.is_licensed,
                    seats.monthly_seat_cost,
                    seats.custom_seat_cost_override
                )
                    IS DISTINCT FROM (
                        COALESCE(EXCLUDED.display_name, seats.display_name),
                        EXCLUDED.team_name,
                        TRUE,
                        EXCLUDED.monthly_seat_cost,
                        EXCLUDED.custom_seat_cost_override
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
        *,
        timezone: str = "UTC",
    ) -> dict[str, Any]:
        since_day, until_day, _since_ts, _until_ts, span_days = _resolve_date_window(
            days, start_date, end_date, timezone
        )
        prev_since_day = _safe_date_sub(since_day, timedelta(days=span_days))
        team_vals = _normalize_filter_values(team)
        agent_vals = _normalize_filter_values(agent)
        params: list[Any] = [org_id, since_day]
        team_join_clause = _sql_in_clause("COALESCE(s.team_name, d.team_name)", team_vals, params)
        agent_d_clause = _sql_in_clause("d.agent_type", agent_vals, params)
        params.append(until_day)
        until_param = f"${len(params)}::date"
        user_limit_clause = ""
        if user_limit is not None:
            params.append(user_limit)
            user_limit_clause = f"LIMIT ${len(params)}"
        params.append(prev_since_day)
        prev_since_param = f"${len(params)}::date"
        stats = report_rollup(timezone, prev_since_param, f"({until_param} + 1)")

        spend_totals = f"""
            {_daily_cost_columns()},
            COALESCE(SUM(cost_usd), 0)::float AS cost_usd,
            COALESCE(SUM(request_count), 0)::bigint AS requests,
            COALESCE(SUM(input_tokens), 0)::bigint AS input_tokens,
            COALESCE(SUM(output_tokens), 0)::bigint AS output_tokens,
            COALESCE(SUM(cache_read_tokens), 0)::bigint AS cache_read_tokens,
            COALESCE(SUM(cache_creation_tokens), 0)::bigint AS cache_creation_tokens
        """
        async with report_connection(self.pool, org_id, timezone) as conn:
            spend = await conn.fetchrow(
                f"""
                WITH scoped AS MATERIALIZED (
                    SELECT d.day, d.agent_type, d.model, d.user_identifier,
                           COALESCE(s.display_name, d.user_identifier) AS display_name,
                           COALESCE(s.team_name, d.team_name) AS team_name, d.request_count, d.cost_usd,
                           d.input_tokens, d.output_tokens, d.cache_read_tokens, d.cache_creation_tokens,
                           d.reported_cost_count, d.estimated_cost_count, d.historical_cost_count, d.subscription_cost_count
                    FROM {stats} d
                    LEFT JOIN seats s USING (org_id, user_identifier)
                    WHERE d.org_id = $1 AND d.day >= {prev_since_param} AND d.day <= {until_param}
                      AND d.model <> '' {team_join_clause} {agent_d_clause}
                ), totals AS (
                    SELECT {spend_totals} FROM scoped WHERE day >= $2
                ), prev_totals AS (
                    SELECT {spend_totals} FROM scoped WHERE day < $2
                ), daily AS (
                    SELECT day, {spend_totals} FROM scoped WHERE day >= $2 GROUP BY day
                ), prev_daily AS (
                    SELECT day, {spend_totals} FROM scoped WHERE day < $2 GROUP BY day
                ), providers AS (
                    SELECT agent_type, COUNT(DISTINCT user_identifier)::int AS active_users, {spend_totals}
                    FROM scoped WHERE day >= $2 GROUP BY agent_type
                ), models AS (
                    SELECT model, {spend_totals} FROM scoped WHERE day >= $2 GROUP BY model
                ), teams AS (
                    SELECT team_name, COUNT(DISTINCT user_identifier)::int AS active_users, {spend_totals}
                    FROM scoped WHERE day >= $2 GROUP BY team_name
                ), developers AS (
                    SELECT user_identifier, display_name, team_name, {spend_totals}
                    FROM scoped WHERE day >= $2 GROUP BY user_identifier, display_name, team_name
                    ORDER BY cost_usd DESC, user_identifier, team_name {user_limit_clause}
                )
                SELECT to_jsonb(totals)::text AS totals,
                       (SELECT to_jsonb(prev_totals)::text FROM prev_totals) AS previous_totals,
                       (SELECT COALESCE(jsonb_agg(daily ORDER BY day), '[]')::text FROM daily) AS daily,
                       (SELECT COALESCE(jsonb_agg(prev_daily ORDER BY day), '[]')::text FROM prev_daily)
                           AS previous_daily,
                       (SELECT COALESCE(jsonb_agg(providers ORDER BY cost_usd DESC, agent_type), '[]')::text
                           FROM providers) AS by_provider,
                       (SELECT COALESCE(jsonb_agg(models ORDER BY cost_usd DESC, model), '[]')::text FROM models)
                           AS by_model,
                       (SELECT COALESCE(jsonb_agg(teams ORDER BY cost_usd DESC, team_name), '[]')::text FROM teams)
                           AS by_team,
                       (SELECT COALESCE(jsonb_agg(developers ORDER BY cost_usd DESC, user_identifier, team_name), '[]')
                               ::text FROM developers) AS by_user
                FROM totals
                """,
                *params,
            )
        totals, daily_rows, prev_daily_rows, by_provider_rows, by_model_rows, by_team_rows, by_user_rows = (
            json.loads(spend.get(key) or "[]")
            for key in ("totals", "daily", "previous_daily", "by_provider", "by_model", "by_team", "by_user")
        )
        raw_prev_totals = json.loads(spend.get("previous_totals") or "{}")
        prev_totals = {
            "cost_usd": 0.0,
            "requests": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "cache_creation_tokens": 0,
            **raw_prev_totals,
        }

        total_tokens = (
            totals["input_tokens"]
            + totals["output_tokens"]
            + totals["cache_read_tokens"]
            + totals["cache_creation_tokens"]
        )
        prev_total_tokens = (
            prev_totals["input_tokens"]
            + prev_totals["output_tokens"]
            + prev_totals["cache_read_tokens"]
            + prev_totals["cache_creation_tokens"]
        )

        result: dict[str, Any] = {
            "days": span_days,
            "summary": {
                "total_cost_usd": round(totals["cost_usd"], 6),
                "cost_coverage": cost_coverage(totals),
                "total_requests": totals["requests"],
                "total_tokens": total_tokens,
                "input_tokens": totals["input_tokens"],
                "output_tokens": totals["output_tokens"],
                "cache_read_tokens": totals["cache_read_tokens"],
                "cache_creation_tokens": totals["cache_creation_tokens"],
            },
            "previous_summary": {
                "total_cost_usd": round(prev_totals["cost_usd"], 6),
                "cost_coverage": cost_coverage(prev_totals),
                "total_requests": prev_totals["requests"],
                "total_tokens": prev_total_tokens,
                "input_tokens": prev_totals["input_tokens"],
                "output_tokens": prev_totals["output_tokens"],
                "cache_read_tokens": prev_totals["cache_read_tokens"],
                "cache_creation_tokens": prev_totals["cache_creation_tokens"],
            },
            "daily": [
                {
                    "day": r["day"],
                    "cost_usd": round(r["cost_usd"], 6),
                    "cost_coverage": cost_coverage(r),
                    "input_tokens": r["input_tokens"],
                    "output_tokens": r["output_tokens"],
                    "cache_read_tokens": r["cache_read_tokens"],
                    "cache_creation_tokens": r["cache_creation_tokens"],
                }
                for r in daily_rows
            ],
            "previous_daily": [
                {
                    "day": r["day"],
                    "aligned_day": _safe_date_add(date.fromisoformat(r["day"]), timedelta(days=span_days)).isoformat(),
                    "cost_usd": round(r["cost_usd"], 6),
                    "cost_coverage": cost_coverage(r),
                    "input_tokens": r["input_tokens"],
                    "output_tokens": r["output_tokens"],
                    "cache_read_tokens": r["cache_read_tokens"],
                    "cache_creation_tokens": r["cache_creation_tokens"],
                }
                for r in prev_daily_rows
            ],
            "by_provider": [
                {
                    "agent_type": r["agent_type"],
                    "active_users": r["active_users"],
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
                for r in by_provider_rows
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
                    "total_tokens": (
                        r["input_tokens"] + r["output_tokens"] + r["cache_read_tokens"] + r["cache_creation_tokens"]
                    ),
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
        *,
        timezone: str = "UTC",
    ) -> dict[str, Any]:
        since_day, until_day, since_ts, until_ts, span_days = _resolve_date_window(
            days, start_date, end_date, timezone
        )
        prev_since_day = _safe_date_sub(since_day, timedelta(days=span_days))
        team_vals = _normalize_filter_values(team)
        agent_vals = _normalize_filter_values(agent)
        params: list[Any] = [org_id, since_day]
        team_join_clause = _sql_in_clause("COALESCE(s.team_name, d.team_name)", team_vals, params)
        agent_clause = _sql_in_clause("d.agent_type", agent_vals, params)
        params.append(until_day)
        stats = report_rollup(timezone, "$2::date", f"(${len(params)}::date + 1)")
        until_clause = f"AND d.day <= ${len(params)}"
        history_params = [*params, prev_since_day]
        prev_since_param = f"${len(history_params)}::date"
        history_stats = report_rollup(timezone, prev_since_param, f"(${len(params)}::date + 1)")

        async with report_connection(self.pool, org_id, timezone) as conn:
            # Estimate the value of cache reads using the matching catalog rate:
            # cache_read_tokens * (input_per_1m - cache_read_per_1m) / 1e6
            summary_row = await conn.fetchrow(
                f"""
                SELECT
                    (SELECT app_settings FROM organizations WHERE id = $1) AS app_settings,
                    COALESCE(SUM(d.input_tokens) FILTER (WHERE d.day >= $2), 0)::bigint AS input_tokens,
                    COALESCE(SUM(d.cache_creation_tokens) FILTER (WHERE d.day >= $2), 0)::bigint
                        AS cache_creation_tokens,
                    COALESCE(SUM(d.cache_read_tokens) FILTER (WHERE d.day >= $2), 0)::bigint AS cache_read_tokens,
                    COALESCE(SUM(d.cache_read_tokens) FILTER (WHERE d.day >= $2 AND mp.billing_mode = 'per_token'), 0)
                        ::bigint AS priced_cache_reads,
                    COALESCE(SUM(
                        d.cache_read_tokens * (mp.input_per_1m - mp.cache_read_per_1m) / 1000000.0
                    ) FILTER (WHERE d.day >= $2 AND mp.billing_mode = 'per_token'), 0)::float AS estimated_savings_usd,
                    CASE WHEN BOOL_AND(mp.billing_mode IS NOT NULL)
                             FILTER (WHERE d.day >= $2 AND (d.cache_read_tokens > 0 OR d.cache_creation_tokens > 0))
                         THEN COALESCE(SUM((d.cache_read_tokens * (mp.input_per_1m - mp.cache_read_per_1m)
                             - d.cache_creation_tokens * (mp.cache_write_per_1m - mp.input_per_1m)) / 1000000.0)
                             FILTER (WHERE d.day >= $2 AND mp.billing_mode = 'per_token'), 0)::float
                    END AS net_cache_savings_usd,
                    COALESCE(SUM(d.input_tokens) FILTER (WHERE d.day < $2), 0)::bigint AS prev_input_tokens,
                    COALESCE(SUM(d.cache_creation_tokens) FILTER (WHERE d.day < $2), 0)::bigint
                        AS prev_cache_creation_tokens,
                    COALESCE(SUM(d.cache_read_tokens) FILTER (WHERE d.day < $2), 0)::bigint
                        AS prev_cache_read_tokens,
                    COALESCE(SUM(d.cache_read_tokens) FILTER (WHERE d.day < $2 AND mp.billing_mode = 'per_token'), 0)
                        ::bigint AS prev_priced_cache_reads,
                    COALESCE(SUM(
                        d.cache_read_tokens * (mp.input_per_1m - mp.cache_read_per_1m) / 1000000.0
                    ) FILTER (WHERE d.day < $2 AND mp.billing_mode = 'per_token'), 0)::float
                        AS prev_estimated_savings_usd,
                    CASE WHEN BOOL_AND(mp.billing_mode IS NOT NULL)
                             FILTER (WHERE d.day < $2 AND (d.cache_read_tokens > 0 OR d.cache_creation_tokens > 0))
                         THEN COALESCE(SUM((d.cache_read_tokens * (mp.input_per_1m - mp.cache_read_per_1m)
                             - d.cache_creation_tokens * (mp.cache_write_per_1m - mp.input_per_1m)) / 1000000.0)
                             FILTER (WHERE d.day < $2 AND mp.billing_mode = 'per_token'), 0)::float
                    END AS prev_net_cache_savings_usd
                FROM {history_stats} d
                LEFT JOIN seats s
                    ON s.org_id = d.org_id AND s.user_identifier = d.user_identifier
                LEFT JOIN LATERAL ({matching_rate("d.org_id", "d.agent_type", "d.model")})
                    mp ON TRUE
                WHERE d.org_id = $1 AND d.day >= {prev_since_param} {until_clause}
                  AND d.model <> '' {team_join_clause} {agent_clause}
                """,
                *history_params,
            )

            daily_rows = await conn.fetch(
                f"""
                SELECT
                    (d.day >= $2) AS is_current,
                    d.day,
                    COALESCE(SUM(d.input_tokens), 0)::bigint AS input_tokens,
                    COALESCE(SUM(d.cache_creation_tokens), 0)::bigint AS cache_creation_tokens,
                    COALESCE(SUM(d.cache_read_tokens), 0)::bigint AS cache_read_tokens
                FROM {history_stats} d
                LEFT JOIN seats s
                    ON s.org_id = d.org_id AND s.user_identifier = d.user_identifier
                WHERE d.org_id = $1 AND d.day >= {prev_since_param} {until_clause}
                  AND d.model <> '' {team_join_clause} {agent_clause}
                GROUP BY 1, d.day
                ORDER BY d.day ASC
                """,
                *history_params,
            )

            phase_params: list[Any] = [org_id, since_ts, until_ts]
            phase_team_f = _sql_in_clause("COALESCE(s.team_name, e.team_name)", team_vals, phase_params)
            phase_agent_f = _sql_in_clause("e.agent_type", agent_vals, phase_params)
            phase_rows = await conn.fetch(
                f"""
                WITH within_session AS (
                    SELECT e.input_tokens, e.cache_creation_tokens, e.cache_read_tokens,
                           ROW_NUMBER() OVER (PARTITION BY e.user_identifier,e.agent_type,e.session_id
                               ORDER BY e.occurred_at) AS request_number
                    FROM api_events e LEFT JOIN seats s USING (org_id,user_identifier)
                    WHERE e.org_id=$1 AND e.occurred_at >= $2 AND e.occurred_at < $3
                      AND e.event_type='api_request' AND e.session_id NOT IN ('','unknown')
                      {phase_team_f} {phase_agent_f}
                )
                SELECT CASE WHEN request_number=1 THEN 'first' ELSE 'later' END AS phase,
                       COUNT(*) AS requests, SUM(cache_read_tokens)::bigint AS cache_reads,
                       SUM(input_tokens::bigint+cache_creation_tokens+cache_read_tokens)::bigint AS prompt_tokens
                FROM within_session WHERE input_tokens::bigint+cache_creation_tokens+cache_read_tokens > 0
                GROUP BY 1 ORDER BY 1
                """, *phase_params,
            )

            target_ratio = normalize_app_settings(summary_row.get("app_settings"))["cache_hit_target_pct"]
            user_params = [*params, Decimal(str(target_ratio))]
            target_param = f"${len(user_params)}::numeric"
            user_limit_clause = ""
            if user_limit is not None:
                user_params.append(user_limit)
                user_limit_clause = f"LIMIT ${len(user_params)}"

            cache_breakdown_row = await conn.fetchrow(
                f"""
                WITH model_usage AS (
                    SELECT d.org_id, d.user_identifier, d.agent_type, lower(d.model) AS model,
                           COALESCE(s.display_name, d.user_identifier) AS display_name,
                           COALESCE(s.team_name, d.team_name) AS team_name,
                           SUM(d.input_tokens) AS input_tokens,
                           SUM(d.cache_creation_tokens) AS cache_creation_tokens,
                           SUM(d.cache_read_tokens) AS cache_read_tokens
                    FROM {stats} d
                    LEFT JOIN seats s USING (org_id, user_identifier)
                    WHERE d.org_id = $1 AND d.day >= $2 {until_clause} AND d.model <> ''
                        {team_join_clause} {agent_clause}
                    GROUP BY 1, 2, 3, 4, 5, 6
                ), opportunities AS MATERIALIZED (
                    SELECT u.*, r.billing_mode, r.input_per_1m - r.cache_read_per_1m AS discount,
                           GREATEST(0, LEAST(u.input_tokens,
                               (u.input_tokens + u.cache_creation_tokens + u.cache_read_tokens)
                                   * {target_param} / 100 - u.cache_read_tokens)) AS extra_reads
                    FROM model_usage u
                    LEFT JOIN LATERAL ({matching_rate("u.org_id", "u.agent_type", "u.model")}) r ON TRUE
                ), by_user_all AS (
                    SELECT user_identifier, display_name, team_name,
                           SUM(input_tokens)::bigint AS input_tokens,
                           SUM(cache_creation_tokens)::bigint AS cache_creation_tokens,
                           SUM(cache_read_tokens)::bigint AS cache_read_tokens,
                           COALESCE(SUM(cache_read_tokens) FILTER (WHERE billing_mode = 'per_token'), 0)::bigint
                               AS priced_cache_reads,
                           COALESCE(SUM(cache_read_tokens * discount) FILTER (WHERE billing_mode = 'per_token'), 0)
                               / 1000000 AS estimated_savings_usd,
                           CASE WHEN BOOL_OR(extra_reads > 0 AND billing_mode IS NULL) THEN NULL
                                ELSE COALESCE(SUM(extra_reads * GREATEST(0, discount))
                                       FILTER (WHERE billing_mode = 'per_token'), 0) / 1000000
                           END AS cache_upside_usd
                    FROM opportunities
                    GROUP BY user_identifier, display_name, team_name
                    HAVING SUM(input_tokens + cache_creation_tokens + cache_read_tokens) > 0
                ), by_user AS (
                    SELECT *
                    FROM by_user_all
                    ORDER BY cache_read_tokens::float / (input_tokens + cache_creation_tokens + cache_read_tokens),
                        user_identifier, team_name
                    {user_limit_clause}
                ), by_team AS (
                    SELECT team_name,
                           COUNT(DISTINCT user_identifier)::int AS active_users,
                           SUM(input_tokens)::bigint AS input_tokens,
                           SUM(cache_creation_tokens)::bigint AS cache_creation_tokens,
                           SUM(cache_read_tokens)::bigint AS cache_read_tokens,
                           COALESCE(SUM(cache_read_tokens) FILTER (WHERE billing_mode = 'per_token'), 0)::bigint
                               AS priced_cache_reads,
                           COALESCE(SUM(cache_read_tokens * discount) FILTER (WHERE billing_mode = 'per_token'), 0)
                               / 1000000 AS estimated_savings_usd,
                           CASE WHEN BOOL_OR(extra_reads > 0 AND billing_mode IS NULL) THEN NULL
                                ELSE COALESCE(SUM(extra_reads * GREATEST(0, discount))
                                       FILTER (WHERE billing_mode = 'per_token'), 0) / 1000000
                           END AS cache_upside_usd
                    FROM opportunities
                    GROUP BY team_name
                    HAVING SUM(input_tokens + cache_creation_tokens + cache_read_tokens) > 0
                ), by_model AS (
                    SELECT model,
                           COUNT(DISTINCT user_identifier)::int AS active_users,
                           SUM(input_tokens)::bigint AS input_tokens,
                           SUM(cache_creation_tokens)::bigint AS cache_creation_tokens,
                           SUM(cache_read_tokens)::bigint AS cache_read_tokens,
                           COALESCE(SUM(cache_read_tokens) FILTER (WHERE billing_mode = 'per_token'), 0)::bigint
                               AS priced_cache_reads,
                           COALESCE(SUM(cache_read_tokens * discount) FILTER (WHERE billing_mode = 'per_token'), 0)
                               / 1000000 AS estimated_savings_usd,
                           CASE WHEN BOOL_OR(extra_reads > 0 AND billing_mode IS NULL) THEN NULL
                                ELSE COALESCE(SUM(extra_reads * GREATEST(0, discount))
                                       FILTER (WHERE billing_mode = 'per_token'), 0) / 1000000
                           END AS cache_upside_usd
                    FROM opportunities
                    GROUP BY model
                    HAVING SUM(input_tokens + cache_creation_tokens + cache_read_tokens) > 0
                )
                SELECT
                    (SELECT CASE WHEN COUNT(*) > 0 AND COUNT(cache_upside_usd) = COUNT(*)
                                 THEN SUM(cache_upside_usd)::float END FROM by_user_all) AS total_cache_upside_usd,
                    (SELECT COALESCE(
                        jsonb_agg(u ORDER BY
                            cache_read_tokens::float / (input_tokens + cache_creation_tokens + cache_read_tokens),
                            user_identifier, team_name),
                        '[]'
                    )::text FROM by_user u) AS by_user,
                    (SELECT COALESCE(jsonb_agg(t ORDER BY cache_read_tokens DESC, team_name), '[]')::text
                        FROM by_team t) AS by_team,
                    (SELECT COALESCE(jsonb_agg(m ORDER BY cache_read_tokens DESC, model), '[]')::text
                        FROM by_model m) AS by_model
                """,
                *user_params,
            )

        by_user_rows, by_team_rows, by_model_rows = (
            json.loads((cache_breakdown_row.get(key) if cache_breakdown_row else None) or "[]")
            for key in ("by_user", "by_team", "by_model")
        )

        def _hit_ratio(inp: int, cc: int, cr: int) -> float:
            denom = inp + cc + cr
            return round((cr / denom) * 100.0, 1) if denom > 0 else 0.0

        def _format_cache_metrics(r: dict[str, Any]) -> dict[str, Any]:
            return {
                "cache_hit_ratio_pct": _hit_ratio(
                    r["input_tokens"], r["cache_creation_tokens"], r["cache_read_tokens"]
                ),
                "estimated_savings_usd": round(float(r["estimated_savings_usd"]), 6),
                "cache_upside_usd": round(float(r["cache_upside_usd"]), 6)
                if r["cache_upside_usd"] is not None else None,
                "cache_read_tokens": r["cache_read_tokens"],
                "priced_cache_reads": r.get("priced_cache_reads", r["cache_read_tokens"]),
                "cache_creation_tokens": r["cache_creation_tokens"],
                "uncached_input_tokens": r["input_tokens"],
                "total_prompt_tokens": (
                    r["input_tokens"] + r["cache_creation_tokens"] + r["cache_read_tokens"]
                ),
            }

        org_ratio = _hit_ratio(
            summary_row["input_tokens"],
            summary_row["cache_creation_tokens"],
            summary_row["cache_read_tokens"],
        )
        prev_input = int(summary_row.get("prev_input_tokens") or 0)
        prev_cc = int(summary_row.get("prev_cache_creation_tokens") or 0)
        prev_cr = int(summary_row.get("prev_cache_read_tokens") or 0)
        prev_prompt = prev_input + prev_cc + prev_cr
        curr_daily_rows = [r for r in daily_rows if r.get("is_current", True)]
        prev_daily_rows = [r for r in daily_rows if not r.get("is_current", True)]

        result: dict[str, Any] = {
            "days": span_days,
            "summary": {
                "cache_hit_ratio_pct": org_ratio,
                "estimated_savings_usd": round(summary_row["estimated_savings_usd"], 6),
                "net_cache_savings_usd": round(summary_row["net_cache_savings_usd"], 6)
                if summary_row.get("net_cache_savings_usd") is not None else None,
                "cache_read_tokens": summary_row["cache_read_tokens"],
                "priced_cache_reads": summary_row.get("priced_cache_reads", summary_row["cache_read_tokens"]),
                "cache_creation_tokens": summary_row["cache_creation_tokens"],
                "uncached_input_tokens": summary_row["input_tokens"],
            },
            "previous_summary": {
                "cache_hit_ratio_pct": _hit_ratio(prev_input, prev_cc, prev_cr) if prev_prompt > 0 else None,
                "estimated_savings_usd": round(float(summary_row.get("prev_estimated_savings_usd") or 0.0), 6),
                "net_cache_savings_usd": (
                    round(float(summary_row["prev_net_cache_savings_usd"]), 6)
                    if summary_row.get("prev_net_cache_savings_usd") is not None
                    else None
                ),
                "cache_read_tokens": prev_cr,
                "priced_cache_reads": int(summary_row.get("prev_priced_cache_reads") or 0),
                "cache_creation_tokens": prev_cc,
                "uncached_input_tokens": prev_input,
            },
            "daily": [
                {
                    "day": r["day"].isoformat(),
                    "cache_hit_ratio_pct": _hit_ratio(
                        r["input_tokens"], r["cache_creation_tokens"], r["cache_read_tokens"]
                    ),
                    "cache_read_tokens": r["cache_read_tokens"],
                }
                for r in curr_daily_rows
            ],
            "previous_daily": [
                {
                    "day": r["day"].isoformat(),
                    "aligned_day": _safe_date_add(r["day"], timedelta(days=span_days)).isoformat(),
                    "cache_hit_ratio_pct": _hit_ratio(
                        r["input_tokens"], r["cache_creation_tokens"], r["cache_read_tokens"]
                    ),
                    "cache_read_tokens": r["cache_read_tokens"],
                }
                for r in prev_daily_rows
            ],
            "session_phases": [dict(r) for r in phase_rows],
            "by_user": [
                {
                    "user_identifier": r["user_identifier"],
                    "display_name": r["display_name"],
                    "team_name": r["team_name"],
                    **_format_cache_metrics(r),
                }
                for r in by_user_rows
            ],
            "by_team": [
                {
                    "team_name": r["team_name"],
                    "active_users": r["active_users"],
                    **_format_cache_metrics(r),
                }
                for r in by_team_rows
            ],
            "by_model": [
                {
                    "model": r["model"],
                    "active_users": r["active_users"],
                    **_format_cache_metrics(r),
                }
                for r in by_model_rows
            ],
        }
        total_cache_upside = cache_breakdown_row["total_cache_upside_usd"] if cache_breakdown_row else None
        result["insights"] = compute_cache_insights(
            result,
            days=span_days,
            target_ratio=target_ratio,
            total_cache_upside_usd=float(total_cache_upside) if total_cache_upside is not None else None,
        )
        return result

    @staticmethod
    async def _active_time_days(
        conn: asyncpg.Connection,
        org_id: UUID,
        since: datetime,
        until: datetime,
        team: list[str] | None,
        agents: list[str] | None,
        user: str | None = None,
        timezone: str = "UTC",
    ) -> list[asyncpg.Record]:
        params: list[Any] = [org_id, since, until]
        user_filter = _sql_in_clause("e.user_identifier", [user] if user else None, params)
        team_filter = _sql_in_clause("COALESCE(s.team_name, e.team_name)", team, params)
        agent_filter = _sql_in_clause("e.agent_type", agents, params)
        filters = f"{user_filter} {team_filter} {agent_filter}"
        first_day = f"($2::timestamptz AT TIME ZONE {SQL_ZONE})::date"
        end_day = f"($3::timestamptz AT TIME ZONE {SQL_ZONE})::date"
        stats = report_rollup(timezone, first_day, end_day, user="$4" if user else None, activity=True)
        return await conn.fetch(
            f"""
            WITH measured AS (
                SELECT e.day, e.user_identifier, e.agent_type, SUM(e.active_time_seconds) AS seconds
                FROM {stats} e
                LEFT JOIN seats s USING (org_id, user_identifier)
                WHERE e.org_id = $1 AND e.day >= {first_day} AND e.day < {end_day}
                  AND e.active_time_seconds > 0 {filters}
                GROUP BY 1, 2, 3
            ), ordered AS (
                SELECT (e.occurred_at AT TIME ZONE {SQL_ZONE})::date AS day, e.user_identifier,
                    e.agent_type, e.session_id, e.occurred_at,
                    LAG(e.occurred_at) OVER (
                        PARTITION BY (e.occurred_at AT TIME ZONE {SQL_ZONE})::date,
                            e.user_identifier, e.agent_type, e.session_id
                        ORDER BY e.occurred_at
                    ) AS previous_at
                FROM api_events e LEFT JOIN seats s USING (org_id, user_identifier)
                WHERE e.org_id = $1 AND e.occurred_at >= $2 AND e.occurred_at < $3
                    AND e.session_id NOT IN ('', 'unknown') {filters}
            ), estimated AS (
                SELECT day, user_identifier, agent_type,
                       30 * COUNT(DISTINCT session_id) + COALESCE(SUM(
                           EXTRACT(EPOCH FROM (occurred_at - previous_at))
                       ) FILTER (WHERE occurred_at - previous_at <= INTERVAL '5 minutes'), 0) AS seconds
                FROM ordered GROUP BY 1, 2, 3
            )
            SELECT day, COALESCE(SUM(m.seconds), 0)::float AS measured,
                COALESCE(SUM(e.seconds) FILTER (WHERE m.seconds IS NULL), 0)::float AS estimated
            FROM measured m FULL OUTER JOIN estimated e USING (day, user_identifier, agent_type)
            GROUP BY day ORDER BY day
            """,
            *params,
        )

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
        *,
        timezone: str = "UTC",
    ) -> dict[str, Any]:
        since_day, until_day, since_ts, until_ts, span_days = _resolve_date_window(
            days if days is not None else weeks * 7, start_date, end_date, timezone
        )
        prev_since_day = _safe_date_sub(since_day, timedelta(days=span_days))
        prev_since_ts = report_midnight(prev_since_day, timezone)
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
        params_day.append(until_day)
        params_ts.append(until_ts)
        u_idx = len(params_ts)
        until_e_clause = f"AND e.occurred_at < ${u_idx}"
        until_d_clause = f"AND d.day <= ${u_idx}"
        week_end = f"(${u_idx}::timestamptz AT TIME ZONE {SQL_ZONE})::date"
        week_start = f"($2::timestamptz AT TIME ZONE {SQL_ZONE})::date"
        week_stats = report_rollup(timezone, week_start, week_end, activity=True)
        surface_stats = report_rollup(timezone, "$2::date", f"(${u_idx}::date + 1)")
        summary_params = [*params_ts, prev_since_ts]
        prev_idx = len(summary_params)
        prev_start_day = f"(${prev_idx}::timestamptz AT TIME ZONE {SQL_ZONE})::date"
        prev_week_stats = report_rollup(timezone, prev_start_day, week_end, activity=True)

        # SQL expressions are selected from trusted literals, independent of query input text.
        event_day = f"e.occurred_at AT TIME ZONE {SQL_ZONE}"
        event_period, rollup_period = {
            "day": (f"({event_day})::date", "d.day"),
            "week": (_week_start(event_day), _week_start("d.day")),
            "month": (
                f"date_trunc('month', {event_day})::date",
                "date_trunc('month', d.day::timestamp)::date",
            ),
        }[interval]
        async with report_connection(self.pool, org_id, timezone) as conn:
            time_by_day = await self._active_time_days(
                conn, org_id, since_ts, until_ts, team_vals, agent_vals, timezone=timezone,
            )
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
                        COALESCE(SUM(d.session_count), 0)::int AS metric_sessions
                    FROM {week_stats} d
                    LEFT JOIN seats s
                        ON s.org_id = d.org_id AND s.user_identifier = d.user_identifier
                    WHERE d.org_id = $1 AND d.day >= {week_start} AND d.day < {week_end} {team_d_clause} {agent_d_clause}
                    GROUP BY 1
                )
                SELECT
                    COALESCE(a.period_start, t.period_start) AS period_start,
                    COALESCE(a.wau, 0)::int AS wau,
                    GREATEST(COALESCE(a.distinct_sessions, 0), COALESCE(t.metric_sessions, 0))::int AS sessions,
                    COALESCE(a.requests, 0)::int AS requests,
                    COALESCE(a.errors, 0)::int AS errors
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
                FROM {surface_stats} d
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
                    COALESCE(AVG(e.duration_ms) FILTER (WHERE e.duration_ms > 0), 0)::float AS avg_duration_ms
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

            error_summary_row = await conn.fetchrow(
                f"""
                WITH scoped_api AS MATERIALIZED (
                    SELECT
                        (e.occurred_at >= $2) AS is_current,
                        (e.occurred_at AT TIME ZONE {SQL_ZONE})::date AS day,
                        e.user_identifier,
                        e.agent_type,
                        e.session_id,
                        e.occurred_at,
                        e.event_type,
                        e.error_type,
                        e.status_code
                    FROM api_events e
                    LEFT JOIN seats s
                        ON s.org_id = e.org_id AND s.user_identifier = e.user_identifier
                    WHERE e.org_id = $1 AND e.occurred_at >= ${prev_idx} {until_e_clause}
                      {team_e_clause} {agent_e_clause}
                ), by_type AS (
                    SELECT COALESCE(error_type, 'unknown') AS error_type, COUNT(*)::int AS count
                    FROM scoped_api
                    WHERE is_current AND event_type = 'api_error'
                    GROUP BY 1
                ), by_status AS (
                    SELECT status_code::int AS status_code, COUNT(*)::int AS count
                    FROM scoped_api
                    WHERE is_current AND event_type = 'api_error'
                    GROUP BY status_code
                ), api_totals AS (
                    SELECT
                        COUNT(DISTINCT user_identifier) FILTER (WHERE is_current)::int AS curr_active_users,
                        COUNT(DISTINCT NULLIF(NULLIF(session_id, ''), 'unknown')) FILTER (WHERE is_current)::int
                            AS curr_distinct_sessions,
                        COUNT(*) FILTER (WHERE is_current AND event_type = 'api_request')::int AS curr_requests,
                        COUNT(*) FILTER (WHERE is_current AND event_type = 'api_error')::int AS curr_errors,
                        COUNT(DISTINCT user_identifier) FILTER (WHERE NOT is_current)::int AS prev_active_users,
                        COUNT(DISTINCT NULLIF(NULLIF(session_id, ''), 'unknown')) FILTER (WHERE NOT is_current)::int
                            AS prev_distinct_sessions,
                        COUNT(*) FILTER (WHERE NOT is_current AND event_type = 'api_request')::int AS prev_requests,
                        COUNT(*) FILTER (WHERE NOT is_current AND event_type = 'api_error')::int AS prev_errors
                    FROM scoped_api
                ), metric_totals AS (
                    SELECT
                        COALESCE(SUM(d.session_count) FILTER (WHERE d.day >= {week_start}), 0)::int
                            AS curr_metric_sessions,
                        COALESCE(SUM(d.session_count) FILTER (WHERE d.day < {week_start}), 0)::int
                            AS prev_metric_sessions
                    FROM {prev_week_stats} d
                    LEFT JOIN seats s
                        ON s.org_id = d.org_id AND s.user_identifier = d.user_identifier
                    WHERE d.org_id = $1 AND d.day >= {prev_start_day} AND d.day < {week_end}
                      {team_d_clause} {agent_d_clause}
                ), prev_tool_totals AS (
                    SELECT COUNT(*)::int AS prev_tool_calls
                    FROM tool_events e
                    LEFT JOIN seats s
                        ON s.org_id = e.org_id AND s.user_identifier = e.user_identifier
                    WHERE e.org_id = $1 AND e.occurred_at >= ${prev_idx} AND e.occurred_at < $2
                      {team_e_clause} {agent_e_clause}
                ), prev_measured AS (
                    SELECT d.day, d.user_identifier, d.agent_type, SUM(d.active_time_seconds) AS seconds
                    FROM {prev_week_stats} d
                    LEFT JOIN seats s
                        ON s.org_id = d.org_id AND s.user_identifier = d.user_identifier
                    WHERE d.org_id = $1 AND d.day >= {prev_start_day} AND d.day < {week_start}
                      AND d.active_time_seconds > 0 {team_d_clause} {agent_d_clause}
                    GROUP BY 1, 2, 3
                ), prev_ordered AS (
                    SELECT day, user_identifier, agent_type, session_id, occurred_at,
                        LAG(occurred_at) OVER (
                            PARTITION BY day, user_identifier, agent_type, session_id
                            ORDER BY occurred_at
                        ) AS previous_at
                    FROM scoped_api
                    WHERE NOT is_current AND session_id NOT IN ('', 'unknown')
                ), prev_estimated AS (
                    SELECT day, user_identifier, agent_type,
                           30 * COUNT(DISTINCT session_id) + COALESCE(SUM(
                               EXTRACT(EPOCH FROM (occurred_at - previous_at))
                           ) FILTER (WHERE occurred_at - previous_at <= INTERVAL '5 minutes'), 0) AS seconds
                    FROM prev_ordered
                    GROUP BY 1, 2, 3
                ), prev_active_time AS (
                    SELECT
                        COALESCE(SUM(m.seconds), 0)::float AS prev_measured_sec,
                        COALESCE(SUM(pe.seconds) FILTER (WHERE m.seconds IS NULL), 0)::float AS prev_estimated_sec
                    FROM prev_measured m
                    FULL OUTER JOIN prev_estimated pe USING (day, user_identifier, agent_type)
                )
                SELECT
                    (SELECT COALESCE(jsonb_agg(by_type ORDER BY count DESC, error_type), '[]')::text
                        FROM by_type) AS errors,
                    (SELECT COALESCE(jsonb_agg(by_status ORDER BY count DESC, status_code NULLS LAST), '[]')::text
                        FROM by_status) AS errors_by_status,
                    api_totals.*,
                    metric_totals.curr_metric_sessions,
                    metric_totals.prev_metric_sessions,
                    prev_tool_totals.prev_tool_calls,
                    prev_active_time.prev_measured_sec,
                    prev_active_time.prev_estimated_sec
                FROM api_totals
                CROSS JOIN metric_totals
                CROSS JOIN prev_tool_totals
                CROSS JOIN prev_active_time
                """,
                *summary_params,
            )
        error_rows = json.loads((error_summary_row.get("errors") if error_summary_row else None) or "[]")
        error_status_rows = json.loads(
            (error_summary_row.get("errors_by_status") if error_summary_row else None) or "[]"
        )

        periods = []
        # The current workspace day is in progress even at the end of a report week.
        completed_through = min(until_day, datetime.now(report_zone(timezone)).date() - timedelta(days=1))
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
            measured, estimated = _active_time_totals(time_by_day, period_start, last_day)
            periods.append(
                {
                    "period_start": period_start.isoformat(),
                    "is_complete": period_start >= since_day and last_day <= completed_through,
                    "active_users": r["wau"],
                    "sessions": r["sessions"],
                    "sessions_per_user": sessions_per_user,
                    "active_hours": round((measured + estimated) / 3600.0, 1),
                    "active_time_source": _active_time_source(measured, estimated),
                    "requests": r["requests"],
                    "errors": r["errors"],
                    "error_rate_pct": err_rate,
                }
            )

        total_tool_calls = int(tool_rows[0]["total_tool_calls"]) if tool_rows else 0
        curr_measured, curr_estimated = _active_time_totals(time_by_day, since_day, until_day)
        if hasattr(error_summary_row, "get") and error_summary_row.get("curr_requests") is not None:
            curr_active_users = int(error_summary_row["curr_active_users"] or 0)
            curr_sessions = max(
                int(error_summary_row["curr_distinct_sessions"] or 0),
                int(error_summary_row["curr_metric_sessions"] or 0),
            )
            curr_requests = int(error_summary_row["curr_requests"] or 0)
            curr_errors = int(error_summary_row["curr_errors"] or 0)
            prev_active_users = int(error_summary_row["prev_active_users"] or 0)
            prev_sessions = max(
                int(error_summary_row["prev_distinct_sessions"] or 0),
                int(error_summary_row["prev_metric_sessions"] or 0),
            )
            prev_requests = int(error_summary_row["prev_requests"] or 0)
            prev_errors = int(error_summary_row["prev_errors"] or 0)
            prev_tool_calls = int(error_summary_row["prev_tool_calls"] or 0)
            prev_measured = float(error_summary_row["prev_measured_sec"] or 0.0)
            prev_estimated = float(error_summary_row["prev_estimated_sec"] or 0.0)
        else:
            curr_active_users = max((p["active_users"] for p in periods), default=0)
            curr_sessions = sum(p["sessions"] for p in periods)
            curr_requests = sum(p["requests"] for p in periods)
            curr_errors = sum(p["errors"] for p in periods)
            prev_active_users = 0
            prev_sessions = 0
            prev_requests = 0
            prev_errors = 0
            prev_tool_calls = 0
            prev_measured = 0.0
            prev_estimated = 0.0

        curr_calls = curr_requests + curr_errors
        prev_calls = prev_requests + prev_errors
        result: dict[str, Any] = {
            "days": span_days,
            "total_tool_calls": total_tool_calls,
            "summary": {
                "active_users": curr_active_users,
                "sessions": curr_sessions,
                "sessions_per_user": round(curr_sessions / curr_active_users, 1) if curr_active_users > 0 else 0.0,
                "active_hours": round((curr_measured + curr_estimated) / 3600.0, 1),
                "active_time_source": _active_time_source(curr_measured, curr_estimated),
                "requests": curr_requests,
                "errors": curr_errors,
                "error_rate_pct": round((curr_errors / curr_calls) * 100.0, 2) if curr_calls > 0 else 0.0,
                "total_tool_calls": total_tool_calls,
            },
            "previous_summary": {
                "active_users": prev_active_users,
                "sessions": prev_sessions,
                "sessions_per_user": round(prev_sessions / prev_active_users, 1) if prev_active_users > 0 else 0.0,
                "active_hours": round((prev_measured + prev_estimated) / 3600.0, 1),
                "active_time_source": _active_time_source(prev_measured, prev_estimated),
                "requests": prev_requests,
                "errors": prev_errors,
                "error_rate_pct": round((prev_errors / prev_calls) * 100.0, 2) if prev_calls > 0 else 0.0,
                "total_tool_calls": prev_tool_calls,
            },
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
            "errors_by_status": [
                {"status_code": r["status_code"], "count": r["count"]}
                for r in error_status_rows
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
        else:
            result["periods"] = periods
        result["insights"] = compute_adoption_insights(result, interval=interval)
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
        timezone: str = "UTC",
    ) -> dict[str, Any] | None:
        now = datetime.now(UTC)
        since_day, until_day, since_ts, until_ts, span_days = _resolve_date_window(
            days, start_date, end_date, timezone
        )
        prev_since_day = _safe_date_sub(since_day, timedelta(days=span_days))
        prev_since_ts = report_midnight(prev_since_day, timezone)
        cutoff_dormant = now - timedelta(days=dormant_days)
        weeks = max(8, math.ceil(span_days / 7))
        weekly_since_day = _safe_date_sub(until_day, timedelta(weeks=weeks, days=-1))
        weekly_since_ts = report_midnight(weekly_since_day, timezone)

        agent_vals = _normalize_filter_values(agent)
        agent_extra: list[Any] = (
            [agent_vals[0] if len(agent_vals) == 1 else agent_vals] if agent_vals else []
        )
        agent_3 = _sql_in_expr("agent_type", agent_vals, 3)
        agent_4 = _sql_in_expr("agent_type", agent_vals, 4)
        agent_d_4 = _sql_in_expr("d.agent_type", agent_vals, 4)
        agent_5 = _sql_in_expr("agent_type", agent_vals, 5)
        until_day_extra: list[Any] = [until_day] if until_day is not None else []
        until_ts_extra: list[Any] = [until_ts] if until_ts is not None else []
        ud_4 = f"AND day <= ${4 + len(agent_extra)}" if until_day is not None else ""
        ud_d_4 = f"AND d.day <= ${4 + len(agent_extra)}" if until_day is not None else ""
        ut_4 = f"AND occurred_at < ${4 + len(agent_extra)}" if until_ts is not None else ""
        ut_5 = f"AND occurred_at < ${5 + len(agent_extra)}" if until_ts is not None else ""
        daily_end = f"(${4 + len(agent_extra)}::date + 1)"
        session_start_param = f"${5 + len(agent_extra)}"
        session_end_param = f"${6 + len(agent_extra)}"
        user_rollup = report_rollup(timezone, "$3::date", daily_end, user="$2", activity=True, tools=True)
        previous_rollup = report_rollup(timezone, "$3::date", "$4::date", user="$2", activity=True)
        weekly_start = f"($3::timestamptz AT TIME ZONE {SQL_ZONE})::date"
        weekly_end = f"(${4 + len(agent_extra)}::timestamptz AT TIME ZONE {SQL_ZONE})::date"
        weekly_rollup = report_rollup(timezone, weekly_start, weekly_end, user="$2", activity=True)
        request_rollup = report_rollup(timezone, "$3::date", daily_end, user="$2")

        agent_seen = _agent_seen_cte(agent_4, "AND user_identifier = $2") if agent_vals else ""
        seen_alias = "ag" if agent_vals else "s"
        seen_join = "LEFT JOIN agent_seen ag USING (user_identifier)" if agent_vals else ""

        async with report_connection(self.pool, org_id, timezone) as conn:
            seat_row = await conn.fetchrow(
                f"""
                WITH {_seat_fee_ctes(user_clause="AND user_identifier = $2", agent_clause=agent_4, group_by_user=False)}{agent_seen}
                SELECT
                    s.user_identifier,
                    COALESCE(s.display_name, s.user_identifier) AS display_name,
                    s.team_name,
                    s.is_licensed,
                    {_effective_seat_fee_select()},
                    {seen_alias}.first_seen_at,
                    {seen_alias}.last_seen_at,
                    ({seen_alias}.last_seen_at IS NULL OR {seen_alias}.last_seen_at < $3) AS is_dormant
                FROM seats s
                {seen_join}
                CROSS JOIN workspace_sub_meta wsm
                CROSS JOIN user_provider_subs ups
                WHERE s.org_id = $1 AND s.user_identifier = $2
                """,
                org_id,
                user_identifier,
                cutoff_dormant,
                *agent_extra,
            )

            if seat_row is None:
                seen_scope = f"FILTER (WHERE {agent_3.removeprefix('AND ')})" if agent_vals else ""
                fallback = await conn.fetchrow(
                    f"""
                    WITH fallback_stats AS (
                        SELECT
                            user_identifier,
                            (array_agg(team_name ORDER BY day DESC, agent_type, team_name))[1] AS team_name,
                            MIN(day) {seen_scope} AS first_day,
                            MAX(day) {seen_scope} AS last_day
                        FROM daily_user_stats
                        WHERE org_id = $1 AND user_identifier = $2
                        GROUP BY user_identifier
                    ),
                    workspace_sub_meta AS (
                        SELECT
                            EXISTS(
                                SELECT 1 FROM workspace_provider_subscriptions WHERE org_id = $1
                            ) AS has_provider_subs,
                            COALESCE(
                                NULLIF((SELECT app_settings->>'default_seat_cost_usd' FROM organizations WHERE id = $1), '')::numeric(10, 2)::float,
                                {float(DEFAULT_APP_SETTINGS["default_seat_cost_usd"])}
                            ) AS default_seat_cost_usd
                    ),
                    distinct_providers AS (
                        SELECT agent_type FROM daily_user_stats WHERE org_id = $1 AND user_identifier = $2 {agent_3}
                        UNION
                        SELECT agent_type FROM api_events WHERE org_id = $1 AND user_identifier = $2 {agent_3}
                        UNION
                        SELECT agent_type FROM tool_events WHERE org_id = $1 AND user_identifier = $2 {agent_3}
                        UNION
                        SELECT agent_type FROM activity_metrics WHERE org_id = $1 AND user_identifier = $2 {agent_3}
                    ),
                    user_provider_subs AS (
                        SELECT
                            COALESCE(SUM(wps.monthly_seat_cost_usd), 0)::float AS provider_seat_cost,
                            COUNT(wps.agent_type)::int AS matched_sub_count,
                            COALESCE(
                                json_agg(
                                    json_build_object(
                                        'agent_type', wps.agent_type,
                                        'plan_name', wps.plan_name,
                                        'monthly_seat_cost_usd', wps.monthly_seat_cost_usd::float,
                                        'billing_cycle', wps.billing_cycle
                                    )
                                    ORDER BY wps.agent_type
                                ) FILTER (WHERE wps.agent_type IS NOT NULL),
                                '[]'::json
                            )::text AS provider_subscriptions
                        FROM distinct_providers dp
                        JOIN workspace_provider_subscriptions wps
                          ON wps.org_id = $1 AND wps.agent_type = dp.agent_type
                    )
                    SELECT
                        fs.user_identifier,
                        fs.team_name,
                        fs.first_day,
                        fs.last_day,
                        wsm.has_provider_subs,
                        wsm.default_seat_cost_usd,
                        ups.provider_seat_cost,
                        ups.matched_sub_count,
                        ups.provider_subscriptions
                    FROM fallback_stats fs
                    CROSS JOIN workspace_sub_meta wsm
                    CROSS JOIN user_provider_subs ups
                    """,
                    org_id,
                    user_identifier,
                    *agent_extra,
                )
                if fallback is None:
                    return None
                fallback_map = dict(fallback)
                first_seen = (
                    datetime.combine(fallback_map["first_day"], datetime.min.time(), tzinfo=UTC)
                    if fallback_map["first_day"]
                    else None
                )
                last_seen = (
                    datetime.combine(fallback_map["last_day"], datetime.min.time(), tzinfo=UTC)
                    if fallback_map["last_day"]
                    else None
                )
                has_subs = bool(fallback_map.get("has_provider_subs", False))
                default_seat_cost = float(
                    fallback_map["default_seat_cost_usd"]
                    if fallback_map.get("default_seat_cost_usd") is not None
                    else DEFAULT_APP_SETTINGS["default_seat_cost_usd"]
                )
                matched_count = int(fallback_map.get("matched_sub_count") or 0)
                provider_cost = float(fallback_map.get("provider_seat_cost") or 0.0)
                provider_subs = _parse_provider_subs(fallback_map.get("provider_subscriptions"))
                if matched_count > 0:
                    monthly_seat_cost = round(provider_cost, 2)
                    seat_cost_source = "provider_subscription"
                elif has_subs:
                    monthly_seat_cost = 0.0
                    seat_cost_source = "provider_subscription"
                else:
                    monthly_seat_cost = round(default_seat_cost, 2)
                    seat_cost_source = "workspace_default"
                profile = {
                    "user_identifier": fallback_map["user_identifier"],
                    "display_name": fallback_map["user_identifier"],
                    "team_name": fallback_map["team_name"] or "Unassigned",
                    "is_licensed": False,
                    "monthly_seat_cost": monthly_seat_cost,
                    "seat_cost_source": seat_cost_source,
                    "custom_seat_cost_override": False,
                    "provider_subscriptions": provider_subs,
                    "first_seen_at": first_seen.isoformat() if first_seen else None,
                    "last_seen_at": last_seen.isoformat() if last_seen else None,
                    "status": "dormant" if (last_seen is None or last_seen < cutoff_dormant) else "active",
                }
            else:
                seat_map = dict(seat_row)
                profile = {
                    "user_identifier": seat_map["user_identifier"],
                    "display_name": seat_map["display_name"],
                    "team_name": seat_map["team_name"],
                    "is_licensed": seat_map["is_licensed"],
                    "monthly_seat_cost": round(float(seat_map["monthly_seat_cost"]), 2),
                    "seat_cost_source": seat_map.get("seat_cost_source") or "workspace_default",
                    "custom_seat_cost_override": bool(seat_map.get("custom_seat_cost_override", False)),
                    "provider_subscriptions": _parse_provider_subs(seat_map.get("provider_subscriptions")),
                    "first_seen_at": (
                        seat_map["first_seen_at"].isoformat() if seat_map["first_seen_at"] else None
                    ),
                    "last_seen_at": (
                        seat_map["last_seen_at"].isoformat() if seat_map["last_seen_at"] else None
                    ),
                    "status": "dormant" if seat_map["is_dormant"] else "active",
                }

            time_by_day = await self._active_time_days(
                conn, org_id, min(prev_since_ts, weekly_since_ts), until_ts, None, agent_vals, user_identifier,
                timezone=timezone,
            )
            time_by_date = {r["day"]: (r["measured"], r["estimated"]) for r in time_by_day}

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
                FROM {user_rollup} d
                LEFT JOIN LATERAL ({matching_rate("d.org_id", "d.agent_type", "d.model")})
                    mp ON mp.billing_mode = 'per_token'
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
                FROM {previous_rollup} AS daily_stats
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
                    FROM {user_rollup} AS daily_stats
                    WHERE org_id = $1 AND user_identifier = $2 AND day >= $3 {agent_4} {ud_4}
                    GROUP BY day
                ),
                daily_sessions AS (
                    SELECT
                        (occurred_at AT TIME ZONE {SQL_ZONE})::date AS day,
                        COUNT(DISTINCT NULLIF(NULLIF(session_id, ''), 'unknown'))::int AS distinct_sessions
                    FROM api_events
                    WHERE org_id = $1 AND user_identifier = $2
                        AND occurred_at >= {session_start_param} AND occurred_at < {session_end_param} {agent_4}
                    GROUP BY 1
                )
                SELECT
                    COALESCE(r.day, s.day) AS day,
                    COALESCE(r.cost_usd, 0)::float AS cost_usd,
                    r.cost_requests, r.reported_cost_count, r.estimated_cost_count,
                    r.historical_cost_count, r.subscription_cost_count,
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
                since_ts,
                until_ts,
            )

            weekly_rows = await conn.fetch(
                f"""
                WITH weekly_api AS (
                    SELECT
                        {_week_start(f"occurred_at AT TIME ZONE {SQL_ZONE}")} AS week_start,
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
                    FROM {weekly_rollup} AS daily_stats
                    WHERE org_id = $1 AND user_identifier = $2 AND day >= {weekly_start} AND day < {weekly_end} {agent_4}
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
                    r.historical_cost_count, r.subscription_cost_count,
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
                FROM {request_rollup} AS daily_stats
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
                FROM {request_rollup} AS daily_stats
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
                    COUNT(*) FILTER (WHERE success IS FALSE)::int AS failed,
                    COALESCE(AVG(duration_ms) FILTER (WHERE duration_ms > 0), 0)::float AS avg_duration_ms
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
        current_time = _active_time_totals(time_by_day, since_day, until_day)
        previous_time = _active_time_totals(time_by_day, prev_since_day, _safe_date_sub(since_day, timedelta(days=1)))
        curr_hours = round(sum(current_time) / 3600.0, 2)
        prev_hours = round(sum(previous_time) / 3600.0, 2)
        active_source = _active_time_source(*current_time)
        previous_source = _active_time_source(*previous_time)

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
                "active_time_source": active_source,
                "active_hours_change_pct": _pct_change(curr_hours, prev_hours) if active_source == previous_source else None,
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
                    "active_hours": round(sum(time_by_date.get(r["day"], (0, 0))) / 3600.0, 2),
                    "active_time_source": _active_time_source(*time_by_date.get(r["day"], (0, 0))),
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
                    "active_hours": round(sum(timing) / 3600.0, 1),
                    "active_time_source": _active_time_source(*timing),
                    "errors": r["errors"],
                    "error_rate_pct": (
                        round((r["errors"] / (r["requests"] + r["errors"])) * 100.0, 2)
                        if (r["requests"] + r["errors"]) > 0
                        else 0.0
                    ),
                }
                for r in weekly_rows
                for timing in [_active_time_totals(
                    time_by_day, max(r["week_start"], weekly_since_day),
                    _safe_date_add(r["week_start"], timedelta(days=6)),
                )]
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
                    "failed": r["failed"],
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
        timezone: str = "UTC",
        kind: str = "all",
        search: str | None = None,
        sort_by: str = "occurred_at",
        sort_dir: str = "desc",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        _since_day, _until_day, since_ts, until_ts, _span = _resolve_date_window(
            days, start_date, end_date, timezone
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

        count_params = list(params)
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
            if rows:
                total = int(rows[0]["total_count"])
            elif offset > 0:
                count_row = await conn.fetchrow(
                    f"""
                    WITH combined AS (
                        {union_sql}
                    ),
                    filtered AS (
                        SELECT 1 FROM combined {search_clause}
                    )
                    SELECT COUNT(*)::int AS total_count FROM filtered
                    """,
                    *count_params,
                )
                total = int(count_row["total_count"]) if count_row else 0
            else:
                total = 0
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
        use_provider_pricing: bool = False,
        is_licensed: bool | None = None,
        is_licensed_set: bool = False,
        dormant_days: int = 14,
        actor: str | None = None,
    ) -> dict[str, Any] | None:
        cutoff_dormant = datetime.now(UTC) - timedelta(days=dormant_days)
        cleaned_display = (display_name or "").strip() or None if display_name_set else None
        cleaned_team = (team_name or "").strip() or "Unassigned" if team_name_set else None
        apply_manual_cost = monthly_seat_cost_set and monthly_seat_cost is not None and not use_provider_pricing
        cleaned_cost = (
            round(max(0.0, float(monthly_seat_cost)), 2)
            if apply_manual_cost and monthly_seat_cost is not None
            else None
        )

        from metis.config import settings

        created_seat = False
        async with tenant_connection(
            self.pool, org_id, transaction=settings.billing_enabled
        ) as conn:
            if settings.billing_enabled and is_licensed_set and is_licensed is True:
                from metis.cloud.billing import (
                    SeatLimitExceededError,
                    get_org_seat_limit,
                )

                await conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtext('metis.seats:' || $1::text))",
                    str(org_id),
                )
                seat_limit = await get_org_seat_limit(conn, org_id)
                if seat_limit is not None:
                    existing_licensed = await conn.fetchval(
                        """
                        SELECT is_licensed
                        FROM seats
                        WHERE org_id = $1 AND user_identifier = $2
                        FOR UPDATE
                        """,
                        org_id,
                        user_identifier,
                    )
                    needs_new_license = existing_licensed is False or (
                        existing_licensed is None
                        and await conn.fetchval(
                            """
                            SELECT 1
                            FROM daily_user_stats
                            WHERE org_id = $1 AND user_identifier = $2
                            LIMIT 1
                            """,
                            org_id,
                            user_identifier,
                        )
                        is not None
                    )
                    if needs_new_license:
                        licensed_count = int(
                            await conn.fetchval(
                                "SELECT COUNT(*) FROM seats WHERE org_id = $1 AND is_licensed = TRUE",
                                org_id,
                            )
                            or 0
                        )
                        if licensed_count + 1 > seat_limit:
                            raise SeatLimitExceededError(
                                seat_limit=seat_limit,
                                current_seats=licensed_count,
                                requested_seats=licensed_count + 1,
                            )
            row = await conn.fetchrow(
                f"""
                WITH prev AS (
                    SELECT
                        display_name,
                        team_name,
                        monthly_seat_cost::float AS monthly_seat_cost,
                        is_licensed,
                        custom_seat_cost_override
                    FROM seats
                    WHERE org_id = $1 AND user_identifier = $2
                ),
                {_seat_fee_ctes(user_clause="AND user_identifier = $2", group_by_user=False)}
                UPDATE seats s
                SET
                    display_name = CASE WHEN $3::boolean THEN $4 ELSE s.display_name END,
                    team_name = CASE WHEN $5::boolean THEN $6 ELSE s.team_name END,
                    monthly_seat_cost = CASE
                        WHEN $12::boolean AND s.custom_seat_cost_override THEN 0
                        WHEN $7::boolean THEN $8
                        ELSE s.monthly_seat_cost
                    END,
                    custom_seat_cost_override = CASE
                        WHEN $12::boolean THEN FALSE
                        WHEN $7::boolean THEN TRUE
                        ELSE s.custom_seat_cost_override
                    END,
                    is_licensed = CASE WHEN $9::boolean THEN $10 ELSE s.is_licensed END
                FROM prev
                CROSS JOIN workspace_sub_meta wsm
                CROSS JOIN user_provider_subs ups
                WHERE s.org_id = $1 AND s.user_identifier = $2
                RETURNING
                    s.user_identifier,
                    COALESCE(s.display_name, s.user_identifier) AS display_name,
                    s.team_name,
                    s.is_licensed,
                    s.monthly_seat_cost::float AS raw_monthly_seat_cost,
                    {_effective_seat_fee_select()},
                    s.first_seen_at,
                    s.last_seen_at,
                    (s.last_seen_at IS NULL OR s.last_seen_at < $11) AS is_dormant,
                    COALESCE(prev.display_name, s.user_identifier) AS prev_display_name,
                    prev.team_name AS prev_team_name,
                    prev.monthly_seat_cost AS prev_monthly_seat_cost,
                    prev.is_licensed AS prev_is_licensed,
                    prev.custom_seat_cost_override AS prev_custom_seat_cost_override
                """,
                org_id,
                user_identifier,
                display_name_set,
                cleaned_display,
                team_name_set,
                cleaned_team or "Unassigned",
                apply_manual_cost,
                cleaned_cost if cleaned_cost is not None else 0.0,
                is_licensed_set,
                bool(is_licensed) if is_licensed is not None else True,
                cutoff_dormant,
                use_provider_pricing,
            )

            fallback_map: dict[str, Any] = {}
            if row is None:
                fallback = await conn.fetchrow(
                    f"""
                    WITH stats_bounds AS (
                        SELECT MIN(day) AS first_day, MAX(day) AS last_day
                        FROM daily_user_stats
                        WHERE org_id = $1 AND user_identifier = $2
                        HAVING COUNT(*) > 0
                    ),
                    {_seat_fee_ctes(user_clause="AND user_identifier = $2", group_by_user=False)}
                    SELECT
                        sb.first_day,
                        sb.last_day,
                        wsm.has_provider_subs,
                        wsm.default_seat_cost_usd,
                        ups.provider_seat_cost,
                        ups.matched_sub_count,
                        ups.provider_subscriptions
                    FROM stats_bounds sb
                    CROSS JOIN workspace_sub_meta wsm
                    CROSS JOIN user_provider_subs ups
                    """,
                    org_id,
                    user_identifier,
                )
                if fallback is None:
                    return None
                fallback_map = dict(fallback)
                created_seat = True
                first_seen = (
                    datetime.combine(fallback_map["first_day"], datetime.min.time(), tzinfo=UTC)
                    if fallback_map["first_day"]
                    else None
                )
                last_seen = (
                    datetime.combine(fallback_map["last_day"], datetime.min.time(), tzinfo=UTC)
                    if fallback_map["last_day"]
                    else None
                )
                default_seat_cost = float(
                    fallback_map["default_seat_cost_usd"]
                    if fallback_map.get("default_seat_cost_usd") is not None
                    else DEFAULT_APP_SETTINGS["default_seat_cost_usd"]
                )
                row = await conn.fetchrow(
                    """
                    INSERT INTO seats (
                        org_id, user_identifier, display_name, team_name,
                        is_licensed, monthly_seat_cost, custom_seat_cost_override,
                        first_seen_at, last_seen_at
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $13::boolean, $7, $8)
                    ON CONFLICT (org_id, user_identifier) DO UPDATE SET
                        display_name = CASE WHEN $10::boolean THEN EXCLUDED.display_name ELSE seats.display_name END,
                        team_name = CASE WHEN $11::boolean THEN EXCLUDED.team_name ELSE seats.team_name END,
                        is_licensed = CASE WHEN $12::boolean THEN EXCLUDED.is_licensed ELSE seats.is_licensed END,
                        monthly_seat_cost = CASE
                            WHEN $14::boolean AND seats.custom_seat_cost_override THEN 0
                            WHEN $13::boolean THEN EXCLUDED.monthly_seat_cost
                            ELSE seats.monthly_seat_cost
                        END,
                        custom_seat_cost_override = CASE
                            WHEN $14::boolean THEN FALSE
                            WHEN $13::boolean THEN TRUE
                            ELSE seats.custom_seat_cost_override
                        END
                    RETURNING
                        user_identifier,
                        COALESCE(display_name, user_identifier) AS display_name,
                        team_name,
                        is_licensed,
                        monthly_seat_cost::float AS monthly_seat_cost,
                        custom_seat_cost_override,
                        first_seen_at,
                        last_seen_at,
                        (last_seen_at IS NULL OR last_seen_at < $9) AS is_dormant
                    """,
                    org_id,
                    user_identifier,
                    cleaned_display,
                    cleaned_team or "Unassigned",
                    bool(is_licensed) if is_licensed_set and is_licensed is not None else False,
                    cleaned_cost if cleaned_cost is not None else default_seat_cost,
                    first_seen,
                    last_seen,
                    cutoff_dormant,
                    display_name_set,
                    team_name_set,
                    is_licensed_set,
                    apply_manual_cost,
                    use_provider_pricing,
                )

        row_map = dict(row)
        is_override = bool(row_map.get("custom_seat_cost_override", False))
        raw_manual_cost = float(row_map.get("raw_monthly_seat_cost", row_map["monthly_seat_cost"]))
        if created_seat:
            has_subs = bool(fallback_map.get("has_provider_subs", False))
            matched_count = int(fallback_map.get("matched_sub_count") or 0)
            provider_cost = float(fallback_map.get("provider_seat_cost") or 0.0)
            provider_subs = _parse_provider_subs(fallback_map.get("provider_subscriptions"))
            if is_override:
                effective_cost = raw_manual_cost
                seat_source = "custom_override"
            elif matched_count > 0:
                effective_cost = provider_cost
                seat_source = "provider_subscription"
            elif has_subs:
                effective_cost = 0.0
                seat_source = "provider_subscription"
            else:
                effective_cost = float(
                    fallback_map["default_seat_cost_usd"]
                    if fallback_map.get("default_seat_cost_usd") is not None
                    else DEFAULT_APP_SETTINGS["default_seat_cost_usd"]
                )
                seat_source = "workspace_default"
        else:
            effective_cost = float(row_map["monthly_seat_cost"])
            seat_source = row_map.get("seat_cost_source") or "workspace_default"
            provider_subs = _parse_provider_subs(row_map.get("provider_subscriptions"))

        profile = {
            "user_identifier": row_map["user_identifier"],
            "display_name": row_map["display_name"],
            "team_name": row_map["team_name"],
            "is_licensed": row_map["is_licensed"],
            "monthly_seat_cost": round(effective_cost, 2),
            "seat_cost_source": seat_source,
            "custom_seat_cost_override": is_override,
            "provider_subscriptions": provider_subs,
            "first_seen_at": row_map["first_seen_at"].isoformat() if row_map["first_seen_at"] else None,
            "last_seen_at": row_map["last_seen_at"].isoformat() if row_map["last_seen_at"] else None,
            "status": "dormant" if row_map["is_dormant"] else "active",
        }

        if actor is not None:
            row_keys = set(row_map.keys())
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
                prev_display = row_map["prev_display_name"]
                prev_team = row_map["prev_team_name"]
                prev_cost = round(float(row_map["prev_monthly_seat_cost"]), 2)
                prev_licensed = bool(row_map["prev_is_licensed"])
                prev_override = bool(row_map.get("prev_custom_seat_cost_override", False))

                if display_name_set and profile["display_name"] != prev_display:
                    diff["display_name"] = {"from": prev_display, "to": profile["display_name"]}
                    summary_parts.append(
                        f'name "{prev_display}" → "{profile["display_name"]}"'
                    )
                if team_name_set and profile["team_name"] != prev_team:
                    diff["team_name"] = {"from": prev_team, "to": profile["team_name"]}
                    summary_parts.append(f'team "{prev_team}" → "{profile["team_name"]}"')
                if is_override != prev_override:
                    diff["custom_seat_cost_override"] = {"from": prev_override, "to": is_override}
                    if not is_override:
                        summary_parts.append("switched to automatic provider pricing")
                rounded_manual = round(raw_manual_cost, 2)
                if apply_manual_cost and rounded_manual != prev_cost:
                    diff["monthly_seat_cost"] = {
                        "from": prev_cost,
                        "to": rounded_manual,
                    }
                    summary_parts.append(
                        f"seat cost ${prev_cost:.2f} → ${rounded_manual:.2f}/mo"
                    )
                elif is_override and not prev_override:
                    summary_parts.append(
                        f"enabled custom seat cost override (${rounded_manual:.2f}/mo)"
                    )
                if is_licensed_set and profile["is_licensed"] != prev_licensed:
                    diff["is_licensed"] = {"from": prev_licensed, "to": profile["is_licensed"]}
                    summary_parts.append(
                        "marked licensed" if profile["is_licensed"] else "marked unlicensed"
                    )

                if diff:
                    budget_only = set(diff.keys()).issubset({"monthly_seat_cost", "custom_seat_cost_override"})
                    category = "budget" if budget_only else "account"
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
        team_name: str | None = None,
        monthly_seat_cost: Decimal | None = None,
        use_provider_pricing: bool = False,
        is_licensed: bool | None = None,
        actor: str,
    ) -> int | None:
        """Patch existing seats atomically and audit changed fields once per batch."""
        from metis.config import settings

        unique_ids = list(dict.fromkeys(identifiers))
        effective_manual_cost = None if use_provider_pricing else monthly_seat_cost
        async with tenant_connection(self.pool, org_id, transaction=True) as conn:
            if settings.billing_enabled and is_licensed is True:
                await conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtext('metis.seats:' || $1::text))",
                    str(org_id),
                )
            existing = await conn.fetch(
                """
                SELECT user_identifier, team_name, monthly_seat_cost, custom_seat_cost_override, is_licensed
                FROM seats
                WHERE org_id = $1 AND user_identifier = ANY($2::text[])
                ORDER BY user_identifier
                FOR UPDATE
                """,
                org_id,
                unique_ids,
            )
            if len(existing) != len(unique_ids):
                return None

            if settings.billing_enabled and is_licensed is True:
                newly_licensed = sum(1 for row in existing if not row["is_licensed"])
                if newly_licensed > 0:
                    from metis.cloud.billing import (
                        SeatLimitExceededError,
                        get_org_seat_limit,
                    )

                    seat_limit = await get_org_seat_limit(conn, org_id)
                    if seat_limit is not None:
                        current_licensed = int(
                            await conn.fetchval(
                                "SELECT COUNT(*) FROM seats WHERE org_id = $1 AND is_licensed = TRUE",
                                org_id,
                            )
                            or 0
                        )
                        if current_licensed + newly_licensed > seat_limit:
                            raise SeatLimitExceededError(
                                seat_limit=seat_limit,
                                current_seats=current_licensed,
                                requested_seats=current_licensed + newly_licensed,
                            )

            rows = await conn.fetch(
                """
                UPDATE seats
                SET team_name = COALESCE($3::text, team_name),
                    monthly_seat_cost = CASE
                        WHEN $5::boolean AND custom_seat_cost_override THEN 0
                        ELSE COALESCE($4::numeric, monthly_seat_cost)
                    END,
                    custom_seat_cost_override = CASE
                        WHEN $5::boolean THEN FALSE
                        WHEN $4::numeric IS NOT NULL THEN TRUE
                        ELSE custom_seat_cost_override
                    END,
                    is_licensed = COALESCE($6::boolean, is_licensed)
                WHERE org_id = $1 AND user_identifier = ANY($2::text[])
                  AND (($3::text IS NOT NULL AND team_name IS DISTINCT FROM $3)
                    OR ($4::numeric IS NOT NULL AND (monthly_seat_cost IS DISTINCT FROM $4 OR NOT custom_seat_cost_override))
                    OR ($5::boolean AND custom_seat_cost_override IS TRUE)
                    OR ($6::boolean IS NOT NULL AND is_licensed IS DISTINCT FROM $6))
                RETURNING user_identifier, team_name, monthly_seat_cost, custom_seat_cost_override, is_licensed
                """,
                org_id,
                unique_ids,
                team_name,
                effective_manual_cost,
                use_provider_pricing,
                is_licensed,
            )
            if not rows:
                return 0

            previous = {row["user_identifier"]: row for row in existing}
            changes: dict[str, Any] = {}
            for key in ("team_name", "monthly_seat_cost", "custom_seat_cost_override", "is_licensed"):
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
                category="account" if ("team_name" in changes or "is_licensed" in changes) else "budget",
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

    @staticmethod
    async def record_discovered_seats(
        connection: asyncpg.Connection,
        rows: list[tuple[UUID, datetime, str, str]],
    ) -> None:
        """Record telemetry seat discoveries in the worker's transaction."""
        await connection.execute(
            """
            INSERT INTO audit_logs (
                org_id, occurred_at, actor, category, action, entity_type, entity_id, summary, changes
            )
            SELECT org_id, occurred_at, 'system (telemetry)', 'account', 'account.discovered',
                   'seat', user_id, 'New account discovered from telemetry: ' || user_id || ' (' || team || ')',
                   jsonb_build_object('team_name', jsonb_build_object('from', NULL::text, 'to', team))
            FROM unnest($1::uuid[], $2::timestamptz[], $3::text[], $4::text[])
                AS rows(org_id, occurred_at, user_id, team)
            """,
            *zip(*rows, strict=True),
        )

    async def get_audit_logs(
        self,
        org_id: UUID,
        *,
        days: int = 30,
        start_date: date | None = None,
        end_date: date | None = None,
        timezone: str = "UTC",
        category: str | None = None,
        actor: str | None = None,
        entity_type: str | None = None,
        entity_id: str | None = None,
        search: str | None = None,
        sort_by: Literal["occurred_at", "actor", "category", "action"] = "occurred_at",
        sort_dir: Literal["asc", "desc"] = "desc",
        limit: int = 200,
        offset: int = 0,
    ) -> dict[str, Any]:
        _since_day, _until_day, since_ts, until_ts, span_days = _resolve_date_window(
            days, start_date, end_date, timezone
        )
        sort_columns = {
            "occurred_at": "occurred_at",
            "actor": "LOWER(actor)",
            "category": "category",
            "action": "action",
        }
        order_col = sort_columns.get(sort_by, "occurred_at")
        order_dir = "ASC" if sort_dir.lower() == "asc" else "DESC"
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
        if entity_type:
            params.append(entity_type)
            clauses.append(f"entity_type = ${len(params)}")
        if entity_id:
            params.append(entity_id)
            clauses.append(f"entity_id = ${len(params)}")
        if search:
            params.append(f"%{search.strip()}%")
            idx = len(params)
            clauses.append(
                f"(summary ILIKE ${idx} OR entity_id ILIKE ${idx} OR action ILIKE ${idx} OR actor ILIKE ${idx})"
            )

        where_sql = " AND ".join(clauses)
        count_params = list(params)
        params.append(limit)
        limit_idx = len(params)
        params.append(offset)
        offset_idx = len(params)

        async with tenant_connection(self.pool, org_id) as conn:
            matched_total = int(
                await conn.fetchval(
                    f"SELECT COUNT(*)::int FROM audit_logs WHERE {where_sql}",
                    *count_params,
                )
                or 0
            )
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
                ORDER BY {order_col} {order_dir}, id DESC
                LIMIT ${limit_idx}
                OFFSET ${offset_idx}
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
            "collector": 0,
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
            "total": matched_total,
            "limit": limit,
            "offset": offset,
            "summary": {
                "total_changes": total_changes,
                "by_category": by_category,
                "unique_actors": len(actors),
                "latest_change_at": latest_change_at,
            },
            "actors": actors,
            "changes": entries,
        }

    @staticmethod
    async def _exporter_metrics(
        conn: asyncpg.Connection,
        org_id: UUID,
        since: datetime,
        until: datetime,
        team_vals: list[str] | None,
        agent_vals: list[str] | None,
        *,
        groups: tuple[str, ...],
    ) -> dict[str, list[dict[str, Any]]]:
        group_by_metric = {metric: group for group in groups for metric in EXPORTER_METRIC_GROUPS[group]}
        params: list[Any] = [org_id, since, until, list(group_by_metric)]
        team_filter = _sql_in_clause("team_name", team_vals, params)
        agent_filter = _sql_in_clause("agent_type", agent_vals, params)
        rows = await conn.fetch(
            f"""
            WITH points AS NOT MATERIALIZED (
                SELECT occurred_at, started_at, series_id, agent_type, model, metric_name, source_metric,
                       cumulative, total, bounds, bucket_counts
                FROM genai_metric_points
                WHERE org_id = $1 AND occurred_at >= $2 AND occurred_at < $3
                  AND metric_name = ANY($4::text[]) {team_filter} {agent_filter}
            ), baselines AS (
                SELECT prior.*
                FROM (SELECT DISTINCT series_id, started_at FROM points WHERE cumulative) streams
                CROSS JOIN LATERAL (
                    SELECT occurred_at, started_at, series_id, agent_type, model, metric_name, source_metric,
                           cumulative, total, bounds, bucket_counts
                    FROM genai_metric_points p
                    WHERE p.org_id = $1 AND p.series_id = streams.series_id
                      AND p.started_at = streams.started_at AND p.occurred_at < $2 AND p.cumulative
                    ORDER BY p.occurred_at DESC LIMIT 1
                ) prior
            ), with_previous AS (
                SELECT *,
                    LAG(total) OVER series AS previous_total,
                    LAG(bucket_counts) OVER series AS previous_buckets
                FROM (SELECT * FROM points WHERE cumulative UNION ALL SELECT * FROM baselines) entries
                WINDOW series AS (PARTITION BY series_id, started_at ORDER BY occurred_at)
            ), deltas AS (
                SELECT agent_type, model, metric_name, source_metric, bounds,
                    total - COALESCE(previous_total, 0) AS amount,
                    CASE WHEN previous_buckets IS NOT NULL THEN
                        ARRAY(SELECT bucket_counts[i] - previous_buckets[i]
                              FROM generate_subscripts(bucket_counts, 1) i ORDER BY i)
                        ELSE bucket_counts END AS counts
                FROM with_previous
                WHERE occurred_at >= $2
                  AND (previous_total IS NOT NULL OR started_at >= $2)
                UNION ALL
                SELECT agent_type, model, metric_name, source_metric, bounds, total, bucket_counts
                FROM points WHERE NOT cumulative
            ), valid_deltas AS (
                SELECT * FROM deltas
                WHERE amount >= 0 AND NOT EXISTS (SELECT 1 FROM unnest(counts) n WHERE n < 0)
            ), distribution_inputs AS (
                -- Identical bucket vectors can share one expansion, weighted by their point count.
                SELECT agent_type, model, metric_name, source_metric, bounds, counts,
                       SUM(amount) AS amount, COUNT(*) AS point_count
                FROM valid_deltas
                GROUP BY 1, 2, 3, 4, 5, 6
            ), totals AS (
                SELECT agent_type, model, metric_name, source_metric, SUM(amount) AS total
                FROM distribution_inputs
                GROUP BY 1, 2, 3, 4
            ), buckets AS (
                SELECT agent_type, model, metric_name, source_metric, bounds[i] AS upper_ms,
                       SUM(counts[i] * point_count)::bigint AS bucket_count
                FROM distribution_inputs CROSS JOIN LATERAL generate_subscripts(counts, 1) i
                GROUP BY 1, 2, 3, 4, 5
            ), distribution AS (
                SELECT *,
                    SUM(bucket_count) OVER (PARTITION BY agent_type, model, metric_name, source_metric
                        ORDER BY upper_ms NULLS LAST) AS cumulative_count,
                    SUM(bucket_count) OVER (PARTITION BY agent_type, model, metric_name, source_metric) AS samples
                FROM buckets
            ), percentiles AS (
                SELECT agent_type, model, metric_name, source_metric, MAX(samples)::bigint AS samples,
                       MIN(upper_ms) FILTER (WHERE cumulative_count >= samples * 0.50) AS p50_upper_ms,
                       MIN(upper_ms) FILTER (WHERE cumulative_count >= samples * 0.95) AS p95_upper_ms,
                       COALESCE(SUM(bucket_count) FILTER (WHERE upper_ms <= 1000), 0)::bigint AS within_one_second
                FROM distribution WHERE samples > 0 GROUP BY 1, 2, 3, 4
            ), reported AS (
                SELECT totals.*, COALESCE(percentiles.samples, 0) AS samples,
                       percentiles.p50_upper_ms, percentiles.p95_upper_ms, percentiles.within_one_second
                FROM totals LEFT JOIN percentiles USING (agent_type, model, metric_name, source_metric)
                WHERE percentiles.samples > 0 OR left(totals.metric_name, 8) <> 'latency_'
            )
            SELECT agent_type, model, metric_name, source_metric, total, samples,
                   CASE WHEN left(metric_name, 8) = 'latency_' THEN p50_upper_ms END AS p50_upper_ms,
                   CASE WHEN left(metric_name, 8) = 'latency_' THEN p95_upper_ms END AS p95_upper_ms,
                   CASE WHEN metric_name IN ('latency_first_token','latency_first_chunk','latency_first_model_message')
                        THEN within_one_second END AS within_one_second
            FROM reported
            ORDER BY samples DESC, total DESC, agent_type, model, metric_name, source_metric
            """,
            *params,
        )
        result: dict[str, list[dict[str, Any]]] = {group: [] for group in groups}
        for row in rows:
            result[group_by_metric[row["metric_name"]]].append(dict(row))
        return result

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
            days, start_date, end_date, timezone
        )
        prev_since_day = _safe_date_sub(since_day, timedelta(days=span_days))
        prev_since_ts = report_midnight(prev_since_day, timezone)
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
        window_end = f"LEAST(NOW(), ${len(event_params)}::timestamptz)" if event_until_f else "NOW()"
        prev_event_params = [*event_params, prev_since_ts]
        prev_since_param = f"${len(prev_event_params)}"

        result: dict[str, Any] = {"days": span_days}
        async with report_connection(self.pool, org_id, timezone) as conn:
            exporter_section = "reliability" if section == "reliability_exporter" else section
            groups = tuple(EXPORTER_METRIC_GROUPS) if exporter_section is None else {
                "spend": ("exporter_tokens", "exporter_cost"),
                "reliability": ("exporter_latency", "exporter_reliability_activity"),
                "productivity": ("exporter_productivity",),
                "mcp": ("exporter_mcp", "exporter_mcp_latency"),
                "adoption": (),
                "reliability_overview": (),
            }[exporter_section]
            if groups:
                result.update(await self._exporter_metrics(
                    conn, org_id, since_ts, until_ts, team_vals, agent_vals, groups=groups,
                ))
            if section in (None, "productivity"):
                # 1. Productivity metrics (loc_added, loc_removed, commits, prs) from activity_metrics
                prod_daily_rows = await conn.fetch(
                    f"""
                    SELECT
                        (occurred_at >= $2) AS is_current,
                        DATE(occurred_at AT TIME ZONE {SQL_ZONE}) AS day,
                        COALESCE(SUM(value) FILTER (WHERE metric_name = 'loc_added'), 0) AS loc_added,
                        COALESCE(SUM(value) FILTER (WHERE metric_name = 'loc_removed'), 0) AS loc_removed,
                        COALESCE(SUM(value) FILTER (WHERE metric_name = 'commits'), 0) AS commits,
                        COALESCE(SUM(value) FILTER (WHERE metric_name = 'prs'), 0) AS prs
                    FROM activity_metrics e {roster_join}
                    WHERE e.org_id = $1
                      AND occurred_at >= {prev_since_param}
                      {event_until_f}
                      {event_team_f}
                      {event_agent_f}
                      AND metric_name IN ('loc_added', 'loc_removed', 'commits', 'prs')
                    GROUP BY 1, 2
                    ORDER BY 2 ASC
                    """,
                    *prev_event_params,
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

                tools_by_day = await conn.fetch(
                    f"""
                    SELECT (e.occurred_at >= $2) AS is_current,
                           (e.occurred_at AT TIME ZONE {SQL_ZONE})::date AS day,
                           COUNT(*) AS tool_events,
                           COUNT(*) FILTER (WHERE e.success IS TRUE) AS successful_tools
                    FROM tool_events e {roster_join}
                    WHERE e.org_id = $1 AND e.occurred_at >= {prev_since_param}
                        {event_until_f} {event_team_f} {event_agent_f}
                    GROUP BY 1, 2 ORDER BY 2
                    """,
                    *prev_event_params,
                )

                curr_prod_rows = [r for r in prod_daily_rows if r.get("is_current", True)]
                prev_prod_rows = [r for r in prod_daily_rows if not r.get("is_current", True)]
                curr_tools_rows = [r for r in tools_by_day if r.get("is_current", True)]
                prev_tools_rows = [r for r in tools_by_day if not r.get("is_current", True)]

                def _prod_summary(
                    p_rows: list[Any], t_rows: list[Any]
                ) -> dict[str, int | float]:
                    loc_added = sum(int(r["loc_added"] or 0) for r in p_rows)
                    loc_removed = sum(int(r["loc_removed"] or 0) for r in p_rows)
                    commits = sum(int(r["commits"] or 0) for r in p_rows)
                    prs = sum(int(r["prs"] or 0) for r in p_rows)
                    return {
                        "loc_added": loc_added,
                        "loc_removed": loc_removed,
                        "net_loc": loc_added - loc_removed,
                        "commits": commits,
                        "prs": prs,
                        "loc_per_commit": round(loc_added / commits, 1) if commits > 0 else 0.0,
                        "tool_events": sum(int(r["tool_events"] or 0) for r in t_rows),
                        "successful_tools": sum(int(r["successful_tools"] or 0) for r in t_rows),
                    }

                result["productivity"] = {
                    "summary": _prod_summary(curr_prod_rows, curr_tools_rows),
                    "previous_summary": _prod_summary(prev_prod_rows, prev_tools_rows),
                    "daily": [
                        {
                            "day": r["day"].isoformat(),
                            "loc_added": int(r["loc_added"] or 0),
                            "loc_removed": int(r["loc_removed"] or 0),
                            "commits": int(r["commits"] or 0),
                            "prs": int(r["prs"] or 0),
                        }
                        for r in curr_prod_rows
                    ],
                    "tool_activity": [
                        {"day": r["day"].isoformat(), "tool_events": r["tool_events"],
                         "successful_tools": r["successful_tools"]}
                        for r in curr_tools_rows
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
                        COALESCE(AVG(duration_ms) FILTER (WHERE duration_ms > 0), 0) AS avg_duration_ms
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
                            (occurred_at >= $2) AS is_current,
                            session_id,
                            COUNT(*) AS turns,
                            COUNT(DISTINCT NULLIF(NULLIF(LOWER(e.model), ''), 'unknown')) AS models,
                            COALESCE(SUM(cost_usd), 0) AS cost_usd,
                            BOOL_AND(COALESCE(cost_source IN ('reported', 'estimated'), cost_usd > 0)) AS fully_priced,
                            COALESCE(SUM(input_tokens + output_tokens + cache_read_tokens + cache_creation_tokens), 0) AS tokens,
                            EXTRACT(EPOCH FROM (MAX(occurred_at) - MIN(occurred_at))) / 60.0 AS duration_min
                        FROM api_events e {roster_join}
                        WHERE e.org_id = $1
                          AND occurred_at >= {prev_since_param}
                          AND event_type = 'api_request'
                          AND session_id IS NOT NULL
                          AND session_id <> ''
                          AND session_id <> 'unknown'
                          {event_until_f}
                          {event_team_f}
                          {event_agent_f}
                        GROUP BY (occurred_at >= $2), e.user_identifier, e.agent_type, e.session_id
                    ),
                    curr AS (
                        SELECT
                            COUNT(*) AS total_sessions,
                            COUNT(*) FILTER (WHERE models > 0) AS model_observed_sessions,
                            COUNT(*) FILTER (WHERE models > 1) AS multi_model_sessions,
                            COALESCE(AVG(turns), 0) AS avg_turns,
                            COALESCE(PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY turns), 0) AS median_turns,
                            COALESCE(PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY turns), 0) AS p90_turns,
                            COALESCE(AVG(cost_usd) FILTER (WHERE fully_priced), 0) AS avg_cost_usd,
                            COUNT(*) FILTER (WHERE fully_priced) AS priced_sessions,
                            COALESCE(AVG(tokens), 0) AS avg_tokens,
                            COALESCE(AVG(duration_min), 0) AS avg_duration_min
                        FROM per_session
                        WHERE is_current
                    ),
                    prev AS (
                        SELECT
                            COUNT(*) AS prev_total_sessions,
                            COUNT(*) FILTER (WHERE models > 0) AS prev_model_observed_sessions,
                            COUNT(*) FILTER (WHERE models > 1) AS prev_multi_model_sessions,
                            COALESCE(AVG(turns), 0) AS prev_avg_turns,
                            COALESCE(PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY turns), 0) AS prev_median_turns,
                            COALESCE(PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY turns), 0) AS prev_p90_turns,
                            COALESCE(AVG(cost_usd) FILTER (WHERE fully_priced), 0) AS prev_avg_cost_usd,
                            COUNT(*) FILTER (WHERE fully_priced) AS prev_priced_sessions,
                            COALESCE(AVG(tokens), 0) AS prev_avg_tokens,
                            COALESCE(AVG(duration_min), 0) AS prev_avg_duration_min
                        FROM per_session
                        WHERE NOT is_current
                    )
                    SELECT curr.*, prev.*
                    FROM curr
                    CROSS JOIN prev
                    """,
                    *prev_event_params,
                )

                sess_bucket_rows = await conn.fetch(
                    f"""
                    WITH per_session AS (
                        SELECT
                            session_id,
                            COUNT(*) AS turns,
                            COALESCE(SUM(cost_usd), 0) AS cost_usd,
                            BOOL_AND(COALESCE(cost_source IN ('reported', 'estimated'), cost_usd > 0)) AS fully_priced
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
                        GROUP BY e.user_identifier, e.agent_type, e.session_id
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
                def _sess_summary(prefix: str = "") -> dict[str, int | float]:
                    if not sess_summary_row:
                        return {
                            "total_sessions": 0,
                            "model_observed_sessions": 0,
                            "multi_model_sessions": 0,
                            "avg_turns": 0.0,
                            "median_turns": 0.0,
                            "p90_turns": 0.0,
                            "priced_sessions": 0,
                            "avg_cost_usd": 0.0,
                            "avg_tokens": 0.0,
                            "avg_duration_min": 0.0,
                        }
                    return {
                        "total_sessions": int(sess_summary_row.get(f"{prefix}total_sessions") or 0),
                        "model_observed_sessions": int(sess_summary_row.get(f"{prefix}model_observed_sessions") or 0),
                        "multi_model_sessions": int(sess_summary_row.get(f"{prefix}multi_model_sessions") or 0),
                        "avg_turns": round(float(sess_summary_row.get(f"{prefix}avg_turns") or 0.0), 1),
                        "median_turns": round(float(sess_summary_row.get(f"{prefix}median_turns") or 0.0), 1),
                        "p90_turns": round(float(sess_summary_row.get(f"{prefix}p90_turns") or 0.0), 1),
                        "priced_sessions": int(sess_summary_row.get(f"{prefix}priced_sessions") or 0),
                        "avg_cost_usd": round(float(sess_summary_row.get(f"{prefix}avg_cost_usd") or 0.0), 4),
                        "avg_tokens": round(float(sess_summary_row.get(f"{prefix}avg_tokens") or 0.0), 0),
                        "avg_duration_min": round(float(sess_summary_row.get(f"{prefix}avg_duration_min") or 0.0), 1),
                    }

                result["session_depth"] = {
                    "summary": _sess_summary(),
                    "previous_summary": _sess_summary("prev_"),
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
                tz_name = report_zone(timezone).key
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
                history_team_f = _sql_in_expr("COALESCE(s.team_name, d.team_name, 'Unassigned')", team_vals, 3)
                coh_team_f = _sql_in_clause("s.team_name", team_vals, coh_params)
                coh_agent_f = _sql_in_clause("agent_type", agent_vals, coh_params)
                coh_params.append(until_day)
                cohort_end = f"(${len(coh_params)}::date + 1)"
                cohort_stats = report_rollup(timezone, "$2::date", cohort_end)
                history_stats = report_rollup(timezone, None, cohort_end)
                coh_until_f = f"AND day <= ${len(coh_params)}"

                cohort_rows = await conn.fetch(
                    f"""
                    WITH user_activity AS (
                        SELECT
                            user_identifier,
                            COUNT(DISTINCT day) FILTER (WHERE request_count > 0) AS active_days,
                            COALESCE(SUM(request_count), 0) AS requests,
                            COALESCE(SUM(cost_usd), 0) AS cost_usd
                        FROM {cohort_stats} AS daily_stats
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
                adoption_history = await conn.fetchrow(
                    f"""
                    WITH activity AS MATERIALIZED (
                        SELECT DISTINCT d.user_identifier, d.day, d.agent_type
                        FROM {history_stats} d LEFT JOIN seats s USING (org_id, user_identifier)
                        WHERE d.org_id = $1 AND d.request_count > 0 {coh_until_f} {coh_agent_f} {history_team_f}
                    ), first_uses AS (
                        SELECT user_identifier, MIN(day) AS first_day
                        FROM activity GROUP BY user_identifier HAVING MIN(day) >= $2
                    ), developers AS (
                        SELECT f.user_identifier, f.first_day,
                               BOOL_OR(a.day BETWEEN f.first_day + 7 AND f.first_day + 13) AS returned_week_two,
                               BOOL_OR(a.day BETWEEN f.first_day + 21 AND f.first_day + 27) AS returned_week_four
                        FROM first_uses f JOIN activity a USING (user_identifier)
                        GROUP BY f.user_identifier, f.first_day
                    ), maturity AS (
                        SELECT *, LEAST(${len(coh_params)}::date, (NOW() AT TIME ZONE {SQL_ZONE})::date - 1) - first_day AS age
                        FROM developers
                    ), retention AS (
                        SELECT {_week_start("first_day")} AS cohort_week,
                               COUNT(*) AS new_developers, COUNT(*) FILTER (WHERE age >= 13) AS eligible_week_two,
                               COUNT(*) FILTER (WHERE age >= 13 AND returned_week_two) AS retained_week_two,
                               COUNT(*) FILTER (WHERE age >= 27) AS eligible_week_four,
                               COUNT(*) FILTER (WHERE age >= 27 AND returned_week_four) AS retained_week_four
                        FROM maturity GROUP BY 1
                    ), developer_usage AS (
                        SELECT user_identifier,
                               COUNT(DISTINCT agent_type) FILTER (WHERE day >= $2) AS providers,
                               MAX(day) FILTER (WHERE day < $2) AS previous_day,
                               MIN(day) FILTER (WHERE day >= $2) AS return_day
                        FROM activity GROUP BY user_identifier
                    )
                    SELECT COUNT(*) FILTER (WHERE providers > 0) AS active_developers,
                           COUNT(*) FILTER (WHERE providers > 1) AS multi_provider_developers,
                           COUNT(*) FILTER (WHERE return_day - previous_day >= 28) AS returning_developers,
                           (SELECT COALESCE(jsonb_agg(retention ORDER BY cohort_week DESC), '[]')::text FROM retention)
                               AS retention
                    FROM developer_usage
                    """, *coh_params,
                )
                mix = dict(adoption_history) if adoption_history else {}
                result["adoption_retention"] = json.loads(mix.pop("retention", "[]"))
                result["adoption_mix"] = mix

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

            if section in (None, "reliability", "reliability_overview"):
                # 7. Client Version Drift (IT Fleet Hygiene)
                version_rows = await conn.fetch(
                    f"""
                    SELECT
                        agent_type,
                        client_surface,
                        COALESCE(NULLIF(client_version, ''), 'unknown') AS client_version,
                        COUNT(DISTINCT user_identifier) AS active_users,
                        COUNT(*) AS requests,
                        COUNT(*) FILTER (WHERE duration_ms > 0) AS timed_requests,
                        PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY duration_ms)
                            FILTER (WHERE duration_ms > 0) AS p95_ms,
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
                        "timed_requests": int(r.get("timed_requests") or 0),
                        "p95_ms": round(float(r["p95_ms"])) if r.get("p95_ms") is not None else None,
                        "last_seen_at": r["last_seen_at"].isoformat() if r["last_seen_at"] else None,
                    }
                    for r in version_rows
                ]
                result["client_versions"] = client_versions

            if section in (None, "reliability", "reliability_overview"):
                # 8. Model Latency Percentiles (P50 / P95 / P99) & Rate-Limit Reliability
                latency_summary_row = await conn.fetchrow(
                    f"""
                    WITH base_events AS MATERIALIZED (
                        SELECT (e.occurred_at >= $2) AS is_current,
                               (e.occurred_at AT TIME ZONE {SQL_ZONE})::date AS day,
                               e.event_type,
                               e.duration_ms,
                               e.error_type,
                               e.status_code
                        FROM api_events e {roster_join}
                        WHERE e.org_id = $1
                          AND occurred_at >= {prev_since_param}
                          AND event_type IN ('api_request', 'api_error')
                          {event_until_f}
                          {event_team_f}
                          {event_agent_f}
                    ), request_activity AS (
                    SELECT day,
                        COUNT(*) FILTER (WHERE event_type = 'api_request') AS requests,
                        COUNT(*) FILTER (WHERE event_type = 'api_request' AND duration_ms > 0) AS timed_requests,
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
                    FROM base_events
                    WHERE is_current
                    GROUP BY GROUPING SETS ((day), ())
                    ), prev_activity AS (
                        SELECT
                            COUNT(*) FILTER (WHERE event_type = 'api_request') AS prev_requests,
                            COUNT(*) FILTER (WHERE event_type = 'api_request' AND duration_ms > 0)
                                AS prev_timed_requests,
                            COUNT(*) FILTER (WHERE event_type = 'api_error') AS prev_errors,
                            COUNT(*) FILTER (
                                WHERE event_type = 'api_error'
                                  AND (error_type IN ('rate_limit', 'overloaded') OR status_code IN (429, 529))
                            ) AS prev_rate_limit_errors,
                            COALESCE(
                                PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY duration_ms)
                                FILTER (WHERE event_type = 'api_request' AND duration_ms > 0),
                                0
                            ) AS prev_p50_ms,
                            COALESCE(
                                PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY duration_ms)
                                FILTER (WHERE event_type = 'api_request' AND duration_ms > 0),
                                0
                            ) AS prev_p95_ms,
                            COALESCE(
                                PERCENTILE_CONT(0.99) WITHIN GROUP (ORDER BY duration_ms)
                                FILTER (WHERE event_type = 'api_request' AND duration_ms > 0),
                                0
                            ) AS prev_p99_ms
                        FROM base_events
                        WHERE NOT is_current
                    ), error_statuses AS (
                        SELECT status_code::int AS status_code,
                               COUNT(*)::int AS count
                        FROM base_events
                        WHERE is_current AND event_type = 'api_error'
                        GROUP BY status_code
                    )
                    SELECT request_activity.requests, request_activity.timed_requests,
                           request_activity.errors, request_activity.rate_limit_errors,
                           request_activity.p50_ms, request_activity.p95_ms, request_activity.p99_ms,
                           prev_activity.*,
                           COALESCE((
                        SELECT jsonb_agg(jsonb_build_object(
                            'day', day, 'requests', requests, 'errors', errors,
                            'timed_requests', timed_requests, 'rate_limit_errors', rate_limit_errors,
                            'p50_ms', CASE WHEN timed_requests > 0 THEN ROUND(p50_ms::numeric, 1) END,
                            'p95_ms', CASE WHEN timed_requests > 0 THEN ROUND(p95_ms::numeric, 1) END
                        ) ORDER BY day)
                        FROM request_activity WHERE day IS NOT NULL
                    ), '[]'::jsonb)::text AS daily,
                    COALESCE((
                        SELECT jsonb_agg(jsonb_build_object(
                            'status_code', status_code,
                            'count', count
                        ) ORDER BY count DESC, status_code NULLS LAST)
                        FROM error_statuses
                    ), '[]'::jsonb)::text AS errors_by_status
                    FROM request_activity
                    CROSS JOIN prev_activity
                    WHERE request_activity.day IS NULL
                    """,
                    *prev_event_params,
                )

                latency_model_rows = await conn.fetch(
                    f"""
                    SELECT
                        model,
                        agent_type,
                        COUNT(*) FILTER (WHERE event_type = 'api_request') AS requests,
                        COUNT(*) FILTER (WHERE event_type = 'api_request' AND duration_ms > 0) AS timed_requests,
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
                            "timed_requests": int(r.get("timed_requests") or 0),
                            "errors": m_errs,
                            "rate_limit_errors": m_rl,
                            "error_rate_pct": round((m_errs / m_tot) * 100.0, 2) if m_tot > 0 else 0.0,
                            "p50_ms": round(float(r["p50_ms"] or 0.0), 0),
                            "p95_ms": round(float(r["p95_ms"] or 0.0), 0),
                            "p99_ms": round(float(r["p99_ms"] or 0.0), 0),
                        }
                    )
                prev_lat_reqs = int(latency_summary_row.get("prev_requests") or 0) if latency_summary_row else 0
                prev_lat_errs = int(latency_summary_row.get("prev_errors") or 0) if latency_summary_row else 0
                prev_lat_rl_errs = (
                    int(latency_summary_row.get("prev_rate_limit_errors") or 0) if latency_summary_row else 0
                )
                prev_lat_total = prev_lat_reqs + prev_lat_errs
                result["latency_reliability"] = {
                    "summary": {
                        "total_requests": lat_reqs,
                        "timed_requests": int(latency_summary_row.get("timed_requests") or 0)
                        if latency_summary_row else 0,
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
                    "previous_summary": {
                        "total_requests": prev_lat_reqs,
                        "timed_requests": int(latency_summary_row.get("prev_timed_requests") or 0)
                        if latency_summary_row else 0,
                        "total_errors": prev_lat_errs,
                        "rate_limit_errors": prev_lat_rl_errs,
                        "error_rate_pct": (
                            round((prev_lat_errs / prev_lat_total) * 100.0, 2) if prev_lat_total > 0 else 0.0
                        ),
                        "p50_ms": round(float(latency_summary_row.get("prev_p50_ms") or 0.0), 0)
                        if latency_summary_row
                        else 0.0,
                        "p95_ms": round(float(latency_summary_row.get("prev_p95_ms") or 0.0), 0)
                        if latency_summary_row
                        else 0.0,
                        "p99_ms": round(float(latency_summary_row.get("prev_p99_ms") or 0.0), 0)
                        if latency_summary_row
                        else 0.0,
                    },
                    "by_model": latency_by_model,
                    "daily": json.loads(latency_summary_row.get("daily") or "[]") if latency_summary_row else [],
                    "errors_by_status": json.loads(latency_summary_row.get("errors_by_status") or "[]")
                    if latency_summary_row
                    else [],
                }

            if section in (None, "spend"):
                right_sizing_rows = await conn.fetch(
                    f"""
                    WITH scoped AS MATERIALIZED (
                        SELECT e.org_id, e.user_identifier, e.agent_type, e.session_id, e.model,
                               e.cost_usd, e.cost_source, e.input_tokens, e.output_tokens,
                               e.cache_read_tokens, e.cache_creation_tokens
                        FROM api_events e {roster_join}
                        WHERE e.org_id = $1 AND e.occurred_at >= $2
                          AND e.event_type = 'api_request' AND e.session_id NOT IN ('', 'unknown')
                          {event_until_f} {event_team_f} {event_agent_f}
                    ), per_session AS (
                        SELECT org_id, user_identifier, agent_type, session_id,
                               COUNT(*) AS turns, MIN(model) AS model, COUNT(DISTINCT model) AS model_count,
                               SUM(cost_usd) AS source_cost,
                               BOOL_AND(COALESCE(cost_source IN ('reported', 'estimated'), cost_usd > 0))
                                   AS fully_priced,
                               SUM(input_tokens::bigint + cache_read_tokens + cache_creation_tokens) AS prompt_tokens,
                               SUM(output_tokens) AS output_tokens,
                               BOOL_AND(input_tokens::bigint + output_tokens + cache_read_tokens
                                   + cache_creation_tokens > 0) AS has_usage
                        FROM scoped GROUP BY 1, 2, 3, 4
                    ), candidates AS (
                        SELECT p.*,
                               rules.replacement_model AS configured_replacement,
                               COALESCE(
                                   rules.replacement_model,
                                   CASE
                                       WHEN p.agent_type = 'github_copilot' OR rules.billing_mode = 'subscription' THEN NULL
                                       WHEN lower(p.model) ~ '(^|[/:])claude-opus([-.:]|$)' THEN
                                           CASE WHEN lower(p.model) LIKE 'anthropic/%'
                                                THEN 'anthropic/claude-sonnet'
                                                ELSE 'claude-sonnet-4'
                                           END
                                       WHEN lower(p.model) ~ '(^|[/:])gemini-[0-9.]+-pro([-.:]|$)' THEN
                                           CASE WHEN lower(p.model) LIKE 'google/%'
                                                THEN 'google/gemini-2.5-flash'
                                                WHEN lower(p.model) ~ '(^|[/:])gemini-3([.-]|$)'
                                                THEN 'gemini-3-flash'
                                                ELSE 'gemini-2.5-flash'
                                           END
                                       WHEN lower(p.model) ~ '(^|[/:])gpt-[56]([-.:]|$)'
                                        AND lower(p.model) !~ '(^|[-.])(mini|nano|luna|terra|flash)([-.]|$)'
                                           THEN 'gpt-4.1-mini'
                                       WHEN lower(p.model) ~ '(^|[/:])o[134]([-.:]|$)'
                                        AND lower(p.model) !~ '(^|[-.])(mini|nano|luna|terra|flash)([-.]|$)'
                                           THEN 'o4-mini'
                                       ELSE NULL
                                   END
                               ) AS effective_replacement
                        FROM per_session p
                        LEFT JOIN LATERAL (
                            SELECT w.billing_mode, w.replacement_model
                            FROM workspace_model_pricing w
                            WHERE w.org_id = p.org_id AND w.agent_type = p.agent_type
                              AND {workspace_pattern_match_sql("p.model", "w")}
                            ORDER BY (position('%' in w.model_pattern) > 0),
                                     length(replace(w.model_pattern, '%', '')) DESC,
                                     w.model_pattern
                            LIMIT 1
                        ) rules ON TRUE
                        WHERE p.model_count = 1 AND (
                            rules.replacement_model IS NOT NULL OR
                            (
                                p.agent_type <> 'github_copilot' AND (
                                    lower(p.model) ~ '(^|[/:])(claude-opus|gemini-[0-9.]+-pro)([-.:]|$)'
                                    OR lower(p.model) ~ '(^|[/:])(gpt-[56]|o[134])([-.:]|$)'
                                       AND lower(p.model) !~ '(^|[-.])(mini|nano|luna|terra|flash)([-.]|$)'
                                )
                            )
                        )
                    ), opportunities AS (
                        SELECT c.*,
                            CASE WHEN c.configured_replacement IS NOT NULL
                                   OR alt.billing_mode = 'per_token'
                                 THEN c.effective_replacement
                            END AS replacement_model,
                            CASE WHEN c.turns <= 2 AND c.fully_priced AND c.has_usage
                                    AND alt.billing_mode = 'per_token'
                                 THEN GREATEST(0, c.source_cost - (
                                     c.prompt_tokens * alt.input_per_1m + c.output_tokens * alt.output_per_1m
                                 ) / 1000000.0)
                            END AS potential_saving
                        FROM candidates c
                        LEFT JOIN LATERAL ({matching_rate("c.org_id", "c.agent_type", "c.effective_replacement")}) alt
                            ON c.effective_replacement IS NOT NULL
                    ), models AS (
                        SELECT model, agent_type, MAX(replacement_model) AS replacement_model,
                               COUNT(*) AS total_sessions,
                               COUNT(*) FILTER (WHERE turns <= 2) AS short_sessions,
                               COUNT(*) FILTER (WHERE turns <= 2 AND fully_priced) AS priced_short_sessions,
                               COALESCE(SUM(source_cost) FILTER (WHERE turns <= 2 AND fully_priced), 0) AS short_cost_usd,
                               COUNT(potential_saving) AS comparable_short_sessions,
                               SUM(potential_saving) AS savings
                        FROM opportunities GROUP BY model, agent_type
                    )
                    SELECT *,
                           SUM(total_sessions) OVER () AS total_frontier_sessions,
                           SUM(short_sessions) OVER () AS total_short_sessions,
                           SUM(priced_short_sessions) OVER () AS total_priced_short_sessions,
                           SUM(short_cost_usd) OVER () AS total_short_cost_usd,
                           SUM(comparable_short_sessions) OVER () AS total_comparable_short_sessions,
                           SUM(savings) OVER () AS total_savings
                    FROM models
                    ORDER BY short_sessions DESC, short_cost_usd DESC, agent_type, model
                    LIMIT 15
                    """,
                    *event_params,
                )

                month_scale = 30.0 / max(span_days, 1)
                rs_totals = right_sizing_rows[0] if right_sizing_rows else {}
                rs_total_sessions = int(rs_totals.get("total_frontier_sessions") or 0)
                rs_short_sessions = int(rs_totals.get("total_short_sessions") or 0)

                def monthly_saving(value: Decimal | None) -> float | None:
                    return round(float(value) * month_scale, 6) if value is not None else None

                result["right_sizing"] = {
                    "summary": {
                        "frontier_total_sessions": rs_total_sessions,
                        "frontier_short_sessions": rs_short_sessions,
                        "priced_short_sessions": int(rs_totals.get("total_priced_short_sessions") or 0),
                        "comparable_short_sessions": int(rs_totals.get("total_comparable_short_sessions") or 0),
                        "short_session_pct": (
                            round((rs_short_sessions / rs_total_sessions) * 100.0, 1) if rs_total_sessions else 0.0
                        ),
                        "frontier_short_cost_usd": round(float(rs_totals.get("total_short_cost_usd") or 0), 6),
                        "estimated_monthly_savings_usd": monthly_saving(rs_totals.get("total_savings")),
                    },
                    "candidates": [
                        {
                            "model": str(r["model"]),
                            "agent_type": str(r["agent_type"]),
                            "total_sessions": int(r["total_sessions"] or 0),
                            "short_sessions": int(r["short_sessions"] or 0),
                            "priced_short_sessions": int(r.get("priced_short_sessions") or 0),
                            "comparable_short_sessions": int(r.get("comparable_short_sessions") or 0),
                            "replacement_model": r.get("replacement_model"),
                            "short_cost_usd": round(float(r.get("short_cost_usd") or 0), 6),
                            "estimated_monthly_savings_usd": monthly_saving(r.get("savings")),
                        }
                        for r in right_sizing_rows if int(r["short_sessions"] or 0) > 0
                    ],
                }

            if section in (None, "mcp"):
                # 10. Tool Latency & Error Hotspots (tool_events)
                tool_hotspot_rows = await conn.fetch(
                    f"""
                    WITH scoped AS MATERIALIZED (
                        SELECT e.tool_name, e.user_identifier, e.agent_type, e.session_id, e.occurred_at,
                               e.success, e.decision, e.duration_ms
                        FROM tool_events e {roster_join}
                        WHERE e.org_id = $1 AND e.occurred_at >= $2
                          {event_until_f} {event_team_f} {event_agent_f}
                    ), sequenced AS (
                        SELECT tool_name, success, occurred_at,
                               LEAD(occurred_at) OVER executions AS next_at,
                               LEAD(success) OVER executions AS next_success
                        FROM scoped
                        WHERE success IS NOT NULL AND session_id NOT IN ('', 'unknown')
                        WINDOW executions AS (PARTITION BY agent_type, user_identifier, session_id, tool_name
                                              ORDER BY occurred_at)
                    ), recovery AS (
                        SELECT tool_name, COUNT(*) AS eligible_failures,
                               COUNT(*) FILTER (WHERE next_at > occurred_at AND next_at <= occurred_at + INTERVAL '5 min')
                                  AS followups,
                               COUNT(*) FILTER (WHERE next_success AND next_at > occurred_at
                                   AND next_at <= occurred_at + INTERVAL '5 min') AS followed_by_success,
                               PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM next_at - occurred_at))
                                   FILTER (WHERE next_success AND next_at > occurred_at
                                       AND next_at <= occurred_at + INTERVAL '5 min') AS median_recovery_seconds
                        FROM sequenced
                        WHERE success IS FALSE AND occurred_at <= {window_end} - INTERVAL '5 min'
                        GROUP BY tool_name
                    ), totals AS (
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
                    FROM scoped
                    GROUP BY tool_name
                    )
                    SELECT totals.*, eligible_failures, followups, followed_by_success, median_recovery_seconds
                    FROM totals LEFT JOIN recovery USING (tool_name)
                    ORDER BY failure_count DESC, p95_duration_ms DESC, calls DESC, tool_name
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
                            "failure_rate_pct": round((t_fail / t_sk) * 100.0, 1) if t_sk > 0 else None,
                            "reject_count": t_rej,
                            "reject_rate_pct": round((t_rej / t_dk) * 100.0, 1) if t_dk > 0 else None,
                            "avg_duration_ms": round(float(r["avg_duration_ms"] or 0.0), 0),
                            "p95_duration_ms": round(float(r["p95_duration_ms"] or 0.0), 0),
                            "eligible_failures": int(r.get("eligible_failures") or 0),
                            "followups": int(r.get("followups") or 0),
                            "followed_by_success": int(r.get("followed_by_success") or 0),
                            "median_recovery_seconds": round(float(r["median_recovery_seconds"]), 1)
                            if r.get("median_recovery_seconds") is not None else None,
                        }
                    )
                result["tool_hotspots"] = tool_hotspots

            if section in (None, "reliability", "reliability_overview"):
                metric_team_f = _sql_in_expr("e.team_name", team_vals, 3)
                coverage_rows = await conn.fetch(
                    f"""
                    WITH requests AS (
                        SELECT e.agent_type, MAX(e.occurred_at) AS last_request_at, COUNT(*) AS requests,
                               COUNT(*) FILTER (WHERE e.input_tokens::bigint + e.output_tokens
                                  + e.cache_read_tokens + e.cache_creation_tokens > 0) AS with_usage,
                               COUNT(*) FILTER (WHERE e.duration_ms > 0) AS with_duration,
                               COUNT(*) FILTER (WHERE e.client_version NOT IN ('', 'unknown')) AS with_version,
                               COUNT(*) FILTER (WHERE e.cost_source IN ('reported', 'estimated', 'historical')
                                   OR (e.cost_source IS NULL AND e.cost_usd > 0)) AS with_cost,
                               COUNT(*) FILTER (WHERE e.cost_source = 'subscription') AS subscription_requests
                        FROM api_events e {roster_join}
                        WHERE e.org_id = $1 AND e.occurred_at >= $2 AND e.event_type = 'api_request'
                          {event_until_f} {event_team_f} {event_agent_f}
                        GROUP BY e.agent_type
                    ), tools AS (
                        SELECT e.agent_type, MAX(e.occurred_at) AS last_tool_at, COUNT(*) AS tool_events,
                               COUNT(*) FILTER (WHERE e.success IS NOT NULL) AS with_outcome,
                               COUNT(*) FILTER (WHERE e.duration_ms > 0) AS with_tool_duration
                        FROM tool_events e {roster_join}
                        WHERE e.org_id = $1 AND e.occurred_at >= $2
                          {event_until_f} {event_team_f} {event_agent_f}
                        GROUP BY e.agent_type
                    ), metric_freshness AS (
                        SELECT e.agent_type, e.source_metric, MAX(e.occurred_at) AS last_metric_at
                        FROM genai_metric_points e
                        WHERE e.org_id = $1 AND e.occurred_at >= $2
                          {event_until_f} {metric_team_f} {event_agent_f}
                        GROUP BY e.agent_type, e.source_metric
                    ), metrics AS (
                        SELECT agent_type, MAX(last_metric_at) AS last_metric_at,
                               COUNT(*) AS exporter_metrics
                        FROM metric_freshness
                        GROUP BY agent_type
                    )
                    SELECT agent_type, COALESCE(requests.requests, 0) AS requests, COALESCE(with_usage, 0) AS with_usage,
                           COALESCE(with_duration, 0) AS with_duration, COALESCE(with_version, 0) AS with_version,
                           COALESCE(with_cost, 0) AS with_cost, COALESCE(subscription_requests, 0) AS subscription_requests,
                           COALESCE(tool_events, 0) AS tool_events, COALESCE(with_outcome, 0) AS with_outcome,
                           COALESCE(with_tool_duration, 0) AS with_tool_duration,
                           COALESCE(exporter_metrics, 0) AS exporter_metrics,
                           GREATEST(last_request_at, last_tool_at, last_metric_at) AS last_seen_at
                    FROM requests FULL JOIN tools USING (agent_type) FULL JOIN metrics USING (agent_type)
                    ORDER BY requests DESC, agent_type
                    """,
                    *event_params,
                )
                result["telemetry_coverage"] = [dict(row) for row in coverage_rows]

            if section in (None, "spend", "adoption"):
                datasets = [name for name, page in (("billing", "spend"), ("adoption", "adoption"))
                            if section is None or section == page]
                provider_params: list[Any] = [org_id, since_day, until_day, datasets]
                provider_team_f = _sql_in_clause("team_name", team_vals, provider_params)
                provider_agent_f = _sql_in_clause("agent_type", agent_vals, provider_params)
                provider_values = await conn.fetch(
                    f"""
                    WITH values_in_scope AS (
                        SELECT dataset, source, agent_type, team_name, measure, unit,
                               CASE WHEN dataset = 'adoption' THEN day END AS day, amount,
                               day AS observed_day
                        FROM provider_report_values WHERE org_id = $1 AND day BETWEEN $2 AND $3
                          AND dataset = ANY($4::text[]) {provider_team_f} {provider_agent_f}
                    ), grouped AS (
                        SELECT dataset, source, agent_type, team_name, measure, unit, day,
                               SUM(amount)::float AS amount, COUNT(DISTINCT observed_day) AS covered_days,
                               MAX(observed_day) AS latest_day
                        FROM values_in_scope GROUP BY dataset, source, agent_type, team_name, measure, unit, day
                    ), ranked AS (
                        SELECT *, ROW_NUMBER() OVER (PARTITION BY dataset ORDER BY latest_day DESC, source, team_name,
                                                   measure, unit) AS row_number
                        FROM grouped
                    )
                    SELECT dataset, source, agent_type, team_name, measure, unit, day, amount, covered_days, latest_day
                    FROM ranked WHERE row_number <= 500 ORDER BY latest_day DESC, source, team_name, measure, unit
                    """,
                    *provider_params,
                )
                for dataset in datasets:
                    result[f"imported_{dataset}"] = [dict(row) for row in provider_values if row["dataset"] == dataset]

            if section in (None, "productivity"):
                delivery_params: list[Any] = [org_id, since_ts, until_ts]
                delivery_team_f = _sql_in_clause("team_name", team_vals, delivery_params)
                delivery_agent_f = _sql_in_clause("agent_type", agent_vals, delivery_params)
                delivery_rows = await conn.fetch(
                    f"""
                    SELECT agent_type,
                           COUNT(*) FILTER (WHERE kind = 'pull_request') AS pull_requests,
                           COUNT(*) FILTER (WHERE kind = 'pull_request' AND (closed_at < $3 OR merged_at < $3)) AS settled,
                           COUNT(*) FILTER (WHERE kind = 'pull_request' AND merged_at < $3) AS merged,
                           PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM reviewed_at - occurred_at))
                               FILTER (WHERE kind = 'pull_request' AND reviewed_at < $3) AS median_review_seconds,
                           COUNT(*) FILTER (WHERE kind = 'pull_request' AND first_ci_passed IS NOT NULL) AS ci_known,
                           COUNT(*) FILTER (WHERE kind = 'pull_request' AND first_ci_passed) AS ci_passed,
                           COUNT(*) FILTER (WHERE kind = 'deployment') AS deployments,
                           COUNT(*) FILTER (WHERE kind = 'deployment' AND failed IS NOT NULL) AS failure_known,
                           COUNT(*) FILTER (WHERE kind = 'deployment' AND failed) AS failed,
                           COUNT(*) FILTER (WHERE kind = 'deployment' AND rework IS NOT NULL) AS rework_known,
                           COUNT(*) FILTER (WHERE kind = 'deployment' AND rework) AS rework,
                           PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM occurred_at - commit_at))
                               FILTER (WHERE kind = 'deployment' AND failed IS FALSE) AS median_lead_seconds,
                           PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM recovered_at - occurred_at))
                               FILTER (WHERE kind = 'deployment' AND failed AND recovered_at < $3) AS median_recovery_seconds
                    FROM delivery_report_events WHERE org_id = $1 AND occurred_at >= $2 AND occurred_at < $3
                      {delivery_team_f} {delivery_agent_f}
                    GROUP BY agent_type ORDER BY pull_requests DESC, deployments DESC, agent_type
                    """,
                    *delivery_params,
                )
                result["delivery_outcomes"] = [dict(row) for row in delivery_rows]

            if section in (None, "productivity"):
                result["productivity_insights"] = compute_productivity_insights(result, span_days)
            if section in (None, "mcp"):
                result["mcp_insights"] = compute_mcp_insights(result, span_days)
            if section in (None, "reliability", "reliability_overview"):
                result["reliability_insights"] = compute_reliability_insights(result, span_days)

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
        timezone: str = "UTC",
        runtime: dict[str, Any] | None = None,
        instance_org_id: UUID | None = None,
        include_snapshots: bool = True,
        include_dlq_internals: bool = True,
    ) -> dict[str, Any]:
        """Aggregate HTTP bandwidth, pipeline messages, DLQ, admin logins, and snapshots for Metis."""
        http_table = (
            "platform_workspace_http_hourly" if (runtime or {}).get("scope") == "workspace"
            else "platform_http_hourly"
        )
        metrics_org_id = org_id if instance_org_id is None else None
        http_org_id = instance_org_id or org_id
        since_day, until_day, since_ts, until_ts, window_days = _resolve_date_window(
            days, start_date, end_date, timezone
        )

        async with report_connection(self.pool, org_id, timezone, instance_wide=instance_org_id is not None) as conn:
            http_summary_row = await conn.fetchrow(
                f"""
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
                FROM {http_table}
                WHERE org_id = $1 AND bucket_hour >= $2 AND bucket_hour < $3
                """,
                http_org_id,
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
                    COALESCE(SUM(captures_policy_discarded), 0)::bigint AS captures_policy_discarded,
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
                WHERE ($1::uuid IS NULL OR org_id = $1) AND bucket_hour >= $2 AND bucket_hour < $3
                """,
                metrics_org_id,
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
                WHERE ($1::uuid IS NULL OR org_id = $1) AND occurred_at >= $2 AND occurred_at < $3
                """,
                metrics_org_id,
                since_ts,
                until_ts,
            )

            daily_rows = await conn.fetch(
                f"""
                WITH days AS (
                    SELECT generate_series($2::date, $3::date, interval '1 day')::date AS day
                ),
                h AS (
                    SELECT
                        (bucket_hour AT TIME ZONE {SQL_ZONE})::date AS day,
                        SUM(request_count)::bigint AS requests,
                        SUM(status_4xx + status_5xx)::bigint AS errors,
                        SUM(status_5xx)::bigint AS errors_5xx,
                        SUM(bytes_in)::bigint AS bytes_in,
                        SUM(bytes_out)::bigint AS bytes_out,
                        SUM(total_duration_ms)::bigint AS total_duration_ms,
                        SUM(rate_limited_count)::bigint AS rate_limited
                    FROM {http_table}
                    WHERE org_id = $6 AND bucket_hour >= $4 AND bucket_hour < $5
                    GROUP BY 1
                ),
                p AS (
                    SELECT
                        (bucket_hour AT TIME ZONE {SQL_ZONE})::date AS day,
                        SUM(messages_received)::bigint AS messages_received,
                        SUM(messages_consumed)::bigint AS messages_consumed,
                        SUM(messages_deduplicated)::bigint AS messages_deduplicated,
                        SUM(captures_policy_discarded)::bigint AS captures_policy_discarded,
                        SUM(dlq_count)::bigint AS dlq_count,
                        MAX(max_queue_depth)::int AS max_queue_depth
                    FROM platform_pipeline_hourly
                    WHERE ($1::uuid IS NULL OR org_id = $1) AND bucket_hour >= $4 AND bucket_hour < $5
                    GROUP BY 1
                ),
                a AS (
                    SELECT
                        (occurred_at AT TIME ZONE {SQL_ZONE})::date AS day,
                        COUNT(*) FILTER (WHERE event_type = 'login_success')::bigint AS login_success,
                        COUNT(*) FILTER (WHERE event_type = 'login_failure')::bigint AS login_failure
                    FROM platform_auth_events
                    WHERE ($1::uuid IS NULL OR org_id = $1) AND occurred_at >= $4 AND occurred_at < $5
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
                    COALESCE(p.captures_policy_discarded, 0)::bigint AS captures_policy_discarded,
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
                metrics_org_id,
                since_day,
                until_day,
                since_ts,
                until_ts,
                http_org_id,
            )

            route_rows = await conn.fetch(
                f"""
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
                FROM {http_table}
                WHERE org_id = $1 AND bucket_hour >= $2 AND bucket_hour < $3
                GROUP BY route_group
                ORDER BY requests DESC
                """,
                http_org_id,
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
                WHERE ($1::uuid IS NULL OR org_id = $1) AND occurred_at >= $2 AND occurred_at < $3
                """,
                metrics_org_id,
                since_ts,
                until_ts,
            )

            dlq_by_error_rows = await conn.fetch(
                """
                SELECT error_type, signal, COUNT(*)::bigint AS count
                FROM platform_dlq_events
                WHERE ($1::uuid IS NULL OR org_id = $1) AND occurred_at >= $2 AND occurred_at < $3
                GROUP BY error_type, signal
                ORDER BY count DESC
                LIMIT 20
                """,
                metrics_org_id,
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

            snapshot_rows = (
                await conn.fetch(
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
                    http_org_id,
                    since_ts,
                    until_ts,
                )
                if include_snapshots
                else []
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
            "captures_policy_discarded": int(pipeline_summary_row["captures_policy_discarded"] or 0),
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
                    "captures_policy_discarded": int(r["captures_policy_discarded"] or 0),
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
                "source_topic": str(r["source_topic"]) if include_dlq_internals else None,
                "source_partition": int(r["source_partition"]) if include_dlq_internals else None,
                "source_offset": int(r["source_offset"]) if include_dlq_internals else None,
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

    # ── Entity Drill-Downs (Tool, Model, Client Version) ──────────────────────

    async def get_tool_events(
        self,
        org_id: UUID,
        tool_name: str,
        *,
        days: int = 30,
        team: str | None = None,
        agent: str | None = None,
        user_identifier: str | None = None,
        team_name: str | None = None,
        agent_type: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        timezone: str = "UTC",
        outcome: ToolEventOutcome = "all",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Return the safe event metadata behind a tool count."""
        _, _, since_ts, until_ts, _ = _resolve_date_window(days, start_date, end_date, timezone)
        params: list[Any] = [org_id, tool_name, since_ts]
        until_filter = ""
        if until_ts is not None:
            params.append(until_ts)
            until_filter = f"AND e.occurred_at < ${len(params)}"
        team_filter = _sql_in_clause(_TOOL_EVENT_TEAM, _normalize_filter_values(team), params)
        agent_filter = _sql_in_clause("e.agent_type", _normalize_filter_values(agent), params)
        user_filter = _sql_in_clause("e.user_identifier", [user_identifier] if user_identifier else None, params)
        exact_team = _sql_in_clause(_TOOL_EVENT_TEAM, [team_name] if team_name else None, params)
        exact_agent = _sql_in_clause("e.agent_type", [agent_type] if agent_type else None, params)
        outcome_filter = _TOOL_EVENT_OUTCOME_FILTER[outcome]
        params.extend((limit + 1, offset))

        async with report_connection(self.pool, org_id, timezone) as conn:
            rows = await conn.fetch(
                f"""
                SELECT e.occurred_at, e.user_identifier, {_TOOL_EVENT_TEAM} AS team_name,
                       e.agent_type, e.success, e.decision, e.duration_ms
                FROM tool_events e {_TOOL_EVENT_ROSTER}
                WHERE e.org_id = $1 AND e.tool_name = $2 AND e.occurred_at >= $3
                  {until_filter} {team_filter} {agent_filter} {user_filter}
                  {exact_team} {exact_agent} {outcome_filter}
                ORDER BY e.occurred_at DESC, e.user_identifier, team_name, e.agent_type,
                         e.success, e.decision, e.duration_ms
                LIMIT ${len(params) - 1} OFFSET ${len(params)}
                """,
                *params,
            )
        return {"events": [dict(row) for row in rows[:limit]], "has_more": len(rows) > limit}

    async def get_tool_detail(
        self,
        org_id: UUID,
        tool_name: str,
        days: int = 30,
        team: str | list[str] | None = None,
        agent: str | list[str] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        timezone: str = "UTC",
    ) -> dict[str, Any]:
        """Return detailed analytics for a single tool (calls, accept/success rates, latency, daily trend, developers, providers)."""
        _, _, since_ts, until_ts, span_days = _resolve_date_window(days, start_date, end_date, timezone)
        team_vals = _normalize_filter_values(team)
        agent_vals = _normalize_filter_values(agent)

        params: list[Any] = [org_id, tool_name, since_ts]
        until_f = ""
        if until_ts is not None:
            params.append(until_ts)
            until_f = f"AND e.occurred_at < ${len(params)}"
        team_expr = _TOOL_EVENT_TEAM
        team_f = _sql_in_clause(team_expr, team_vals, params)
        agent_f = _sql_in_clause("e.agent_type", agent_vals, params)
        join_s = _TOOL_EVENT_ROSTER

        async with report_connection(self.pool, org_id, timezone) as conn:
            summary_row = await conn.fetchrow(
                f"""
                SELECT
                    COUNT(*)::int AS calls,
                    COUNT(DISTINCT e.user_identifier)::int AS unique_users,
                    COUNT(*) FILTER (WHERE e.decision = 'accept')::int AS accepted,
                    COUNT(*) FILTER (WHERE e.decision = 'reject')::int AS rejected,
                    COUNT(*) FILTER (WHERE e.success IS TRUE)::int AS succeeded,
                    COUNT(*) FILTER (WHERE e.success IS FALSE)::int AS failed,
                    COALESCE(AVG(e.duration_ms) FILTER (WHERE e.duration_ms > 0), 0) AS avg_duration_ms,
                    COALESCE(
                        PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY e.duration_ms)
                        FILTER (WHERE e.duration_ms > 0),
                        0
                    ) AS p95_duration_ms
                FROM tool_events e {join_s}
                WHERE e.org_id = $1 AND e.tool_name = $2 AND e.occurred_at >= $3
                  {until_f} {team_f} {agent_f}
                """,
                *params,
            )

            daily_rows = await conn.fetch(
                f"""
                SELECT
                    (e.occurred_at AT TIME ZONE {SQL_ZONE})::date AS day,
                    COUNT(*)::int AS calls,
                    COUNT(*) FILTER (WHERE e.decision = 'accept')::int AS accepted,
                    COUNT(*) FILTER (WHERE e.decision = 'reject')::int AS rejected,
                    COUNT(*) FILTER (WHERE e.success IS FALSE)::int AS failed,
                    COALESCE(AVG(e.duration_ms) FILTER (WHERE e.duration_ms > 0), 0) AS avg_duration_ms
                FROM tool_events e {join_s}
                WHERE e.org_id = $1 AND e.tool_name = $2 AND e.occurred_at >= $3
                  {until_f} {team_f} {agent_f}
                GROUP BY 1
                ORDER BY 1 ASC
                """,
                *params,
            )

            by_user_rows = await conn.fetch(
                f"""
                SELECT
                    e.user_identifier,
                    COALESCE(NULLIF(s.display_name, ''), e.user_identifier) AS display_name,
                    {team_expr} AS team_name,
                    COUNT(*)::int AS calls,
                    COUNT(*) FILTER (WHERE e.decision = 'accept')::int AS accepted,
                    COUNT(*) FILTER (WHERE e.decision = 'reject')::int AS rejected,
                    COUNT(*) FILTER (WHERE e.success IS TRUE)::int AS succeeded,
                    COUNT(*) FILTER (WHERE e.success IS FALSE)::int AS failed,
                    COALESCE(AVG(e.duration_ms) FILTER (WHERE e.duration_ms > 0), 0) AS avg_duration_ms
                FROM tool_events e {join_s}
                WHERE e.org_id = $1 AND e.tool_name = $2 AND e.occurred_at >= $3
                  {until_f} {team_f} {agent_f}
                GROUP BY e.user_identifier, s.display_name, {team_expr}
                ORDER BY calls DESC
                LIMIT 100
                """,
                *params,
            )

            by_provider_rows = await conn.fetch(
                f"""
                SELECT
                    e.agent_type,
                    {team_expr} AS team_name,
                    COUNT(*)::int AS calls,
                    COUNT(DISTINCT e.user_identifier)::int AS unique_users,
                    COUNT(*) FILTER (WHERE e.decision = 'accept')::int AS accepted,
                    COUNT(*) FILTER (WHERE e.decision = 'reject')::int AS rejected,
                    COUNT(*) FILTER (WHERE e.success IS FALSE)::int AS failed,
                    COALESCE(AVG(e.duration_ms) FILTER (WHERE e.duration_ms > 0), 0) AS avg_duration_ms
                FROM tool_events e {join_s}
                WHERE e.org_id = $1 AND e.tool_name = $2 AND e.occurred_at >= $3
                  {until_f} {team_f} {agent_f}
                GROUP BY e.agent_type, {team_expr}
                ORDER BY calls DESC
                LIMIT 50
                """,
                *params,
            )

        calls = int(summary_row["calls"] or 0) if summary_row else 0
        accepted = int(summary_row["accepted"] or 0) if summary_row else 0
        rejected = int(summary_row["rejected"] or 0) if summary_row else 0
        succeeded = int(summary_row["succeeded"] or 0) if summary_row else 0
        failed = int(summary_row["failed"] or 0) if summary_row else 0
        dec_known = accepted + rejected
        succ_known = succeeded + failed

        return {
            "tool_name": tool_name,
            "days": span_days,
            "summary": {
                "calls": calls,
                "unique_users": int(summary_row["unique_users"] or 0) if summary_row else 0,
                "accepted": accepted,
                "rejected": rejected,
                "accept_rate_pct": round((accepted / dec_known) * 100.0, 1) if dec_known > 0 else None,
                "succeeded": succeeded,
                "failed": failed,
                "success_rate_pct": round((succeeded / succ_known) * 100.0, 1) if succ_known > 0 else None,
                "failure_rate_pct": round((failed / succ_known) * 100.0, 1) if succ_known > 0 else None,
                "avg_duration_ms": round(float(summary_row["avg_duration_ms"] or 0.0), 0) if summary_row else 0.0,
                "p95_duration_ms": round(float(summary_row["p95_duration_ms"] or 0.0), 0) if summary_row else 0.0,
            },
            "daily": [
                {
                    "day": r["day"].isoformat(),
                    "calls": int(r["calls"] or 0),
                    "failed": int(r["failed"] or 0),
                    "accept_rate_pct": (
                        round((int(r["accepted"] or 0) / (int(r["accepted"] or 0) + int(r["rejected"] or 0))) * 100.0, 1)
                        if (int(r["accepted"] or 0) + int(r["rejected"] or 0)) > 0
                        else None
                    ),
                    "avg_duration_ms": round(float(r["avg_duration_ms"] or 0.0), 0),
                }
                for r in daily_rows
            ],
            "by_user": [
                {
                    "user_identifier": str(r["user_identifier"]),
                    "display_name": str(r["display_name"]),
                    "team_name": str(r["team_name"]),
                    "calls": int(r["calls"] or 0),
                    "accepted": int(r["accepted"] or 0),
                    "rejected": int(r["rejected"] or 0),
                    "accept_rate_pct": (
                        round((int(r["accepted"] or 0) / (int(r["accepted"] or 0) + int(r["rejected"] or 0))) * 100.0, 1)
                        if (int(r["accepted"] or 0) + int(r["rejected"] or 0)) > 0
                        else None
                    ),
                    "failed": int(r["failed"] or 0),
                    "failure_rate_pct": (
                        round((int(r["failed"] or 0) / (int(r["succeeded"] or 0) + int(r["failed"] or 0))) * 100.0, 1)
                        if (int(r["succeeded"] or 0) + int(r["failed"] or 0)) > 0
                        else None
                    ),
                    "avg_duration_ms": round(float(r["avg_duration_ms"] or 0.0), 0),
                }
                for r in by_user_rows
            ],
            "by_provider": [
                {
                    "agent_type": str(r["agent_type"]),
                    "team_name": str(r["team_name"]),
                    "calls": int(r["calls"] or 0),
                    "unique_users": int(r["unique_users"] or 0),
                    "accept_rate_pct": (
                        round((int(r["accepted"] or 0) / (int(r["accepted"] or 0) + int(r["rejected"] or 0))) * 100.0, 1)
                        if (int(r["accepted"] or 0) + int(r["rejected"] or 0)) > 0
                        else None
                    ),
                    "failed": int(r["failed"] or 0),
                    "avg_duration_ms": round(float(r["avg_duration_ms"] or 0.0), 0),
                }
                for r in by_provider_rows
            ],
        }

    async def get_model_detail(
        self,
        org_id: UUID,
        model_name: str,
        days: int = 30,
        team: str | list[str] | None = None,
        agent: str | list[str] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        timezone: str = "UTC",
    ) -> dict[str, Any]:
        """Return detailed spend, token mix, reasoning share, latency percentiles, errors, and developer breakdown for a single model."""
        _, _, since_ts, until_ts, span_days = _resolve_date_window(days, start_date, end_date, timezone)
        team_vals = _normalize_filter_values(team)
        agent_vals = _normalize_filter_values(agent)

        params: list[Any] = [org_id, model_name, since_ts]
        until_f = ""
        if until_ts is not None:
            params.append(until_ts)
            until_f = f"AND e.occurred_at < ${len(params)}"
        team_expr = "COALESCE(NULLIF(s.team_name, ''), NULLIF(e.team_name, ''), 'Unassigned')"
        team_f = _sql_in_clause(team_expr, team_vals, params)
        agent_f = _sql_in_clause("e.agent_type", agent_vals, params)
        join_s = "LEFT JOIN seats s ON s.org_id = e.org_id AND s.user_identifier = e.user_identifier"

        async with report_connection(self.pool, org_id, timezone) as conn:
            summary_row = await conn.fetchrow(
                f"""
                SELECT
                    COUNT(*) FILTER (WHERE e.event_type = 'api_request')::int AS requests,
                    COUNT(*) FILTER (WHERE e.event_type = 'api_error')::int AS errors,
                    COUNT(*) FILTER (
                        WHERE e.event_type = 'api_error'
                          AND (e.error_type IN ('rate_limit', 'overloaded') OR e.status_code IN (429, 529))
                    )::int AS rate_limit_errors,
                    COUNT(DISTINCT e.user_identifier)::int AS unique_users,
                    COALESCE(SUM(e.cost_usd) FILTER (WHERE e.event_type = 'api_request' AND e.cost_usd IS NOT NULL), 0) AS cost_usd,
                    COUNT(*) FILTER (WHERE e.event_type = 'api_request'
                        AND (e.cost_source IN ('reported', 'estimated') OR (e.cost_source IS NULL AND e.cost_usd > 0))
                    )::int AS priced_requests,
                    COUNT(*) FILTER (WHERE e.event_type = 'api_request' AND e.cost_source = 'reported')::int AS reported_cost_count,
                    COUNT(*) FILTER (WHERE e.event_type = 'api_request' AND e.cost_source = 'estimated')::int AS estimated_cost_count,
                    COUNT(*) FILTER (WHERE e.event_type = 'api_request' AND e.cost_source = 'subscription')::int AS subscription_cost_count,
                    COUNT(*) FILTER (
                        WHERE e.event_type = 'api_request'
                          AND (e.cost_source = 'historical' OR (e.cost_source IS NULL AND e.cost_usd > 0))
                    )::int AS historical_cost_count,
                    COALESCE(SUM(e.input_tokens) FILTER (WHERE e.event_type = 'api_request'), 0)::bigint AS input_tokens,
                    COALESCE(SUM(e.output_tokens) FILTER (WHERE e.event_type = 'api_request'), 0)::bigint AS output_tokens,
                    COALESCE(SUM(e.cache_read_tokens) FILTER (WHERE e.event_type = 'api_request'), 0)::bigint AS cache_read_tokens,
                    COALESCE(SUM(e.cache_creation_tokens) FILTER (WHERE e.event_type = 'api_request'), 0)::bigint AS cache_creation_tokens,
                    COALESCE(SUM(e.reasoning_tokens) FILTER (WHERE e.event_type = 'api_request'), 0)::bigint AS reasoning_tokens,
                    COALESCE(
                        PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY e.duration_ms)
                        FILTER (WHERE e.event_type = 'api_request' AND e.duration_ms > 0),
                        0
                    ) AS p50_ms,
                    COALESCE(
                        PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY e.duration_ms)
                        FILTER (WHERE e.event_type = 'api_request' AND e.duration_ms > 0),
                        0
                    ) AS p95_ms,
                    COALESCE(
                        PERCENTILE_CONT(0.99) WITHIN GROUP (ORDER BY e.duration_ms)
                        FILTER (WHERE e.event_type = 'api_request' AND e.duration_ms > 0),
                        0
                    ) AS p99_ms
                FROM api_events e {join_s}
                WHERE e.org_id = $1 AND e.model = $2 AND e.occurred_at >= $3
                  {until_f} {team_f} {agent_f}
                """,
                *params,
            )

            daily_rows = await conn.fetch(
                f"""
                SELECT
                    (e.occurred_at AT TIME ZONE {SQL_ZONE})::date AS day,
                    COUNT(*) FILTER (WHERE e.event_type = 'api_request')::int AS requests,
                    COUNT(*) FILTER (WHERE e.event_type = 'api_error')::int AS errors,
                    COALESCE(SUM(e.cost_usd) FILTER (WHERE e.event_type = 'api_request' AND e.cost_usd IS NOT NULL), 0) AS cost_usd,
                    COALESCE(SUM(e.input_tokens) FILTER (WHERE e.event_type = 'api_request'), 0)::bigint AS input_tokens,
                    COALESCE(SUM(e.output_tokens) FILTER (WHERE e.event_type = 'api_request'), 0)::bigint AS output_tokens,
                    COALESCE(SUM(e.cache_read_tokens) FILTER (WHERE e.event_type = 'api_request'), 0)::bigint AS cache_read_tokens,
                    COALESCE(SUM(e.cache_creation_tokens) FILTER (WHERE e.event_type = 'api_request'), 0)::bigint AS cache_creation_tokens,
                    COALESCE(SUM(e.reasoning_tokens) FILTER (WHERE e.event_type = 'api_request'), 0)::bigint AS reasoning_tokens,
                    COALESCE(
                        PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY e.duration_ms)
                        FILTER (WHERE e.event_type = 'api_request' AND e.duration_ms > 0),
                        0
                    ) AS p50_ms,
                    COALESCE(
                        PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY e.duration_ms)
                        FILTER (WHERE e.event_type = 'api_request' AND e.duration_ms > 0),
                        0
                    ) AS p95_ms
                FROM api_events e {join_s}
                WHERE e.org_id = $1 AND e.model = $2 AND e.occurred_at >= $3
                  {until_f} {team_f} {agent_f}
                GROUP BY 1
                ORDER BY 1 ASC
                """,
                *params,
            )

            by_user_rows = await conn.fetch(
                f"""
                SELECT
                    e.user_identifier,
                    COALESCE(NULLIF(s.display_name, ''), e.user_identifier) AS display_name,
                    {team_expr} AS team_name,
                    COUNT(*) FILTER (WHERE e.event_type = 'api_request')::int AS requests,
                    COUNT(*) FILTER (WHERE e.event_type = 'api_error')::int AS errors,
                    COALESCE(SUM(e.cost_usd) FILTER (WHERE e.event_type = 'api_request' AND e.cost_usd IS NOT NULL), 0) AS cost_usd,
                    COUNT(*) FILTER (WHERE e.event_type = 'api_request'
                        AND (e.cost_source IN ('reported', 'estimated') OR (e.cost_source IS NULL AND e.cost_usd > 0))
                    )::int AS priced_requests,
                    COALESCE(SUM(e.input_tokens + e.output_tokens + e.cache_read_tokens + e.cache_creation_tokens) FILTER (WHERE e.event_type = 'api_request'), 0)::bigint AS total_tokens,
                    COALESCE(SUM(e.reasoning_tokens) FILTER (WHERE e.event_type = 'api_request'), 0)::bigint AS reasoning_tokens
                FROM api_events e {join_s}
                WHERE e.org_id = $1 AND e.model = $2 AND e.occurred_at >= $3
                  {until_f} {team_f} {agent_f}
                GROUP BY e.user_identifier, s.display_name, {team_expr}
                ORDER BY requests DESC
                LIMIT 100
                """,
                *params,
            )

            by_error_rows = await conn.fetch(
                f"""
                SELECT
                    COALESCE(NULLIF(e.error_type, ''), 'unknown') AS error_type,
                    e.agent_type,
                    COUNT(*)::int AS count
                FROM api_events e {join_s}
                WHERE e.org_id = $1 AND e.model = $2 AND e.occurred_at >= $3
                  AND e.event_type = 'api_error'
                  {until_f} {team_f} {agent_f}
                GROUP BY 1, 2
                ORDER BY count DESC
                LIMIT 30
                """,
                *params,
            )

        reqs = int(summary_row["requests"] or 0) if summary_row else 0
        errs = int(summary_row["errors"] or 0) if summary_row else 0
        priced = int(summary_row["priced_requests"] or 0) if summary_row else 0
        inp = int(summary_row["input_tokens"] or 0) if summary_row else 0
        out = int(summary_row["output_tokens"] or 0) if summary_row else 0
        cr = int(summary_row["cache_read_tokens"] or 0) if summary_row else 0
        cw = int(summary_row["cache_creation_tokens"] or 0) if summary_row else 0
        rt = int(summary_row["reasoning_tokens"] or 0) if summary_row else 0
        prompt_tok = inp + cr + cw
        total_calls = reqs + errs

        return {
            "model": model_name,
            "days": span_days,
            "summary": {
                "requests": reqs,
                "errors": errs,
                "rate_limit_errors": int(summary_row["rate_limit_errors"] or 0) if summary_row else 0,
                "error_rate_pct": round((errs / total_calls) * 100.0, 2) if total_calls > 0 else 0.0,
                "unique_users": int(summary_row["unique_users"] or 0) if summary_row else 0,
                "cost_usd": round(float(summary_row["cost_usd"] or 0.0), 6) if summary_row else 0.0,
                "priced_requests": priced,
                "cost_coverage": cost_coverage(
                    {
                        "cost_requests": reqs,
                        "reported_cost_count": summary_row.get("reported_cost_count") if summary_row else 0,
                        "estimated_cost_count": summary_row.get("estimated_cost_count") if summary_row else 0,
                        "historical_cost_count": summary_row.get("historical_cost_count") if summary_row else 0,
                        "subscription_cost_count": summary_row.get("subscription_cost_count") if summary_row else 0,
                    }
                ),
                "total_tokens": inp + out + cr + cw,
                "reasoning_tokens": rt,
                "reasoning_share_pct": round((rt / out) * 100.0, 1) if out > 0 else 0.0,
                "cache_hit_ratio_pct": round((cr / prompt_tok) * 100.0, 1) if prompt_tok > 0 else 0.0,
                "p50_ms": round(float(summary_row["p50_ms"] or 0.0), 0) if summary_row else 0.0,
                "p95_ms": round(float(summary_row["p95_ms"] or 0.0), 0) if summary_row else 0.0,
                "p99_ms": round(float(summary_row["p99_ms"] or 0.0), 0) if summary_row else 0.0,
            },
            "daily": [
                {
                    "day": r["day"].isoformat(),
                    "requests": int(r["requests"] or 0),
                    "errors": int(r["errors"] or 0),
                    "cost_usd": round(float(r["cost_usd"] or 0.0), 4),
                    "input_tokens": int(r["input_tokens"] or 0),
                    "output_tokens": int(r["output_tokens"] or 0),
                    "cache_read_tokens": int(r["cache_read_tokens"] or 0),
                    "cache_creation_tokens": int(r["cache_creation_tokens"] or 0),
                    "reasoning_tokens": int(r["reasoning_tokens"] or 0),
                    "p50_ms": round(float(r["p50_ms"] or 0.0), 0),
                    "p95_ms": round(float(r["p95_ms"] or 0.0), 0),
                }
                for r in daily_rows
            ],
            "by_user": [
                {
                    "user_identifier": str(r["user_identifier"]),
                    "display_name": str(r["display_name"]),
                    "team_name": str(r["team_name"]),
                    "requests": int(r["requests"] or 0),
                    "errors": int(r["errors"] or 0),
                    "cost_usd": round(float(r["cost_usd"] or 0.0), 4),
                    "priced_requests": int(r["priced_requests"] or 0),
                    "total_tokens": int(r["total_tokens"] or 0),
                    "reasoning_tokens": int(r["reasoning_tokens"] or 0),
                }
                for r in by_user_rows
            ],
            "errors_by_type": [
                {
                    "error_type": str(r["error_type"]),
                    "agent_type": str(r["agent_type"]),
                    "count": int(r["count"] or 0),
                }
                for r in by_error_rows
            ],
        }

    async def get_client_version_detail(
        self,
        org_id: UUID,
        agent_type: str,
        client_version: str,
        days: int = 30,
        team: str | list[str] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        timezone: str = "UTC",
    ) -> dict[str, Any]:
        """Return detailed reliability, daily usage, and active developer list for a specific coding agent client version."""
        _, _, since_ts, until_ts, span_days = _resolve_date_window(days, start_date, end_date, timezone)
        team_vals = _normalize_filter_values(team)

        params: list[Any] = [org_id, agent_type, client_version, since_ts]
        until_f = ""
        if until_ts is not None:
            params.append(until_ts)
            until_f = f"AND e.occurred_at < ${len(params)}"
        team_expr = "COALESCE(NULLIF(s.team_name, ''), NULLIF(e.team_name, ''), 'Unassigned')"
        team_f = _sql_in_clause(team_expr, team_vals, params)
        join_s = "LEFT JOIN seats s ON s.org_id = e.org_id AND s.user_identifier = e.user_identifier"
        ver_match = "COALESCE(NULLIF(e.client_version, ''), 'unknown') = $3"

        async with report_connection(self.pool, org_id, timezone) as conn:
            summary_row = await conn.fetchrow(
                f"""
                SELECT
                    COUNT(DISTINCT e.user_identifier)::int AS active_users,
                    COUNT(*) FILTER (WHERE e.event_type = 'api_request')::int AS requests,
                    COUNT(*) FILTER (WHERE e.event_type = 'api_error')::int AS errors,
                    COUNT(*) FILTER (
                        WHERE e.event_type = 'api_error'
                          AND (e.error_type IN ('rate_limit', 'overloaded') OR e.status_code IN (429, 529))
                    )::int AS rate_limit_errors,
                    COALESCE(AVG(e.duration_ms) FILTER (WHERE e.event_type = 'api_request' AND e.duration_ms > 0), 0) AS avg_ms,
                    COALESCE(
                        PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY e.duration_ms)
                        FILTER (WHERE e.event_type = 'api_request' AND e.duration_ms > 0),
                        0
                    ) AS p95_ms,
                    MAX(e.occurred_at) AS last_seen_at
                FROM api_events e {join_s}
                WHERE e.org_id = $1 AND e.agent_type = $2 AND {ver_match} AND e.occurred_at >= $4
                  {until_f} {team_f}
                """,
                *params,
            )

            daily_rows = await conn.fetch(
                f"""
                SELECT
                    (e.occurred_at AT TIME ZONE {SQL_ZONE})::date AS day,
                    COUNT(DISTINCT e.user_identifier)::int AS active_users,
                    COUNT(*) FILTER (WHERE e.event_type = 'api_request')::int AS requests,
                    COUNT(*) FILTER (WHERE e.event_type = 'api_error')::int AS errors,
                    COALESCE(AVG(e.duration_ms) FILTER (WHERE e.event_type = 'api_request' AND e.duration_ms > 0), 0) AS avg_ms
                FROM api_events e {join_s}
                WHERE e.org_id = $1 AND e.agent_type = $2 AND {ver_match} AND e.occurred_at >= $4
                  {until_f} {team_f}
                GROUP BY 1
                ORDER BY 1 ASC
                """,
                *params,
            )

            by_user_rows = await conn.fetch(
                f"""
                SELECT
                    e.user_identifier,
                    COALESCE(NULLIF(s.display_name, ''), e.user_identifier) AS display_name,
                    {team_expr} AS team_name,
                    COALESCE(NULLIF(MAX(e.client_surface), ''), 'unknown') AS client_surface,
                    COUNT(*) FILTER (WHERE e.event_type = 'api_request')::int AS requests,
                    COUNT(*) FILTER (WHERE e.event_type = 'api_error')::int AS errors,
                    MAX(e.occurred_at) AS last_seen_at
                FROM api_events e {join_s}
                WHERE e.org_id = $1 AND e.agent_type = $2 AND {ver_match} AND e.occurred_at >= $4
                  {until_f} {team_f}
                GROUP BY e.user_identifier, s.display_name, {team_expr}
                ORDER BY requests DESC
                LIMIT 100
                """,
                *params,
            )

        reqs = int(summary_row["requests"] or 0) if summary_row else 0
        errs = int(summary_row["errors"] or 0) if summary_row else 0
        total_calls = reqs + errs

        return {
            "agent_type": agent_type,
            "client_version": client_version,
            "days": span_days,
            "summary": {
                "active_users": int(summary_row["active_users"] or 0) if summary_row else 0,
                "requests": reqs,
                "errors": errs,
                "rate_limit_errors": int(summary_row["rate_limit_errors"] or 0) if summary_row else 0,
                "error_rate_pct": round((errs / total_calls) * 100.0, 2) if total_calls > 0 else 0.0,
                "avg_ms": round(float(summary_row["avg_ms"] or 0.0), 0) if summary_row else 0.0,
                "p95_ms": round(float(summary_row["p95_ms"] or 0.0), 0) if summary_row else 0.0,
                "last_seen_at": summary_row["last_seen_at"].isoformat() if summary_row and summary_row["last_seen_at"] else None,
            },
            "daily": [
                {
                    "day": r["day"].isoformat(),
                    "active_users": int(r["active_users"] or 0),
                    "requests": int(r["requests"] or 0),
                    "errors": int(r["errors"] or 0),
                    "error_rate_pct": (
                        round((int(r["errors"] or 0) / (int(r["requests"] or 0) + int(r["errors"] or 0))) * 100.0, 2)
                        if (int(r["requests"] or 0) + int(r["errors"] or 0)) > 0
                        else 0.0
                    ),
                    "avg_ms": round(float(r["avg_ms"] or 0.0), 0),
                }
                for r in daily_rows
            ],
            "by_user": [
                {
                    "user_identifier": str(r["user_identifier"]),
                    "display_name": str(r["display_name"]),
                    "team_name": str(r["team_name"]),
                    "client_surface": str(r["client_surface"]),
                    "requests": int(r["requests"] or 0),
                    "errors": int(r["errors"] or 0),
                    "last_seen_at": r["last_seen_at"].isoformat() if r["last_seen_at"] else None,
                }
                for r in by_user_rows
            ],
        }

    # ── Model Pricing Management & OTLP Schema Discovery ────────────────────

    async def get_model_pricing_overview(self, org_id: UUID) -> dict[str, Any]:
        async with tenant_connection(self.pool, org_id) as conn:
            rules = await conn.fetch(
                """
                SELECT agent_type, model_pattern, input_per_1m::float, output_per_1m::float,
                       cache_write_per_1m::float, cache_read_per_1m::float, billing_mode, replacement_model, updated_at
                FROM workspace_model_pricing
                WHERE org_id = $1 ORDER BY agent_type, model_pattern
                """,
                org_id,
            )
            provider_subs = await conn.fetch(
                """
                WITH provider_users AS (
                    SELECT
                        d.agent_type,
                        COUNT(DISTINCT d.user_identifier)::int AS observed_developers,
                        COUNT(DISTINCT d.user_identifier) FILTER (WHERE s.is_licensed IS TRUE)::int AS licensed_developers
                    FROM (
                        SELECT DISTINCT org_id, user_identifier, agent_type
                        FROM daily_user_stats
                        WHERE org_id = $1
                    ) d
                    LEFT JOIN seats s
                      ON s.org_id = d.org_id AND s.user_identifier = d.user_identifier
                    GROUP BY d.agent_type
                )
                SELECT
                    w.agent_type,
                    w.plan_name,
                    w.seat_cost_usd::float AS seat_cost_usd,
                    w.billing_cycle,
                    w.monthly_seat_cost_usd::float AS monthly_seat_cost_usd,
                    w.included_all_models,
                    w.updated_at,
                    COALESCE(pu.licensed_developers, 0)::int AS licensed_developers,
                    COALESCE(pu.observed_developers, 0)::int AS observed_developers
                FROM workspace_provider_subscriptions w
                LEFT JOIN provider_users pu ON pu.agent_type = w.agent_type
                WHERE w.org_id = $1
                ORDER BY w.agent_type
                """,
                org_id,
            )
            unpriced = await conn.fetch(
                """
                SELECT model, agent_type, COUNT(*)::int AS requests,
                       COUNT(*) FILTER (WHERE input_tokens::bigint + output_tokens
                           + cache_read_tokens + cache_creation_tokens > 0)::int AS requests_with_usage,
                       MAX(occurred_at) AS last_seen_at
                FROM api_events
                WHERE org_id = $1 AND event_type = 'api_request'
                  AND (cost_source = 'unavailable' OR (cost_source IS NULL AND cost_usd = 0))
                GROUP BY model, agent_type ORDER BY requests DESC LIMIT 50
                """,
                org_id,
            )
            observations = await conn.fetch(
                """
                SELECT agent_type, signal, item_name, attr_key, temporality, status, seen_count, last_seen_at,
                       unit, point_kind
                FROM otlp_schema_observations
                WHERE org_id = $1 AND item_name = ANY($2::text[])
                ORDER BY last_seen_at DESC, seen_count DESC LIMIT 50
                """,
                org_id,
                sorted(SCHEMA_OBSERVED_NAMES),
            )
            catalog_rules = await conn.fetch(
                """
                SELECT agent_type, model_pattern, input_per_1m::float, output_per_1m::float,
                       cache_write_per_1m::float, cache_read_per_1m::float, billing_mode, updated_at
                FROM model_pricing
                WHERE enabled
                ORDER BY agent_type NULLS FIRST, model_pattern
                """,
            )
        return {
            "rules": [dict(row) for row in rules],
            "catalog_rules": [dict(row) for row in catalog_rules],
            "provider_subscriptions": [dict(row) for row in provider_subs],
            "unpriced_models": [dict(row) for row in unpriced],
            "schema_observations": [dict(row) for row in observations],
        }

    async def upsert_provider_subscription(
        self,
        org_id: UUID,
        agent_type: str,
        *,
        plan_name: str,
        seat_cost_usd: Decimal,
        billing_cycle: Literal["monthly", "annual"],
        included_all_models: bool,
        connection: asyncpg.Connection,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        await lock_pricing_workspaces(connection, [org_id])
        prev = await connection.fetchrow(
            """
            SELECT plan_name, seat_cost_usd::float AS seat_cost_usd, billing_cycle,
                   monthly_seat_cost_usd::float AS monthly_seat_cost_usd, included_all_models
            FROM workspace_provider_subscriptions
            WHERE org_id = $1 AND agent_type = $2
            """,
            org_id,
            agent_type,
        )
        monthly_cost = (
            (seat_cost_usd / Decimal(12)).quantize(Decimal("0.01"))
            if billing_cycle == "annual"
            else seat_cost_usd.quantize(Decimal("0.01"))
        )
        row = await connection.fetchrow(
            """
            WITH upserted AS (
                INSERT INTO workspace_provider_subscriptions (
                    org_id, agent_type, plan_name, seat_cost_usd, billing_cycle,
                    monthly_seat_cost_usd, included_all_models
                ) VALUES ($1, $2, $3, $4, $5, $6, $7)
                ON CONFLICT (org_id, agent_type) DO UPDATE SET
                    plan_name = EXCLUDED.plan_name,
                    seat_cost_usd = EXCLUDED.seat_cost_usd,
                    billing_cycle = EXCLUDED.billing_cycle,
                    monthly_seat_cost_usd = EXCLUDED.monthly_seat_cost_usd,
                    included_all_models = EXCLUDED.included_all_models,
                    updated_at = CASE WHEN (
                        workspace_provider_subscriptions.plan_name,
                        workspace_provider_subscriptions.seat_cost_usd,
                        workspace_provider_subscriptions.billing_cycle,
                        workspace_provider_subscriptions.monthly_seat_cost_usd,
                        workspace_provider_subscriptions.included_all_models
                    ) IS DISTINCT FROM (
                        EXCLUDED.plan_name,
                        EXCLUDED.seat_cost_usd,
                        EXCLUDED.billing_cycle,
                        EXCLUDED.monthly_seat_cost_usd,
                        EXCLUDED.included_all_models
                    ) THEN now() ELSE workspace_provider_subscriptions.updated_at END
                RETURNING org_id, agent_type, plan_name, seat_cost_usd::float AS seat_cost_usd,
                          billing_cycle, monthly_seat_cost_usd::float AS monthly_seat_cost_usd,
                          included_all_models, updated_at
            ),
            provider_users AS (
                SELECT
                    COUNT(DISTINCT d.user_identifier)::int AS observed_developers,
                    COUNT(DISTINCT d.user_identifier) FILTER (WHERE s.is_licensed IS TRUE)::int AS licensed_developers
                FROM (
                    SELECT DISTINCT org_id, user_identifier
                    FROM daily_user_stats
                    WHERE org_id = $1 AND agent_type = $2
                ) d
                LEFT JOIN seats s
                  ON s.org_id = d.org_id AND s.user_identifier = d.user_identifier
            )
            SELECT
                u.agent_type, u.plan_name, u.seat_cost_usd, u.billing_cycle,
                u.monthly_seat_cost_usd, u.included_all_models, u.updated_at,
                COALESCE(pu.licensed_developers, 0)::int AS licensed_developers,
                COALESCE(pu.observed_developers, 0)::int AS observed_developers
            FROM upserted u
            CROSS JOIN provider_users pu
            """,
            org_id,
            agent_type,
            plan_name,
            seat_cost_usd.quantize(Decimal("0.01")),
            billing_cycle,
            monthly_cost,
            included_all_models,
        )
        return dict(row), dict(prev) if prev is not None else None

    async def delete_provider_subscription(
        self, org_id: UUID, agent_type: str, *, connection: asyncpg.Connection
    ) -> bool:
        await lock_pricing_workspaces(connection, [org_id])
        result = await connection.execute(
            "DELETE FROM workspace_provider_subscriptions WHERE org_id = $1 AND agent_type = $2",
            org_id,
            agent_type,
        )
        return result.endswith(" 1")

    async def upsert_model_pricing(
        self,
        org_id: UUID,
        agent_type: str,
        model_pattern: str,
        *,
        input_per_1m: Decimal,
        output_per_1m: Decimal,
        cache_write_per_1m: Decimal,
        cache_read_per_1m: Decimal,
        billing_mode: str,
        replacement_model: str | None,
        connection: asyncpg.Connection,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        await lock_pricing_workspaces(connection, [org_id])
        prev = await connection.fetchrow(
            """
            SELECT input_per_1m::float, output_per_1m::float, cache_write_per_1m::float,
                   cache_read_per_1m::float, billing_mode, replacement_model
            FROM workspace_model_pricing
            WHERE org_id = $1 AND agent_type = $2 AND model_pattern = $3
            """,
            org_id, agent_type, model_pattern,
        )
        row = await connection.fetchrow(
            """
            INSERT INTO workspace_model_pricing (
                org_id, agent_type, model_pattern, input_per_1m, output_per_1m,
                cache_write_per_1m, cache_read_per_1m, billing_mode, replacement_model
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
            ON CONFLICT (org_id, agent_type, model_pattern) DO UPDATE SET
                input_per_1m = EXCLUDED.input_per_1m, output_per_1m = EXCLUDED.output_per_1m,
                cache_write_per_1m = EXCLUDED.cache_write_per_1m,
                cache_read_per_1m = EXCLUDED.cache_read_per_1m, billing_mode = EXCLUDED.billing_mode,
                replacement_model = EXCLUDED.replacement_model,
                updated_at = CASE WHEN (
                    workspace_model_pricing.input_per_1m, workspace_model_pricing.output_per_1m,
                    workspace_model_pricing.cache_write_per_1m, workspace_model_pricing.cache_read_per_1m,
                    workspace_model_pricing.billing_mode, workspace_model_pricing.replacement_model
                ) IS DISTINCT FROM (
                    EXCLUDED.input_per_1m, EXCLUDED.output_per_1m, EXCLUDED.cache_write_per_1m,
                    EXCLUDED.cache_read_per_1m, EXCLUDED.billing_mode, EXCLUDED.replacement_model
                ) THEN now() ELSE workspace_model_pricing.updated_at END
            RETURNING agent_type, model_pattern, input_per_1m::float, output_per_1m::float,
                      cache_write_per_1m::float, cache_read_per_1m::float, billing_mode, replacement_model, updated_at
            """,
            org_id, agent_type, model_pattern, input_per_1m, output_per_1m,
            cache_write_per_1m, cache_read_per_1m, billing_mode, replacement_model,
        )
        return dict(row), dict(prev) if prev is not None else None

    async def delete_model_pricing(
        self, org_id: UUID, agent_type: str, model_pattern: str, *, connection: asyncpg.Connection,
    ) -> bool:
        await lock_pricing_workspaces(connection, [org_id])
        result = await connection.execute(
            "DELETE FROM workspace_model_pricing WHERE org_id = $1 AND agent_type = $2 AND model_pattern = $3",
            org_id, agent_type, model_pattern,
        )
        return result.endswith(" 1")

    async def recalculate_historical_costs(
        self, org_id: UUID, *, connection: asyncpg.Connection,
    ) -> dict[str, int]:
        """Re-estimate retained requests and rebuild coverage for complete rollup groups."""
        await lock_pricing_workspaces(connection, [org_id])
        events_count = await connection.fetchval(
            f"""
            WITH retained_groups AS (
                SELECT (occurred_at AT TIME ZONE 'UTC')::date AS day, user_identifier,
                       agent_type, model, client_surface, COUNT(*) AS requests
                FROM api_events
                WHERE org_id = $1 AND event_type = 'api_request'
                GROUP BY 1, 2, 3, 4, 5
            ), complete_groups AS (
                SELECT retained.*
                FROM retained_groups retained
                JOIN daily_user_stats d USING (day, user_identifier, agent_type, model, client_surface)
                WHERE d.org_id = $1 AND d.request_count = retained.requests
            ), eligible AS MATERIALIZED (
                SELECT e.tableoid, e.ctid, e.occurred_at, e.cost_source, e.cost_usd,
                    rate.billing_mode,
                    ROUND((e.input_tokens * rate.input_per_1m + e.output_tokens * rate.output_per_1m
                        + e.cache_creation_tokens * rate.cache_write_per_1m
                        + e.cache_read_tokens * rate.cache_read_per_1m) / 1000000.0, 6) AS estimate,
                    e.input_tokens::bigint + e.output_tokens + e.cache_read_tokens
                        + e.cache_creation_tokens AS tokens
                FROM api_events e
                JOIN complete_groups g ON
                    ((e.occurred_at AT TIME ZONE 'UTC')::date, e.user_identifier, e.agent_type, e.model, e.client_surface)
                    = (g.day, g.user_identifier, g.agent_type, g.model, g.client_surface)
                LEFT JOIN LATERAL ({matching_rate("e.org_id", "e.agent_type", "e.model")}) rate ON TRUE
                WHERE e.org_id = $1 AND e.event_type = 'api_request'
                  AND (e.cost_source IN ('unavailable', 'estimated', 'subscription')
                       OR (e.cost_source IS NULL AND e.cost_usd = 0))
            ), resolved AS (
                SELECT tableoid, ctid, occurred_at,
                    CASE WHEN billing_mode = 'per_token' AND tokens > 0 AND estimate < 1000000
                        THEN estimate ELSE 0 END AS new_cost,
                    CASE WHEN billing_mode = 'subscription' THEN 'subscription'
                         WHEN billing_mode = 'per_token' AND tokens > 0 AND estimate < 1000000
                              THEN 'estimated'
                         ELSE 'unavailable' END AS new_source
                FROM eligible
            ), updated AS (
                UPDATE api_events e SET cost_usd = r.new_cost, cost_source = r.new_source
                FROM resolved r
                WHERE e.org_id = $1 AND e.occurred_at = r.occurred_at
                  AND e.tableoid = r.tableoid AND e.ctid = r.ctid
                  AND (e.cost_source IS NOT NULL OR r.new_source <> 'unavailable')
                  AND (e.cost_usd, e.cost_source) IS DISTINCT FROM (r.new_cost, r.new_source)
                RETURNING 1
            )
            SELECT COUNT(*) FROM updated
            """,
            org_id,
        )
        daily_count = await connection.fetchval(
            """
            WITH recomputed AS (
                SELECT (occurred_at AT TIME ZONE 'UTC')::date AS day, user_identifier,
                       model, client_surface, agent_type, COUNT(*) AS requests,
                       LEAST(SUM(cost_usd), 999999.999999) AS cost,
                       COUNT(*) FILTER (WHERE cost_source = 'reported') AS reported,
                       COUNT(*) FILTER (WHERE cost_source = 'estimated') AS estimated,
                       COUNT(*) FILTER (WHERE cost_source IS NULL AND cost_usd > 0) AS historical,
                       COUNT(*) FILTER (WHERE cost_source = 'subscription') AS subscription
                FROM api_events
                WHERE org_id = $1 AND event_type = 'api_request'
                GROUP BY 1, 2, 3, 4, 5
            ), updated AS (
                UPDATE daily_user_stats d
                SET cost_usd = r.cost, reported_cost_count = r.reported, estimated_cost_count = r.estimated,
                    historical_cost_count = r.historical, subscription_cost_count = r.subscription
                FROM recomputed r
                WHERE d.org_id = $1
                  AND (d.day, d.user_identifier, d.model, d.client_surface, d.agent_type, d.request_count)
                    = (r.day, r.user_identifier, r.model, r.client_surface, r.agent_type, r.requests)
                  AND (d.cost_usd, d.reported_cost_count, d.estimated_cost_count,
                       d.historical_cost_count, d.subscription_cost_count)
                    IS DISTINCT FROM (r.cost, r.reported, r.estimated, r.historical, r.subscription)
                RETURNING 1
            )
            SELECT COUNT(*) FROM updated
            """,
            org_id,
        )
        return {"events_updated": events_count, "daily_rows_updated": daily_count}

    @staticmethod
    def _capture_report_filters(
        org_id: UUID,
        since_ts: datetime,
        until_ts: datetime,
        provider: str | list[str] | None,
        team: str | list[str] | None,
    ) -> tuple[list[Any], list[str]]:
        params: list[Any] = [org_id, since_ts, until_ts]
        filters = [
            "cc.org_id = $1",
            "cc.occurred_at >= $2",
            "cc.occurred_at < $3",
        ]
        for column, value in (("cc.agent_type", provider), (_CAPTURE_TEAM, team)):
            if clause := _sql_in_clause(column, _normalize_filter_values(value), params):
                filters.append(clause.removeprefix("AND "))
        return params, filters

    @staticmethod
    async def _capture_policy(conn: asyncpg.Connection, org_id: UUID) -> tuple[str, int]:
        org_row = await conn.fetchrow(
            "SELECT privacy_mode, content_retention_days FROM organizations WHERE id = $1",
            org_id,
        )
        if org_row is None:
            return "privacy_first", 14
        return str(org_row.get("privacy_mode") or "privacy_first"), int(org_row.get("content_retention_days") or 14)

    async def get_capture_export_rows(
        self,
        org_id: UUID,
        *,
        days: int,
        start_date: date | None,
        end_date: date | None,
        timezone: str,
        agent: str | None,
        team: str | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        """Export retained capture metadata using the dashboard's workspace and calendar scope."""
        _, _, since_ts, until_ts, _ = _resolve_date_window(days, start_date, end_date, timezone)
        params, filters = self._capture_report_filters(org_id, since_ts, until_ts, agent, team)
        async with report_connection(self.pool, org_id, timezone) as conn:
            _, content_retention_days = await self._capture_policy(conn, org_id)
            params.append(datetime.now(UTC) - timedelta(days=content_retention_days))
            filters.append(f"cc.occurred_at >= ${len(params)}")
            rows = await conn.fetch(
                f"""
                SELECT cc.occurred_at, cc.session_id, cc.user_identifier,
                       COALESCE(NULLIF(s.display_name, ''), cc.user_identifier) AS display_name,
                       {_CAPTURE_TEAM} AS team_name, cc.agent_type, cc.model,
                       cc.tool_name, cc.capture_type, cc.content_bytes
                {_CAPTURE_FROM}
                WHERE {" AND ".join(filters)}
                ORDER BY cc.occurred_at DESC, cc.id DESC
                LIMIT ${len(params) + 1}
                """,
                *params,
                limit,
            )
        return [dict(row) for row in rows]

    async def get_content_captures(
        self,
        org_id: UUID,
        days: int = 14,
        start_date: date | None = None,
        end_date: date | None = None,
        timezone: str = "UTC",
        provider: str | list[str] | None = None,
        team: str | list[str] | None = None,
        capture_type: str | None = None,
        search: str | None = None,
        user_identifier: str | None = None,
        session_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Return opt-in content captures with SQL aggregations, session cost correlation, and insights."""
        _, _, since_ts, until_ts, span_days = _resolve_date_window(
            days, start_date, end_date, timezone
        )
        cleaned_search = search.strip() if search and search.strip() else None

        params, filters = self._capture_report_filters(org_id, since_ts, until_ts, provider, team)
        team_expr = _CAPTURE_TEAM
        if capture_type:
            params.append(capture_type)
            filters.append(f"cc.capture_type = ${len(params)}")
        if user_identifier:
            params.append(user_identifier)
            filters.append(f"cc.user_identifier = ${len(params)}")
        if session_id:
            params.append(session_id)
            filters.append(f"cc.session_id = ${len(params)}")
        if cleaned_search:
            params.append(f"%{cleaned_search}%")
            sp = f"${len(params)}"
            filters.append(
                f"(COALESCE(cc.prompt_text, '') ILIKE {sp} "
                f"OR COALESCE(cc.response_text, '') ILIKE {sp} "
                f"OR COALESCE(cc.tool_arguments, '') ILIKE {sp} "
                f"OR COALESCE(cc.tool_name, '') ILIKE {sp} "
                f"OR cc.model ILIKE {sp} "
                f"OR cc.user_identifier ILIKE {sp} "
                f"OR cc.session_id ILIKE {sp})"
            )

        base_from = _CAPTURE_FROM
        legacy_redaction = "(" + " OR ".join(
            f"strpos(COALESCE(cc.{column}, ''), '{REDACTED_CREDENTIAL_MARKER}') > 0"
            for column in ("prompt_text", "response_text", "tool_arguments")
        ) + ")"

        async with report_connection(self.pool, org_id, timezone) as conn:
            privacy_mode, content_retention_days = await self._capture_policy(conn, org_id)

            params.append(datetime.now(UTC) - timedelta(days=content_retention_days))
            filters.append(f"cc.occurred_at >= ${len(params)}")
            where_sql = " AND ".join(filters)

            summary_row = await conn.fetchrow(
                f"""
                SELECT
                    COUNT(*)::int AS total_captures,
                    COUNT(DISTINCT (cc.session_id, cc.user_identifier, cc.agent_type)) FILTER (
                        WHERE cc.session_id NOT IN ('', 'unknown')
                    )::int AS unique_sessions,
                    COUNT(DISTINCT cc.user_identifier)::int AS unique_users,
                    COALESCE(SUM(cc.content_bytes), 0)::bigint AS total_bytes,
                    COUNT(*) FILTER (
                        WHERE COALESCE(cc.has_sensitive_pattern, {legacy_redaction})
                    )::int AS sensitive_pattern_count,
                    COUNT(*) FILTER (
                        WHERE cc.has_sensitive_pattern IS NULL AND NOT {legacy_redaction}
                    )::int AS legacy_scan_candidates,
                    COUNT(*) FILTER (
                        WHERE cc.prompt_text IS NOT NULL AND LENGTH(BTRIM(cc.prompt_text)) > 0
                    )::int AS prompt_count,
                    COALESCE(
                        AVG(LENGTH(cc.prompt_text)) FILTER (
                            WHERE cc.prompt_text IS NOT NULL AND LENGTH(BTRIM(cc.prompt_text)) > 0
                        ),
                        0
                    )::float AS avg_prompt_chars,
                    COALESCE(
                        percentile_cont(0.5) WITHIN GROUP (ORDER BY LENGTH(cc.prompt_text)) FILTER (
                            WHERE cc.prompt_text IS NOT NULL AND LENGTH(BTRIM(cc.prompt_text)) > 0
                        ),
                        0
                    )::float AS median_prompt_chars,
                    COALESCE(
                        percentile_cont(0.95) WITHIN GROUP (ORDER BY LENGTH(cc.prompt_text)) FILTER (
                            WHERE cc.prompt_text IS NOT NULL AND LENGTH(BTRIM(cc.prompt_text)) > 0
                        ),
                        0
                    )::float AS p95_prompt_chars
                {base_from}
                WHERE {where_sql}
                """,
                *params,
            )

            by_type_rows = await conn.fetch(
                f"""
                SELECT
                    cc.capture_type,
                    COUNT(*)::int AS captures,
                    COALESCE(SUM(cc.content_bytes), 0)::bigint AS total_bytes
                {base_from}
                WHERE {where_sql}
                GROUP BY cc.capture_type
                ORDER BY captures DESC
                """,
                *params,
            )

            daily_rows = await conn.fetch(
                f"""
                SELECT
                    (cc.occurred_at AT TIME ZONE {SQL_ZONE})::date AS day,
                    COUNT(*)::int AS captures,
                    COUNT(DISTINCT (cc.session_id, cc.user_identifier, cc.agent_type)) FILTER (
                        WHERE cc.session_id NOT IN ('', 'unknown')
                    )::int AS unique_sessions,
                    COALESCE(
                        AVG(LENGTH(cc.prompt_text)) FILTER (
                            WHERE cc.prompt_text IS NOT NULL AND LENGTH(BTRIM(cc.prompt_text)) > 0
                        ),
                        0
                    )::float AS avg_prompt_chars,
                    COALESCE(SUM(cc.content_bytes), 0)::bigint AS total_bytes
                {base_from}
                WHERE {where_sql}
                GROUP BY 1
                ORDER BY 1 ASC
                """,
                *params,
            )

            by_model_rows = await conn.fetch(
                f"""
                SELECT
                    cc.agent_type,
                    cc.model,
                    COUNT(*)::int AS captures,
                    COALESCE(
                        AVG(LENGTH(cc.prompt_text)) FILTER (
                            WHERE cc.prompt_text IS NOT NULL AND LENGTH(BTRIM(cc.prompt_text)) > 0
                        ),
                        0
                    )::float AS avg_prompt_chars,
                    COALESCE(SUM(cc.content_bytes), 0)::bigint AS total_bytes
                {base_from}
                WHERE {where_sql}
                GROUP BY 1, 2
                ORDER BY captures DESC, cc.model ASC
                LIMIT 15
                """,
                *params,
            )

            session_corr_rows = await conn.fetch(
                f"""
                WITH matched_sessions AS (
                    SELECT
                        cc.session_id,
                        cc.user_identifier,
                        MAX(COALESCE(NULLIF(s.display_name, ''), cc.user_identifier)) AS display_name,
                        MAX({team_expr}) AS team_name,
                        cc.agent_type,
                        MAX(cc.model) AS model,
                        COUNT(*)::int AS captures,
                        COALESCE(
                            AVG(LENGTH(cc.prompt_text)) FILTER (
                                WHERE cc.prompt_text IS NOT NULL AND LENGTH(BTRIM(cc.prompt_text)) > 0
                            ),
                            0
                        )::float AS avg_prompt_chars,
                        COALESCE(SUM(cc.content_bytes), 0)::bigint AS total_bytes,
                        MAX(cc.occurred_at) AS last_occurred_at
                    {base_from}
                    WHERE {where_sql}
                      AND cc.session_id IS NOT NULL
                      AND cc.session_id <> ''
                      AND cc.session_id <> 'unknown'
                    GROUP BY cc.session_id, cc.user_identifier, cc.agent_type
                ),
                session_api AS (
                    SELECT
                        e.session_id, e.user_identifier, e.agent_type,
                        COUNT(*)::int AS api_requests,
                        COALESCE(
                            SUM(e.input_tokens::bigint + e.output_tokens + e.cache_read_tokens + e.cache_creation_tokens),
                            0
                        )::bigint AS total_tokens,
                        COALESCE(SUM(e.cost_usd), 0)::float AS cost_usd,
                        COALESCE(AVG(e.duration_ms), 0)::float AS avg_duration_ms
                    FROM api_events e
                    JOIN matched_sessions ms USING (session_id, user_identifier, agent_type)
                    WHERE e.org_id = $1
                      AND e.event_type = 'api_request'
                      AND e.occurred_at >= $2
                      AND e.occurred_at < $3
                    GROUP BY e.session_id, e.user_identifier, e.agent_type
                )
                SELECT
                    ms.session_id,
                    ms.user_identifier,
                    ms.display_name,
                    ms.team_name,
                    ms.agent_type,
                    ms.model,
                    ms.captures,
                    ms.avg_prompt_chars,
                    ms.total_bytes,
                    ms.last_occurred_at,
                    COALESCE(sa.api_requests, 0)::int AS api_requests,
                    COALESCE(sa.total_tokens, 0)::bigint AS total_tokens,
                    COALESCE(sa.cost_usd, 0)::float AS cost_usd,
                    COALESCE(sa.avg_duration_ms, 0)::float AS avg_duration_ms
                FROM matched_sessions ms
                LEFT JOIN session_api sa USING (session_id, user_identifier, agent_type)
                ORDER BY COALESCE(sa.cost_usd, 0) DESC, ms.captures DESC, ms.last_occurred_at DESC
                """,
                *params,
            )

            top_user_rows = await conn.fetch(
                f"""
                WITH filtered AS (
                    SELECT
                        cc.user_identifier,
                        cc.agent_type,
                        COALESCE(NULLIF(s.display_name, ''), cc.user_identifier) AS display_name,
                        {team_expr} AS team_name,
                        NULLIF(NULLIF(cc.session_id, ''), 'unknown') AS session_id,
                        cc.prompt_text,
                        cc.content_bytes
                    {base_from}
                    WHERE {where_sql}
                ),
                user_capture_stats AS (
                    SELECT
                        user_identifier,
                        MAX(display_name) AS display_name,
                        MAX(team_name) AS team_name,
                        COUNT(*)::int AS captures,
                        COUNT(DISTINCT (session_id, agent_type)) FILTER (WHERE session_id IS NOT NULL)::int AS unique_sessions,
                        COALESCE(
                            AVG(LENGTH(prompt_text)) FILTER (
                                WHERE prompt_text IS NOT NULL AND LENGTH(BTRIM(prompt_text)) > 0
                            ),
                            0
                        )::float AS avg_prompt_chars,
                        COALESCE(SUM(content_bytes), 0)::bigint AS total_bytes
                    FROM filtered
                    GROUP BY user_identifier
                ),
                user_sessions AS (
                    SELECT DISTINCT user_identifier, session_id, agent_type
                    FROM filtered
                    WHERE session_id IS NOT NULL
                ),
                user_api AS (
                    SELECT
                        us.user_identifier,
                        COUNT(*)::int AS api_requests,
                        COALESCE(
                            SUM(e.input_tokens::bigint + e.output_tokens + e.cache_read_tokens + e.cache_creation_tokens),
                            0
                        )::bigint AS total_tokens,
                        COALESCE(SUM(e.cost_usd), 0)::float AS cost_usd
                    FROM api_events e
                    JOIN user_sessions us
                      USING (session_id, user_identifier, agent_type)
                    WHERE e.org_id = $1
                      AND e.event_type = 'api_request'
                      AND e.occurred_at >= $2
                      AND e.occurred_at < $3
                    GROUP BY us.user_identifier
                )
                SELECT
                    ucs.user_identifier,
                    ucs.display_name,
                    ucs.team_name,
                    ucs.captures,
                    ucs.unique_sessions,
                    ucs.avg_prompt_chars,
                    ucs.total_bytes,
                    COALESCE(ua.api_requests, 0)::int AS api_requests,
                    COALESCE(ua.total_tokens, 0)::bigint AS total_tokens,
                    COALESCE(ua.cost_usd, 0)::float AS cost_usd
                FROM user_capture_stats ucs
                LEFT JOIN user_api ua ON ua.user_identifier = ucs.user_identifier
                ORDER BY ucs.captures DESC, ucs.user_identifier ASC
                LIMIT 20
                """,
                *params,
            )

            sample_rows = await conn.fetch(
                f"""
                SELECT
                    cc.session_id,
                    cc.user_identifier,
                    cc.agent_type,
                    LENGTH(cc.prompt_text)::int AS prompt_chars,
                    LEFT(cc.prompt_text, 4000) AS prompt_sample
                {base_from}
                WHERE {where_sql}
                  AND cc.prompt_text IS NOT NULL
                  AND LENGTH(BTRIM(cc.prompt_text)) > 0
                ORDER BY cc.occurred_at DESC, cc.id DESC
                LIMIT 2000
                """,
                *params,
            )

            legacy_rows = []
            if summary_row and summary_row.get("legacy_scan_candidates"):
                legacy_rows = await conn.fetch(
                    f"""
                    SELECT cc.prompt_text, cc.response_text, cc.tool_arguments
                    {base_from}
                    WHERE {where_sql}
                      AND cc.has_sensitive_pattern IS NULL AND NOT {legacy_redaction}
                    ORDER BY cc.occurred_at DESC, cc.id DESC
                    LIMIT 2000
                    """,
                    *params,
                )

            capture_rows = []
            if limit:
                capture_rows = await conn.fetch(
                    f"""
                    SELECT
                        cc.id,
                        cc.occurred_at,
                        cc.session_id,
                        cc.user_identifier,
                        COALESCE(NULLIF(s.display_name, ''), cc.user_identifier) AS display_name,
                        {team_expr} AS team_name,
                        cc.agent_type,
                        cc.model,
                        cc.tool_name,
                        cc.capture_type,
                        cc.prompt_text,
                        cc.response_text,
                        cc.tool_arguments,
                        cc.content_bytes
                    {base_from}
                    WHERE {where_sql}
                    ORDER BY cc.occurred_at DESC, cc.id DESC
                    LIMIT ${len(params) + 1}
                    OFFSET ${len(params) + 2}
                    """,
                    *params,
                    limit,
                    offset,
                )

        session_stats_map: dict[tuple[str, str, str], dict[str, Any]] = {}
        correlated_requests = 0
        correlated_tokens = 0
        correlated_cost_usd = 0.0
        top_sessions: list[dict[str, Any]] = []

        for r in session_corr_rows:
            sid = str(r["session_id"])
            api_reqs = int(r["api_requests"] or 0)
            toks = int(r["total_tokens"] or 0)
            cost = float(r["cost_usd"] or 0.0)
            caps = int(r["captures"] or 0)
            correlated_requests += api_reqs
            correlated_tokens += toks
            correlated_cost_usd += cost
            session_stats_map[(sid, r["user_identifier"], r["agent_type"])] = {
                "api_requests": api_reqs,
                "total_tokens": toks,
                "cost_usd": cost,
                "avg_duration_ms": float(r["avg_duration_ms"] or 0.0),
            }
            if len(top_sessions) < 15:
                top_sessions.append(
                    {
                        "session_id": sid,
                        "user_identifier": r["user_identifier"],
                        "display_name": r["display_name"],
                        "team_name": r["team_name"],
                        "agent_type": r["agent_type"],
                        "model": r["model"],
                        "captures": caps,
                        "avg_prompt_chars": round(float(r["avg_prompt_chars"] or 0.0)),
                        "total_bytes": int(r["total_bytes"] or 0),
                        "api_requests": api_reqs,
                        "total_tokens": toks,
                        "cost_usd": round(cost, 4),
                        "cost_per_capture": round(cost / caps, 4) if caps > 0 else 0.0,
                        "last_occurred_at": r["last_occurred_at"].isoformat(),
                    }
                )

        analysis = await run_in_threadpool(analyze_prompt_samples, sample_rows)
        intent_stats = analysis.intents
        bucket_stats = analysis.buckets
        duplicate_prompt_count = analysis.duplicates
        prompts_with_code_count = analysis.with_code
        sensitive_pattern_count = int(summary_row.get("sensitive_pattern_count") or 0) if summary_row else 0
        sensitive_pattern_count += await run_in_threadpool(count_sensitive_captures, legacy_rows)
        analyzed_prompts = len(sample_rows)

        by_intent: list[dict[str, Any]] = []
        for intent_key, label in INTENT_LABELS.items():
            st = intent_stats[intent_key]
            cnt = int(st["captures"])
            if cnt == 0:
                continue
            sids: set[tuple[str, str, str]] = st["sessions"]
            linked_sids = [s for s in sids if s in session_stats_map]
            avg_sess_tokens = (
                sum(session_stats_map[s]["total_tokens"] for s in linked_sids) / len(linked_sids)
                if linked_sids
                else 0.0
            )
            avg_sess_cost = (
                sum(session_stats_map[s]["cost_usd"] for s in linked_sids) / len(linked_sids)
                if linked_sids
                else 0.0
            )
            by_intent.append(
                {
                    "intent": intent_key,
                    "label": label,
                    "captures": cnt,
                    "share_pct": round((cnt / analyzed_prompts) * 100.0, 1) if analyzed_prompts > 0 else 0.0,
                    "avg_prompt_chars": round(st["char_sum"] / cnt),
                    "sessions": len(sids),
                    "avg_session_tokens": round(avg_sess_tokens),
                    "avg_session_cost_usd": round(avg_sess_cost, 4),
                }
            )
        by_intent.sort(key=lambda item: (-item["captures"], item["label"]))

        by_length_bucket: list[dict[str, Any]] = []
        for b_id, label, _, _ in LENGTH_BUCKETS:
            bst = bucket_stats[b_id]
            cnt = int(bst["captures"])
            sids = bst["sessions"]
            linked_sids = [s for s in sids if s in session_stats_map]
            avg_sess_tokens = (
                sum(session_stats_map[s]["total_tokens"] for s in linked_sids) / len(linked_sids)
                if linked_sids
                else 0.0
            )
            avg_sess_cost = (
                sum(session_stats_map[s]["cost_usd"] for s in linked_sids) / len(linked_sids)
                if linked_sids
                else 0.0
            )
            by_length_bucket.append(
                {
                    "bucket": b_id,
                    "label": label,
                    "captures": cnt,
                    "share_pct": round((cnt / analyzed_prompts) * 100.0, 1) if analyzed_prompts > 0 else 0.0,
                    "avg_prompt_chars": round(bst["char_sum"] / cnt) if cnt > 0 else 0,
                    "avg_session_tokens": round(avg_sess_tokens),
                    "avg_session_cost_usd": round(avg_sess_cost, 4),
                }
            )

        total_count = int(summary_row["total_captures"] or 0) if summary_row else 0
        prompt_count = int(summary_row["prompt_count"] or 0) if summary_row else 0
        dup_rate_pct = (
            round((duplicate_prompt_count / analyzed_prompts) * 100.0, 1)
            if analyzed_prompts > 0
            else 0.0
        )
        code_pct = (
            round((prompts_with_code_count / analyzed_prompts) * 100.0, 1)
            if analyzed_prompts > 0
            else 0.0
        )

        summary = {
            "total_captures": total_count,
            "unique_sessions": int(summary_row["unique_sessions"] or 0) if summary_row else 0,
            "unique_users": int(summary_row["unique_users"] or 0) if summary_row else 0,
            "total_bytes": int(summary_row["total_bytes"] or 0) if summary_row else 0,
            "prompt_count": prompt_count,
            "analyzed_prompt_count": analyzed_prompts,
            "avg_prompt_chars": round(float(summary_row["avg_prompt_chars"] or 0.0)) if summary_row else 0,
            "median_prompt_chars": round(float(summary_row["median_prompt_chars"] or 0.0)) if summary_row else 0,
            "p95_prompt_chars": round(float(summary_row["p95_prompt_chars"] or 0.0)) if summary_row else 0,
            "prompts_with_code_count": prompts_with_code_count,
            "prompts_with_code_pct": code_pct,
            "duplicate_prompt_count": duplicate_prompt_count,
            "duplicate_prompt_rate_pct": dup_rate_pct,
            "sensitive_pattern_count": sensitive_pattern_count,
            "correlated_requests": correlated_requests,
            "correlated_tokens": correlated_tokens,
            "correlated_cost_usd": round(correlated_cost_usd, 4),
        }

        def format_captures() -> list[dict[str, Any]]:
            captures_out: list[dict[str, Any]] = []
            for r in capture_rows:
                p_text, response, arguments = (
                    redact_credential_text(text) if text else text
                    for text in (r["prompt_text"], r["response_text"], r["tool_arguments"])
                )
                text_for_intent = p_text or response or arguments
                intent = classify_prompt_intent(text_for_intent)
                sid = str(r["session_id"] or "")
                s_stats = session_stats_map.get((sid, r["user_identifier"], r["agent_type"]))
                captures_out.append(
                    {
                        "id": int(r["id"]),
                        "occurred_at": r["occurred_at"].isoformat(),
                        "session_id": sid,
                        "user_identifier": r["user_identifier"],
                        "display_name": r["display_name"],
                        "team_name": r["team_name"],
                        "agent_type": r["agent_type"],
                        "model": r["model"],
                        "tool_name": r["tool_name"],
                        "capture_type": r["capture_type"],
                        "prompt_text": p_text,
                        "response_text": response,
                        "tool_arguments": arguments,
                        "content_bytes": int(r["content_bytes"] or 0),
                        "intent": intent,
                        "intent_label": INTENT_LABELS.get(intent, "General / Other"),
                        "prompt_chars": len(p_text) if p_text else 0,
                        "has_code_context": has_code_context(p_text or response),
                        "session_requests": int(s_stats["api_requests"]) if s_stats else 0,
                        "session_tokens": int(s_stats["total_tokens"]) if s_stats else 0,
                        "session_cost_usd": round(float(s_stats["cost_usd"]), 4) if s_stats else 0.0,
                    }
                )
            return captures_out

        captures_out = await run_in_threadpool(format_captures)

        payload: dict[str, Any] = {
            "privacy_mode": privacy_mode,
            "content_retention_days": content_retention_days,
            "total_count": total_count,
            "limit": limit,
            "offset": offset,
            "summary": summary,
            "by_type": [
                {
                    "capture_type": r["capture_type"],
                    "captures": int(r["captures"] or 0),
                    "total_bytes": int(r["total_bytes"] or 0),
                }
                for r in by_type_rows
            ],
            "daily": [
                {
                    "day": r["day"].isoformat(),
                    "captures": int(r["captures"] or 0),
                    "unique_sessions": int(r["unique_sessions"] or 0),
                    "avg_prompt_chars": round(float(r["avg_prompt_chars"] or 0.0)),
                    "total_bytes": int(r["total_bytes"] or 0),
                }
                for r in daily_rows
            ],
            "by_intent": by_intent,
            "by_length_bucket": by_length_bucket,
            "by_model": [
                {
                    "agent_type": r["agent_type"],
                    "model": r["model"],
                    "captures": int(r["captures"] or 0),
                    "avg_prompt_chars": round(float(r["avg_prompt_chars"] or 0.0)),
                    "total_bytes": int(r["total_bytes"] or 0),
                }
                for r in by_model_rows
            ],
            "top_sessions": top_sessions,
            "top_users": [
                {
                    "user_identifier": r["user_identifier"],
                    "display_name": r["display_name"],
                    "team_name": r["team_name"],
                    "captures": int(r["captures"] or 0),
                    "unique_sessions": int(r["unique_sessions"] or 0),
                    "avg_prompt_chars": round(float(r["avg_prompt_chars"] or 0.0)),
                    "total_bytes": int(r["total_bytes"] or 0),
                    "api_requests": int(r["api_requests"] or 0),
                    "total_tokens": int(r["total_tokens"] or 0),
                    "cost_usd": round(float(r["cost_usd"] or 0.0), 4),
                }
                for r in top_user_rows
            ],
            "captures": captures_out,
        }
        payload["insights"] = compute_content_capture_insights(payload, span_days)
        return payload

    async def get_collector_health(
        self,
        org_id: UUID,
        *,
        window: tuple[datetime, datetime] | None = None,
        offline_threshold_minutes: int | None = None,
    ) -> dict[str, Any]:
        """Return registered collector statuses, buffer depth, and completeness status."""
        threshold = (
            offline_threshold_minutes
            if offline_threshold_minutes is not None
            else settings.collector_offline_threshold_minutes
        )
        async with tenant_connection(self.pool, org_id) as conn:
            rows = await conn.fetch(
                """
                SELECT
                    collector_id,
                    hostname,
                    developer_identifier,
                    collector_version,
                    os_platform,
                    deployment_mode,
                    status,
                    pending_events,
                    pending_bytes,
                    max_buffer_bytes,
                    dropped_events,
                    rejected_events,
                    oldest_pending_event_at,
                    last_successful_delivery_at,
                    last_heartbeat_at,
                    first_seen_at,
                    key_prefix,
                    COALESCE(losses.reported, 0) AS reported
                FROM collectors
                LEFT JOIN (
                    SELECT org_id, collector_id, SUM(events) AS reported
                    FROM collector_losses
                    WHERE org_id = $1 AND reported_at >= $2 AND reported_at < $3
                    GROUP BY org_id, collector_id
                ) losses USING (org_id, collector_id)
                WHERE org_id = $1
                ORDER BY last_heartbeat_at DESC, collector_id ASC
                """,
                org_id,
                *(window or (datetime.now(UTC) - timedelta(hours=24), datetime.now(UTC))),
            )

        now = datetime.now(UTC)
        collectors: list[dict[str, Any]] = []
        healthy = 0
        degraded = 0
        offline = 0
        total_pending_events = 0
        total_pending_bytes = 0
        total_dropped_events = 0
        total_rejected_events = 0
        max_oldest_pending_age_sec: int | None = None
        has_auth_error_or_degraded = False

        for r in rows:
            last_hb = r["last_heartbeat_at"]
            last_hb_utc = last_hb.replace(tzinfo=UTC) if last_hb.tzinfo is None else last_hb.astimezone(UTC)
            heartbeat_stale = (now - last_hb_utc).total_seconds() > threshold * 60
            raw_status = str(r["status"])
            effective_status = "offline" if heartbeat_stale else raw_status

            if effective_status == "healthy":
                healthy += 1
            elif effective_status in {"degraded", "recovering", "paused", "auth_error"}:
                degraded += 1
                if effective_status in {"degraded", "auth_error"}:
                    has_auth_error_or_degraded = True
            else:
                offline += 1

            pending_events = int(r["pending_events"] or 0)
            pending_bytes = int(r["pending_bytes"] or 0)
            max_buffer_bytes = int(r["max_buffer_bytes"] or 536_870_912)
            dropped_events = int(r["dropped_events"] or 0)
            rejected_events = int(r["rejected_events"] or 0)

            total_pending_events += pending_events
            total_pending_bytes += pending_bytes
            total_dropped_events += dropped_events
            total_rejected_events += rejected_events

            buffer_utilization_pct = (
                round(min(100.0, (pending_bytes / max_buffer_bytes) * 100.0), 1)
                if max_buffer_bytes > 0
                else 0.0
            )

            oldest_pending = r["oldest_pending_event_at"]
            oldest_pending_utc: datetime | None = None
            oldest_pending_age_sec: int | None = None
            if oldest_pending is not None:
                oldest_pending_utc = (
                    oldest_pending.replace(tzinfo=UTC)
                    if oldest_pending.tzinfo is None
                    else oldest_pending.astimezone(UTC)
                )
                oldest_pending_age_sec = max(0, int((now - oldest_pending_utc).total_seconds()))
                if (
                    max_oldest_pending_age_sec is None
                    or oldest_pending_age_sec > max_oldest_pending_age_sec
                ):
                    max_oldest_pending_age_sec = oldest_pending_age_sec

            last_delivery = r["last_successful_delivery_at"]
            last_delivery_utc = (
                (
                    last_delivery.replace(tzinfo=UTC)
                    if last_delivery.tzinfo is None
                    else last_delivery.astimezone(UTC)
                )
                if last_delivery is not None
                else None
            )
            first_seen = r["first_seen_at"]
            first_seen_utc = (
                (
                    first_seen.replace(tzinfo=UTC)
                    if first_seen.tzinfo is None
                    else first_seen.astimezone(UTC)
                )
                if first_seen is not None
                else None
            )

            collectors.append(
                {
                    "collector_id": str(r["collector_id"]),
                    "hostname": str(r["hostname"] or ""),
                    "developer_identifier": r["developer_identifier"],
                    "collector_version": str(r["collector_version"] or ""),
                    "os_platform": str(r["os_platform"] or ""),
                    "deployment_mode": str(r["deployment_mode"]),
                    "status": raw_status,
                    "effective_status": effective_status,
                    "heartbeat_stale": heartbeat_stale,
                    "pending_events": pending_events,
                    "pending_bytes": pending_bytes,
                    "max_buffer_bytes": max_buffer_bytes,
                    "buffer_utilization_pct": buffer_utilization_pct,
                    "dropped_events": dropped_events,
                    "rejected_events": rejected_events,
                    "oldest_pending_event_at": (
                        oldest_pending_utc.isoformat() if oldest_pending_utc is not None else None
                    ),
                    "oldest_pending_age_sec": oldest_pending_age_sec,
                    "last_successful_delivery_at": (
                        last_delivery_utc.isoformat() if last_delivery_utc is not None else None
                    ),
                    "last_heartbeat_at": last_hb_utc.isoformat(),
                    "first_seen_at": (
                        first_seen_utc.isoformat() if first_seen_utc is not None else None
                    ),
                    "key_prefix": str(r["key_prefix"] or ""),
                }
            )

        reported = sum(int(r["reported"]) for r in rows)
        last_delivery_at = max(
            (c["last_successful_delivery_at"] for c in collectors if c["last_successful_delivery_at"]),
            default=None,
        )
        registered = len(collectors)
        if registered == 0:
            completeness_status = "direct_only"
        elif reported > 0:
            completeness_status = "data_loss"
        elif offline > 0 or (degraded > 0 and has_auth_error_or_degraded):
            completeness_status = "degraded"
        elif total_pending_events > 0:
            completeness_status = "backfilling"
        else:
            completeness_status = "complete"

        return {
            "summary": {
                "registered": registered,
                "reported_drops": reported,
                "last_successful_delivery_at": last_delivery_at,
                "healthy": healthy,
                "degraded": degraded,
                "offline": offline,
                "pending_events": total_pending_events,
                "pending_bytes": total_pending_bytes,
                "dropped_events": total_dropped_events,
                "rejected_events": total_rejected_events,
                "oldest_pending_age_sec": max_oldest_pending_age_sec,
                "completeness_status": completeness_status,
            },
            "collectors": collectors,
            "offline_threshold_minutes": threshold,
        }

    async def delete_collector(
        self,
        org_id: UUID,
        collector_id: str,
        *,
        connection: asyncpg.Connection | None = None,
    ) -> dict[str, Any] | None:
        """Delete a registered collector for an organization and return removed metadata."""
        async with (
            tenant_connection(self.pool, org_id)
            if connection is None
            else nullcontext(connection)
        ) as conn:
            row = await conn.fetchrow(
                """
                DELETE FROM collectors
                WHERE org_id = $1 AND collector_id = $2
                RETURNING collector_id, hostname, deployment_mode
                """,
                org_id,
                collector_id,
            )
        return dict(row) if row is not None else None
