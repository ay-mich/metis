from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from uuid import uuid4

import httpx
import pytest

from metis.analytics.repository import AnalyticsRepository
from metis.main import app


class _FakeConn:
    def __init__(self, fetchrow_results: list, fetch_results: list) -> None:
        self._fetchrow_iter = iter(fetchrow_results)
        self._fetch_iter = iter(fetch_results)

    async def fetchrow(self, query: str, *args):
        if "SELECT name, app_settings FROM organizations" in query:
            return {"name": "Test", "app_settings": {}}
        return next(self._fetchrow_iter)

    async def fetch(self, query: str, *args):
        return next(self._fetch_iter)

    async def execute(self, query: str, *args):
        return "SET"

    @asynccontextmanager
    async def transaction(self):
        yield self


class _FakePool:
    def __init__(self, fetchrow_results: list, fetch_results: list) -> None:
        self._fetchrow_results = fetchrow_results
        self._fetch_results = fetch_results

    @asynccontextmanager
    async def acquire(self, timeout: float | None = None):
        yield _FakeConn(self._fetchrow_results, self._fetch_results)


@pytest.mark.asyncio
async def test_get_user_detail_computes_stats_and_trends() -> None:
    now = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
    pool = _FakePool(
        fetchrow_results=[
            # seat_row
            {
                "user_identifier": "dev001@acme.dev",
                "display_name": "Engineer 001",
                "team_name": "Platform",
                "is_licensed": True,
                "monthly_seat_cost": 30.0,
                "first_seen_at": now,
                "last_seen_at": now,
                "is_dormant": False,
            },
            # curr_stats
            {
                "total_cost_usd": 120.5,
                "total_requests": 200,
                "errors": 4,
                "input_tokens": 100_000,
                "output_tokens": 50_000,
                "cache_read_tokens": 800_000,
                "cache_creation_tokens": 100_000,
                "active_time_seconds": 36_000.0,
                "tool_calls": 95,
                "estimated_savings_usd": 2.16,
            },
            # prev_stats
            {
                "total_cost_usd": 100.0,
                "total_requests": 160,
                "input_tokens": 200_000,
                "cache_read_tokens": 600_000,
                "cache_creation_tokens": 200_000,
                "active_time_seconds": 18_000.0,
            },
            # api_summary
            {
                "curr_sessions": 24,
                "prev_sessions": 20,
                "avg_latency_ms": 1420.4,
            },
        ],
        fetch_results=[
            [
                {"day": date(2026, 10, 29), "measured": 18_000.0, "estimated": 0.0},
                {"day": date(2026, 11, 27), "measured": 36_000.0, "estimated": 0.0},
            ],
            # daily_rows
            [
                {
                    "day": date(2026, 11, 27),
                    "cost_usd": 12.345,
                    "requests": 22,
                    "errors": 1,
                    "input_tokens": 10_000,
                    "output_tokens": 5_000,
                    "cache_read_tokens": 80_000,
                    "cache_creation_tokens": 10_000,
                    "active_time_seconds": 3600.0,
                    "sessions": 3,
                }
            ],
            # weekly_rows
            [
                {
                    "week_start": date(2026, 11, 23),
                    "sessions": 10,
                    "requests": 98,
                    "errors": 2,
                    "cost_usd": 55.25,
                    "active_seconds": 18_000.0,
                }
            ],
            # by_model_rows
            [
                {
                    "model": "claude-sonnet-4-20250514",
                    "requests": 200,
                    "cost_usd": 120.5,
                    "total_tokens": 1_050_000,
                }
            ],
            # surface_rows
            [
                {
                    "client_surface": "cli",
                    "requests": 200,
                    "cost_usd": 120.5,
                }
            ],
            # tool_rows
            [
                {
                    "tool_name": "Edit",
                    "calls": 50,
                    "accepted": 45,
                    "rejected": 5,
                    "failed": 3,
                    "avg_duration_ms": 180.2,
                }
            ],
            # error_rows
            [{"error_type": "rate_limit", "count": 4}],
        ],
    )

    repo = AnalyticsRepository(pool)  # type: ignore[arg-type]
    detail = await repo.get_user_detail(uuid4(), "dev001@acme.dev", days=30, end_date=now.date())

    assert detail is not None
    assert detail["profile"]["display_name"] == "Engineer 001"
    assert detail["profile"]["status"] == "active"

    summary = detail["summary"]
    assert summary["total_cost_usd"] == 120.5
    assert summary["cost_change_pct"] == 20.5
    assert summary["requests_change_pct"] == 25.0
    assert summary["sessions"] == 24
    assert summary["sessions_change_pct"] == 20.0
    assert summary["active_hours"] == 10.0
    assert summary["active_time_source"] == "measured"
    assert summary["active_hours_change_pct"] == 100.0
    assert summary["cache_hit_ratio_pct"] == 80.0
    assert summary["prev_cache_hit_ratio_pct"] == 60.0
    assert summary["avg_latency_ms"] == 1420.0
    assert summary["error_rate_pct"] == round((4 / 204) * 100.0, 2)

    assert len(detail["daily"]) == 1
    assert detail["daily"][0]["cache_hit_ratio_pct"] == 80.0
    assert len(detail["weekly"]) == 1
    assert detail["weekly"][0]["error_rate_pct"] == 2.0
    assert detail["top_tools"][0]["accept_rate_pct"] == 90.0
    assert detail["top_tools"][0]["failed"] == 3


@pytest.mark.asyncio
async def test_user_detail_endpoint_returns_404_when_not_found() -> None:
    pool = _FakePool(fetchrow_results=[None, None], fetch_results=[])
    app.state.analytics_repo = AnalyticsRepository(pool)  # type: ignore[arg-type]
    app.state.default_org_id = uuid4()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        resp = await client.get("/api/v1/users/unknown@acme.dev?days=30")
        assert resp.status_code == 404
        assert resp.json()["detail"] == "User not found"


@pytest.mark.asyncio
async def test_user_detail_endpoint_rejects_write_only_ingest_key() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        resp = await client.get(
            "/api/v1/users/dev001@acme.dev",
            headers={"Authorization": "Bearer mt_live_secret_token"},
        )
        assert resp.status_code == 403


@pytest.mark.asyncio
async def test_update_user_profile_updates_team_and_settings() -> None:
    now = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
    pool = _FakePool(
        fetchrow_results=[
            {
                "user_identifier": "dev001@acme.dev",
                "display_name": "Alex Chen",
                "team_name": "Platform",
                "is_licensed": True,
                "monthly_seat_cost": 100.0,
                "first_seen_at": now,
                "last_seen_at": now,
                "is_dormant": False,
            }
        ],
        fetch_results=[],
    )
    app.state.analytics_repo = AnalyticsRepository(pool)  # type: ignore[arg-type]
    app.state.default_org_id = uuid4()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        resp = await client.patch(
            "/api/v1/users/dev001@acme.dev",
            json={
                "display_name": "Alex Chen",
                "team_name": "Platform",
                "monthly_seat_cost": 100,
                "is_licensed": True,
            },
        )
        assert resp.status_code == 200
        body = resp.json()["profile"]
        assert body["display_name"] == "Alex Chen"
        assert body["team_name"] == "Platform"
        assert body["monthly_seat_cost"] == 100.0
        assert body["is_licensed"] is True


@pytest.mark.asyncio
async def test_update_user_profile_rejects_negative_cost_and_missing_user() -> None:
    pool = _FakePool(fetchrow_results=[None, None], fetch_results=[])
    app.state.analytics_repo = AnalyticsRepository(pool)  # type: ignore[arg-type]
    app.state.default_org_id = uuid4()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        bad = await client.patch(
            "/api/v1/users/dev001@acme.dev",
            json={"monthly_seat_cost": -10},
        )
        assert bad.status_code == 422

        missing = await client.patch(
            "/api/v1/users/missing@acme.dev",
            json={"team_name": "Platform"},
        )
        assert missing.status_code == 404


@pytest.mark.asyncio
async def test_user_events_endpoint_returns_paginated_activity_log() -> None:
    now = datetime(2026, 11, 28, 12, 30, tzinfo=UTC)
    pool = _FakePool(
        fetchrow_results=[None],
        fetch_results=[
            [
                {
                    "kind": "api",
                    "occurred_at": now,
                    "session_id": "sess-abc12345",
                    "agent_type": "claude_code",
                    "client_surface": "cli",
                    "name": "claude-sonnet-4-20250514",
                    "event_type": "api_request",
                    "input_tokens": 1200,
                    "output_tokens": 450,
                    "cache_read_tokens": 8800,
                    "cache_creation_tokens": 0,
                    "total_tokens": 10450,
                    "cache_hit_ratio_pct": 88.0,
                    "cost_usd": 0.01299,
                    "duration_ms": 1420,
                    "status_code": None,
                    "error_type": None,
                    "decision": None,
                    "success": None,
                    "total_count": 2,
                },
                {
                    "kind": "tool",
                    "occurred_at": now,
                    "session_id": "sess-abc12345",
                    "agent_type": "claude_code",
                    "client_surface": None,
                    "name": "Edit",
                    "event_type": "tool_call",
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cache_read_tokens": 0,
                    "cache_creation_tokens": 0,
                    "total_tokens": 0,
                    "cache_hit_ratio_pct": None,
                    "cost_usd": 0.0,
                    "duration_ms": 185,
                    "status_code": None,
                    "error_type": None,
                    "decision": "accept",
                    "success": True,
                    "total_count": 2,
                },
            ]
        ],
    )
    app.state.analytics_repo = AnalyticsRepository(pool)  # type: ignore[arg-type]
    app.state.default_org_id = uuid4()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        resp = await client.get(
            "/api/v1/users/dev001@acme.dev/events?days=30&kind=all&sort_by=occurred_at&sort_dir=desc&limit=50&offset=0"
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 2
        assert len(body["events"]) == 2
        assert body["events"][0]["kind"] == "api"
        assert body["events"][0]["cache_hit_ratio_pct"] == 88.0
        assert body["events"][1]["kind"] == "tool"
        assert body["events"][1]["decision"] == "accept"


@pytest.mark.asyncio
async def test_get_user_detail_weekly_active_hours_excludes_prior_utc_day_in_positive_timezone() -> None:
    # End date 2026-11-28 with days=7 -> weeks=8 -> weekly_since_day = 2026-10-04.
    # In Australia/Sydney (UTC+11), midnight 2026-10-04 is 2026-10-03 13:00Z,
    # so weekly_since_ts.date() is 2026-10-03. Active time on 2026-10-03 must NOT be counted.
    now = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
    pool = _FakePool(
        fetchrow_results=[
            {
                "user_identifier": "dev001@acme.dev",
                "display_name": "Engineer 001",
                "team_name": "Platform",
                "is_licensed": True,
                "monthly_seat_cost": 30.0,
                "first_seen_at": now,
                "last_seen_at": now,
                "is_dormant": False,
            },
            {
                "total_cost_usd": 10.0,
                "total_requests": 10,
                "errors": 0,
                "input_tokens": 100,
                "output_tokens": 50,
                "cache_read_tokens": 0,
                "cache_creation_tokens": 0,
                "active_time_seconds": 3600.0,
                "tool_calls": 0,
                "estimated_savings_usd": 0.0,
            },
            {
                "total_cost_usd": 0.0,
                "total_requests": 0,
                "input_tokens": 0,
                "cache_read_tokens": 0,
                "cache_creation_tokens": 0,
                "active_time_seconds": 0.0,
            },
            {"curr_sessions": 1, "prev_sessions": 0, "avg_latency_ms": 100.0},
        ],
        fetch_results=[
            # time_rows: 10h on 2026-10-03 (before weekly_since_day), 1h on 2026-10-04
            [
                {"day": date(2026, 10, 3), "measured": 36_000.0, "estimated": 0.0},
                {"day": date(2026, 10, 4), "measured": 3_600.0, "estimated": 0.0},
            ],
            [],
            # weekly_rows: week starting Monday 2026-09-28 covers 2026-09-28..2026-10-04
            [
                {
                    "week_start": date(2026, 9, 28),
                    "sessions": 1,
                    "requests": 5,
                    "errors": 0,
                    "cost_usd": 5.0,
                    "active_seconds": 3_600.0,
                }
            ],
            [],
            [],
            [],
            [],
        ],
    )
    repo = AnalyticsRepository(pool)  # type: ignore[arg-type]
    detail = await repo.get_user_detail(
        uuid4(),
        "dev001@acme.dev",
        days=7,
        end_date=date(2026, 11, 28),
        timezone="Australia/Sydney",
    )
    assert detail is not None
    assert detail["weekly"][0]["week_start"] == "2026-09-28"
    assert detail["weekly"][0]["active_hours"] == 1.0
