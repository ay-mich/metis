from __future__ import annotations

import json
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
import pytest

from metis.analytics.repository import AnalyticsRepository
from metis.ingest.otlp import parse_otlp_logs, parse_otlp_metrics
from metis.main import app
from metis.models import ActivityMetric, ToolEvent


class _RecordingConn:
    def __init__(self, fetchrow_results: list | None = None, fetch_results: list | None = None) -> None:
        self.queries: list[tuple[str, tuple]] = []
        self._fetchrow_iter = iter(fetchrow_results or [])
        self._fetch_iter = iter(fetch_results or [])

    async def fetchrow(self, query: str, *args):
        self.queries.append((query, args))
        return next(self._fetchrow_iter)

    async def fetch(self, query: str, *args):
        self.queries.append((query, args))
        return next(self._fetch_iter)


class _RecordingPool:
    def __init__(self, conn: _RecordingConn) -> None:
        self.conn = conn

    @asynccontextmanager
    async def acquire(self, timeout: float | None = None):
        yield self.conn


def test_parse_otlp_logs_sets_agent_type_on_tool_events() -> None:
    payload = {
        "resourceLogs": [
            {
                "resource": {
                    "attributes": [{"key": "service.name", "value": {"stringValue": "opencode"}}]
                },
                "scopeLogs": [
                    {
                        "logRecords": [
                            {
                                "attributes": [
                                    {"key": "event.name", "value": {"stringValue": "agy.tool_call"}},
                                    {"key": "user.email", "value": {"stringValue": "dev@acme.dev"}},
                                    {"key": "function_name", "value": {"stringValue": "read_file"}},
                                ]
                            },
                            {
                                "attributes": [
                                    {"key": "event.name", "value": {"stringValue": "opencode.tool_call"}},
                                    {"key": "user.email", "value": {"stringValue": "dev@acme.dev"}},
                                    {"key": "tool_name", "value": {"stringValue": "bash"}},
                                ]
                            },
                        ]
                    }
                ],
            }
        ]
    }
    items = parse_otlp_logs(json.dumps(payload).encode("utf-8"), "application/json", uuid4())
    tool_events = [i for i in items if isinstance(i, ToolEvent)]
    assert len(tool_events) == 2
    assert tool_events[0].agent_type == "gemini_cli"
    assert tool_events[1].agent_type == "opencode"


def test_parse_otlp_metrics_sets_agent_type() -> None:
    payload = {
        "resourceMetrics": [
            {
                "resource": {"attributes": []},
                "scopeMetrics": [
                    {
                        "metrics": [
                            {
                                "name": "gemini_cli.session.count",
                                "sum": {
                                    "aggregationTemporality": 1,
                                    "dataPoints": [
                                        {
                                            "asInt": "1",
                                            "attributes": [
                                                {"key": "user.email", "value": {"stringValue": "dev@acme.dev"}}
                                            ],
                                        }
                                    ]
                                },
                            },
                            {
                                "name": "opencode.active_time.total",
                                "sum": {
                                    "aggregationTemporality": 1,
                                    "dataPoints": [
                                        {
                                            "asDouble": 120.0,
                                            "attributes": [
                                                {"key": "user.email", "value": {"stringValue": "dev@acme.dev"}}
                                            ],
                                        }
                                    ]
                                },
                            },
                        ]
                    }
                ],
            }
        ]
    }
    items = parse_otlp_metrics(json.dumps(payload).encode("utf-8"), "application/json", uuid4())
    metrics = [i for i in items if isinstance(i, ActivityMetric)]
    assert len(metrics) == 2
    assert metrics[0].agent_type == "gemini_cli"
    assert metrics[1].agent_type == "opencode"


@pytest.mark.asyncio
async def test_spend_and_tokens_filters_by_team_and_agent() -> None:
    conn = _RecordingConn(
        fetchrow_results=[
            {
                "totals": json.dumps({"cost_usd": 42.5, "requests": 10, "input_tokens": 1000,
                                      "output_tokens": 500, "cache_read_tokens": 2000, "cache_creation_tokens": 300}),
                "daily": "[]", "by_model": "[]", "by_team": "[]", "by_user": "[]",
            }
        ],
    )
    repo = AnalyticsRepository(_RecordingPool(conn))  # type: ignore[arg-type]
    org_id = uuid4()

    res = await repo.get_spend_and_tokens(org_id, days=30, team="Platform", agent="opencode")
    assert res["summary"]["total_cost_usd"] == 42.5
    assert len(conn.queries) == 1
    for sql, args in conn.queries:
        assert "agent_type = $4" in sql
        assert args[2] == "Platform"
        assert args[3] == "opencode"


@pytest.mark.asyncio
async def test_seat_utilization_uses_agent_seen_cte_when_filtered() -> None:
    conn = _RecordingConn(fetch_results=[[]])
    repo = AnalyticsRepository(_RecordingPool(conn))  # type: ignore[arg-type]
    await repo.get_seat_utilization(uuid4(), days=30, dormant_days=14, agent="gemini_cli")

    assert len(conn.queries) == 1
    sql, args = conn.queries[0]
    assert "agent_seen AS" in sql
    assert "AND agent_type = $4" in sql
    assert args[3] == "gemini_cli"


@pytest.mark.asyncio
async def test_analytics_endpoints_forward_agent_query_param() -> None:
    captured: dict[str, str | None] = {}

    class _StubRepo:
        async def get_app_settings(self, org_id):
            return {"settings": {"timezone": "UTC"}}

        async def get_seat_utilization(self, org_id, *, days, dormant_days, team, agent, **_):
            captured["seats"] = agent
            return {"summary": {}, "seats": []}

        async def get_spend_and_tokens(self, org_id, *, days, team, agent, **_):
            captured["spend"] = agent
            return {"summary": {}, "daily": [], "by_model": [], "by_team": [], "top_users": []}

        async def get_cache_efficiency(self, org_id, *, days, team, agent, **_):
            captured["cache"] = agent
            return {"summary": {}, "daily": [], "by_user": []}

        async def get_weekly_adoption(self, org_id, *, weeks, team, agent, **_):
            captured["adoption"] = agent
            return {"weekly": [], "surfaces": [], "top_tools": [], "errors": []}

        async def get_user_detail(self, org_id, *, user_identifier, days, dormant_days, agent, **_):
            captured["user"] = agent
            return {"profile": {"user_identifier": user_identifier}}

    app.state.analytics_repo = _StubRepo()
    app.state.default_org_id = uuid4()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        for path in (
            "/api/v1/seats?agent=gemini_cli",
            "/api/v1/spend?agent=opencode",
            "/api/v1/cache?agent=gemini_cli",
            "/api/v1/adoption?agent=opencode",
            "/api/v1/users/dev@acme.dev?agent=gemini_cli",
        ):
            resp = await client.get(path)
            assert resp.status_code == 200

    assert captured == {
        "seats": "gemini_cli",
        "spend": "opencode",
        "cache": "gemini_cli",
        "adoption": "opencode",
        "user": "gemini_cli",
    }


@pytest.mark.asyncio
async def test_multi_select_agents_teams_and_custom_date_range() -> None:
    from datetime import date

    conn = _RecordingConn(
        fetchrow_results=[
            {
                "totals": json.dumps({"cost_usd": 88.0, "requests": 25, "input_tokens": 5000,
                                      "output_tokens": 2000, "cache_read_tokens": 10000, "cache_creation_tokens": 1000}),
                "daily": "[]", "by_model": "[]", "by_team": "[]", "by_user": "[]",
            }
        ],
    )
    repo = AnalyticsRepository(_RecordingPool(conn))  # type: ignore[arg-type]

    res = await repo.get_spend_and_tokens(
        uuid4(),
        days=30,
        team="Platform,Mobile",
        agent="gemini_cli,opencode",
        start_date=date(2026, 11, 1),
        end_date=date(2026, 11, 15),
    )
    assert res["summary"]["total_cost_usd"] == 88.0
    assert len(conn.queries) == 1
    for sql, args in conn.queries:
        assert "ANY($3::text[])" in sql
        assert "ANY($4::text[])" in sql
        assert "d.day <= $5" in sql
        assert args[1] == date(2026, 11, 1)
        assert args[2] == ["Platform", "Mobile"]
        assert args[3] == ["gemini_cli", "opencode"]
        assert args[4] == date(2026, 11, 15)
