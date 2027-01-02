from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from uuid import uuid4

import pytest

from metis.analytics.repository import AnalyticsRepository


class _FakeConn:
    def __init__(self, *, fetchrow_results: list | None = None, fetch_results: list | None = None) -> None:
        self.queries: list[tuple[str, tuple]] = []
        self._fetchrow_iter = iter(fetchrow_results or [])
        self._fetch_iter = iter(fetch_results or [])

    async def fetchrow(self, sql: str, *args):
        self.queries.append((sql, args))
        return next(self._fetchrow_iter)

    async def fetch(self, sql: str, *args):
        self.queries.append((sql, args))
        return next(self._fetch_iter)


class _FakePool:
    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn

    @asynccontextmanager
    async def acquire(self, timeout: float | None = None):
        yield self._conn


@pytest.mark.asyncio
async def test_spend_and_tokens_returns_previous_summary_and_aligned_daily() -> None:
    org_id = uuid4()
    conn = _FakeConn(
        fetchrow_results=[
            {
                "totals": json.dumps(
                    {
                        "cost_usd": 120.0,
                        "requests": 20,
                        "input_tokens": 5000,
                        "output_tokens": 2000,
                        "cache_read_tokens": 10000,
                        "cache_creation_tokens": 1000,
                        "reported_cost_count": 20,
                        "estimated_cost_count": 0,
                        "historical_cost_count": 0,
                        "subscription_cost_count": 0,
                    }
                ),
                "previous_totals": json.dumps(
                    {
                        "cost_usd": 80.0,
                        "requests": 10,
                        "input_tokens": 3000,
                        "output_tokens": 1000,
                        "cache_read_tokens": 4000,
                        "cache_creation_tokens": 500,
                        "reported_cost_count": 10,
                        "estimated_cost_count": 0,
                        "historical_cost_count": 0,
                        "subscription_cost_count": 0,
                    }
                ),
                "daily": json.dumps(
                    [
                        {
                            "day": "2026-11-08",
                            "cost_usd": 60.0,
                            "requests": 10,
                            "input_tokens": 2500,
                            "output_tokens": 1000,
                            "cache_read_tokens": 5000,
                            "cache_creation_tokens": 500,
                            "reported_cost_count": 10,
                            "estimated_cost_count": 0,
                            "historical_cost_count": 0,
                            "subscription_cost_count": 0,
                        }
                    ]
                ),
                "previous_daily": json.dumps(
                    [
                        {
                            "day": "2026-11-01",
                            "cost_usd": 40.0,
                            "requests": 5,
                            "input_tokens": 1500,
                            "output_tokens": 500,
                            "cache_read_tokens": 2000,
                            "cache_creation_tokens": 250,
                            "reported_cost_count": 5,
                            "estimated_cost_count": 0,
                            "historical_cost_count": 0,
                            "subscription_cost_count": 0,
                        }
                    ]
                ),
                "by_provider": "[]",
                "by_model": "[]",
                "by_team": "[]",
                "by_user": "[]",
            }
        ]
    )
    repo = AnalyticsRepository(_FakePool(conn))  # type: ignore[arg-type]

    res = await repo.get_spend_and_tokens(
        org_id,
        team="Platform",
        agent="claude_code",
        start_date=date(2026, 11, 8),
        end_date=date(2026, 11, 14),
    )

    assert res["days"] == 7
    assert res["previous_summary"] == {
        "total_cost_usd": 80.0,
        "cost_coverage": {
            "reported": 10,
            "estimated": 0,
            "historical": 0,
            "subscription": 0,
            "unavailable": 0,
        },
        "total_requests": 10,
        "total_tokens": 8500,
        "input_tokens": 3000,
        "output_tokens": 1000,
        "cache_read_tokens": 4000,
        "cache_creation_tokens": 500,
    }
    assert res["previous_daily"] == [
        {
            "day": "2026-11-01",
            "aligned_day": "2026-11-08",
            "cost_usd": 40.0,
            "cost_coverage": {
                "reported": 5,
                "estimated": 0,
                "historical": 0,
                "subscription": 0,
                "unavailable": 0,
            },
            "input_tokens": 1500,
            "output_tokens": 500,
            "cache_read_tokens": 2000,
            "cache_creation_tokens": 250,
        }
    ]
    sql, args = conn.queries[0]
    assert "d.org_id = $1" in sql
    assert args[0] == org_id
    assert args[1] == date(2026, 11, 8)
    assert args[-1] == date(2026, 11, 1)


@pytest.mark.asyncio
async def test_cache_efficiency_returns_previous_summary_and_aligned_daily() -> None:
    org_id = uuid4()
    conn = _FakeConn(
        fetchrow_results=[
            {
                "app_settings": {"cache_hit_target_pct": 70},
                "input_tokens": 1000,
                "cache_creation_tokens": 1000,
                "cache_read_tokens": 8000,
                "priced_cache_reads": 8000,
                "estimated_savings_usd": 2.4,
                "net_cache_savings_usd": 2.0,
                "prev_input_tokens": 2000,
                "prev_cache_creation_tokens": 1000,
                "prev_cache_read_tokens": 7000,
                "prev_priced_cache_reads": 7000,
                "prev_estimated_savings_usd": 2.1,
                "prev_net_cache_savings_usd": 1.6,
            },
            {
                "total_cache_upside_usd": 0.0,
                "by_user": "[]",
                "by_team": "[]",
                "by_model": "[]",
            },
        ],
        fetch_results=[
            [
                {
                    "is_current": False,
                    "day": date(2026, 11, 1),
                    "input_tokens": 2000,
                    "cache_creation_tokens": 1000,
                    "cache_read_tokens": 7000,
                },
                {
                    "is_current": True,
                    "day": date(2026, 11, 8),
                    "input_tokens": 1000,
                    "cache_creation_tokens": 1000,
                    "cache_read_tokens": 8000,
                },
            ],
            [],
        ],
    )
    repo = AnalyticsRepository(_FakePool(conn))  # type: ignore[arg-type]

    res = await repo.get_cache_efficiency(
        org_id,
        start_date=date(2026, 11, 8),
        end_date=date(2026, 11, 14),
    )

    assert res["days"] == 7
    assert res["summary"]["cache_hit_ratio_pct"] == 80.0
    assert res["previous_summary"] == {
        "cache_hit_ratio_pct": 70.0,
        "estimated_savings_usd": 2.1,
        "net_cache_savings_usd": 1.6,
        "cache_read_tokens": 7000,
        "priced_cache_reads": 7000,
        "cache_creation_tokens": 1000,
        "uncached_input_tokens": 2000,
    }
    assert res["daily"] == [
        {"day": "2026-11-08", "cache_hit_ratio_pct": 80.0, "cache_read_tokens": 8000}
    ]
    assert res["previous_daily"] == [
        {
            "day": "2026-11-01",
            "aligned_day": "2026-11-08",
            "cache_hit_ratio_pct": 70.0,
            "cache_read_tokens": 7000,
        }
    ]

    # Zero prior prompt tokens yields None for previous cache_hit_ratio_pct
    zero_prev_conn = _FakeConn(
        fetchrow_results=[
            {
                "app_settings": {},
                "input_tokens": 100,
                "cache_creation_tokens": 0,
                "cache_read_tokens": 900,
                "priced_cache_reads": 900,
                "estimated_savings_usd": 0.5,
                "net_cache_savings_usd": 0.5,
                "prev_input_tokens": 0,
                "prev_cache_creation_tokens": 0,
                "prev_cache_read_tokens": 0,
                "prev_priced_cache_reads": 0,
                "prev_estimated_savings_usd": 0.0,
                "prev_net_cache_savings_usd": None,
            },
            None,
        ],
        fetch_results=[[], []],
    )
    zero_res = await AnalyticsRepository(_FakePool(zero_prev_conn)).get_cache_efficiency(org_id, days=7)  # type: ignore[arg-type]
    assert zero_res["previous_summary"]["cache_hit_ratio_pct"] is None
    assert zero_res["previous_summary"]["net_cache_savings_usd"] is None


@pytest.mark.asyncio
async def test_weekly_adoption_returns_window_summary_and_previous_summary() -> None:
    org_id = uuid4()
    conn = _FakeConn(
        fetch_results=[
            [{"day": date(2026, 11, 8), "measured": 7200.0, "estimated": 0.0}],
            [
                {
                    "period_start": date(2026, 11, 8),
                    "wau": 5,
                    "sessions": 12,
                    "requests": 60,
                    "errors": 3,
                }
            ],
            [],
            [{"tool_name": "Bash", "calls": 25, "total_tool_calls": 25, "accepted": 20, "rejected": 5, "avg_duration_ms": 100.0}],
        ],
        fetchrow_results=[
            {
                "errors": "[]",
                "errors_by_status": "[]",
                "curr_active_users": 5,
                "curr_distinct_sessions": 12,
                "curr_metric_sessions": 10,
                "curr_requests": 60,
                "curr_errors": 3,
                "prev_active_users": 4,
                "prev_distinct_sessions": 8,
                "prev_metric_sessions": 6,
                "prev_requests": 40,
                "prev_errors": 2,
                "prev_tool_calls": 18,
                "prev_measured_sec": 3600.0,
                "prev_estimated_sec": 0.0,
            }
        ],
    )
    repo = AnalyticsRepository(_FakePool(conn))  # type: ignore[arg-type]

    res = await repo.get_weekly_adoption(
        org_id,
        start_date=date(2026, 11, 8),
        end_date=date(2026, 11, 14),
        interval="day",
    )

    assert res["days"] == 7
    assert res["summary"] == {
        "active_users": 5,
        "sessions": 12,
        "sessions_per_user": 2.4,
        "active_hours": 2.0,
        "active_time_source": "measured",
        "requests": 60,
        "errors": 3,
        "error_rate_pct": 4.76,
        "total_tool_calls": 25,
    }
    assert res["previous_summary"] == {
        "active_users": 4,
        "sessions": 8,
        "sessions_per_user": 2.0,
        "active_hours": 1.0,
        "active_time_source": "measured",
        "requests": 40,
        "errors": 2,
        "error_rate_pct": 4.76,
        "total_tool_calls": 18,
    }


@pytest.mark.asyncio
async def test_seat_utilization_computes_prior_30d_active_count() -> None:
    org_id = uuid4()
    now = datetime.now(UTC)
    conn = _FakeConn(
        fetch_results=[
            [
                {
                    "user_identifier": "a@acme.dev",
                    "display_name": "A",
                    "team_name": "Core",
                    "is_licensed": True,
                    "monthly_seat_cost": 30.0,
                    "seat_cost_source": "workspace_default",
                    "custom_seat_cost_override": False,
                    "provider_subscriptions": "[]",
                    "first_seen_at": now,
                    "last_seen_at": now,
                    "requests": 10,
                    "sessions": 2,
                    "cost_usd": 5.0,
                    "cost_requests": 10,
                    "reported_cost_count": 10,
                    "estimated_cost_count": 0,
                    "historical_cost_count": 0,
                    "subscription_cost_count": 0,
                    "active_time_seconds": 3600.0,
                    "total_tokens": 1000,
                    "is_dormant": False,
                    "was_active_prev_30d": True,
                },
                {
                    "user_identifier": "b@acme.dev",
                    "display_name": "B",
                    "team_name": "Core",
                    "is_licensed": True,
                    "monthly_seat_cost": 30.0,
                    "seat_cost_source": "workspace_default",
                    "custom_seat_cost_override": False,
                    "provider_subscriptions": "[]",
                    "first_seen_at": now,
                    "last_seen_at": now,
                    "requests": 5,
                    "sessions": 1,
                    "cost_usd": 2.0,
                    "cost_requests": 5,
                    "reported_cost_count": 5,
                    "estimated_cost_count": 0,
                    "historical_cost_count": 0,
                    "subscription_cost_count": 0,
                    "active_time_seconds": 1800.0,
                    "total_tokens": 500,
                    "is_dormant": False,
                    "was_active_prev_30d": False,
                },
                {
                    "user_identifier": "c@acme.dev",
                    "display_name": "C",
                    "team_name": "Core",
                    "is_licensed": False,
                    "monthly_seat_cost": 0.0,
                    "seat_cost_source": "workspace_default",
                    "custom_seat_cost_override": False,
                    "provider_subscriptions": "[]",
                    "first_seen_at": None,
                    "last_seen_at": None,
                    "requests": 0,
                    "sessions": 0,
                    "cost_usd": 0.0,
                    "cost_requests": 0,
                    "reported_cost_count": 0,
                    "estimated_cost_count": 0,
                    "historical_cost_count": 0,
                    "subscription_cost_count": 0,
                    "active_time_seconds": 0.0,
                    "total_tokens": 0,
                    "is_dormant": True,
                    "was_active_prev_30d": True,
                },
            ]
        ]
    )
    repo = AnalyticsRepository(_FakePool(conn))  # type: ignore[arg-type]

    res = await repo.get_seat_utilization(org_id, days=30, dormant_days=14)
    assert res["summary"]["licensed_seats"] == 2
    assert res["summary"]["active_30d"] == 2
    assert res["previous_summary"] == {"active_30d": 1, "utilization_pct": 50.0}


@pytest.mark.asyncio
async def test_deep_insights_productivity_and_reliability_include_previous_summary() -> None:
    org_id = uuid4()

    prod_conn = _FakeConn(
        fetch_results=[
            [],  # exporter_productivity
            [
                {"is_current": False, "day": date(2026, 11, 1), "loc_added": 200, "loc_removed": 50, "commits": 2, "prs": 1},
                {"is_current": True, "day": date(2026, 11, 8), "loc_added": 400, "loc_removed": 100, "commits": 4, "prs": 2},
            ],
            [],  # prod_team_rows
            [
                {"is_current": False, "day": date(2026, 11, 1), "tool_events": 15, "successful_tools": 12},
                {"is_current": True, "day": date(2026, 11, 8), "tool_events": 30, "successful_tools": 28},
            ],
            [],  # sess_bucket_rows
            [],  # delivery_rows
        ],
        fetchrow_results=[
            {
                "total_sessions": 10,
                "model_observed_sessions": 10,
                "multi_model_sessions": 3,
                "avg_turns": 8.0,
                "median_turns": 6.0,
                "p90_turns": 14.0,
                "avg_cost_usd": 0.25,
                "priced_sessions": 10,
                "avg_tokens": 5000.0,
                "avg_duration_min": 9.0,
                "prev_total_sessions": 8,
                "prev_model_observed_sessions": 8,
                "prev_multi_model_sessions": 1,
                "prev_avg_turns": 6.0,
                "prev_median_turns": 5.0,
                "prev_p90_turns": 11.0,
                "prev_avg_cost_usd": 0.2,
                "prev_priced_sessions": 8,
                "prev_avg_tokens": 4000.0,
                "prev_avg_duration_min": 7.0,
            }
        ],
    )
    prod = await AnalyticsRepository(_FakePool(prod_conn)).get_deep_insights(  # type: ignore[arg-type]
        org_id, section="productivity", start_date=date(2026, 11, 8), end_date=date(2026, 11, 14)
    )
    assert prod["productivity"]["summary"]["net_loc"] == 300
    assert prod["productivity"]["previous_summary"] == {
        "loc_added": 200,
        "loc_removed": 50,
        "net_loc": 150,
        "commits": 2,
        "prs": 1,
        "loc_per_commit": 100.0,
        "tool_events": 15,
        "successful_tools": 12,
    }
    assert prod["session_depth"]["previous_summary"]["median_turns"] == 5.0
    assert prod["session_depth"]["previous_summary"]["multi_model_sessions"] == 1

    rel_conn = _FakeConn(
        fetch_results=[[], [], []],
        fetchrow_results=[
            {
                "requests": 100,
                "timed_requests": 90,
                "errors": 2,
                "rate_limit_errors": 1,
                "p50_ms": 400.0,
                "p95_ms": 1200.0,
                "p99_ms": 2000.0,
                "prev_requests": 80,
                "prev_timed_requests": 75,
                "prev_errors": 4,
                "prev_rate_limit_errors": 2,
                "prev_p50_ms": 500.0,
                "prev_p95_ms": 1500.0,
                "prev_p99_ms": 2500.0,
                "daily": "[]",
                "errors_by_status": "[]",
            }
        ],
    )
    rel = await AnalyticsRepository(_FakePool(rel_conn)).get_deep_insights(  # type: ignore[arg-type]
        org_id, section="reliability_overview", start_date=date(2026, 11, 8), end_date=date(2026, 11, 14)
    )
    assert rel["latency_reliability"]["previous_summary"] == {
        "total_requests": 80,
        "timed_requests": 75,
        "total_errors": 4,
        "rate_limit_errors": 2,
        "error_rate_pct": 4.76,
        "p50_ms": 500.0,
        "p95_ms": 1500.0,
        "p99_ms": 2500.0,
    }
