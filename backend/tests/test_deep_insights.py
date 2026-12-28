from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import uuid4

import httpx
import pytest

from metis.analytics.repository import AnalyticsRepository
from metis.ingest.otlp import parse_otlp_logs, parse_otlp_traces
from metis.main import app
from metis.models import ApiEvent


class _FakeConn:
    def __init__(self, responses: list[object]) -> None:
        self._responses = list(responses)
        self.queries: list[tuple[str, tuple]] = []

    async def fetch(self, sql: str, *args):
        self.queries.append((sql, args))
        return self._responses.pop(0)

    async def fetchrow(self, sql: str, *args):
        self.queries.append((sql, args))
        return self._responses.pop(0)


class _FakePool:
    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn

    def acquire(self):
        conn = self._conn

        class _Ctx:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *exc):
                return False

        return _Ctx()


async def test_get_deep_insights_aggregates_productivity_mcp_sessions_heatmap_cohorts() -> None:
    org_id = uuid4()
    conn = _FakeConn(
        [
            [],  # exporter metrics
            # 1. prod_daily_rows
            [
                {
                    "day": date(2026, 11, 27),
                    "loc_added": 450,
                    "loc_removed": 120,
                    "commits": 5,
                    "prs": 2,
                }
            ],
            # 2. prod_team_rows
            [
                {
                    "team_name": "Platform",
                    "loc_added": 450,
                    "loc_removed": 120,
                    "commits": 5,
                    "prs": 2,
                }
            ],
            [],  # tool activity fallback
            # 3. total_tools_row
            {"total_tool_calls": 100},
            # 4. mcp_rows
            [
                {
                    "server_name": "github",
                    "calls": 30,
                    "total_mcp_calls": 60,
                    "total_servers": 26,
                    "unique_users": 6,
                    "accepted": 27,
                    "rejected": 3,
                    "succeeded": 29,
                    "success_known": 30,
                    "avg_duration_ms": 240.5,
                }
            ],
            # 5. sess_summary_row
            {
                "total_sessions": 20,
                "avg_turns": 7.5,
                "median_turns": 6.0,
                "p90_turns": 14.0,
                "priced_sessions": 18,
                "avg_cost_usd": 0.1234,
                "avg_tokens": 25000.0,
                "avg_duration_min": 8.4,
            },
            # 6. sess_bucket_rows
            [
                {"bucket": "6-15 turns", "sort_order": 3, "sessions": 12, "priced_sessions": 12, "avg_cost_usd": 0.15},
                {"bucket": "16-30 turns", "sort_order": 4, "sessions": 2, "priced_sessions": 0, "avg_cost_usd": 0.0},
            ],
            # 7. heatmap_rows
            [{"dow": 2, "hour": 14, "requests": 42, "active_users": 8}],
            # 8. cohort_rows
            [
                {"team_name": "Platform", "active_days": 12, "requests": 80, "cost_usd": 12.5},
                {"team_name": "Platform", "active_days": 4, "requests": 15, "cost_usd": 2.0},
                {"team_name": "Core", "active_days": 1, "requests": 3, "cost_usd": 0.5},
                {"team_name": "Core", "active_days": 0, "requests": 0, "cost_usd": 0.0},
            ],
            None,  # first-use retention and adoption mix
            # 9. reasoning_rows
            [
                {
                    "model": "claude-opus-4-6",
                    "agent_type": "claude_code",
                    "reasoning_tokens": 6000,
                    "output_tokens": 12000,
                    "total_reasoning_tokens": 8000,
                    "total_output_tokens": 20000,
                    "requests": 10,
                    "reasoning_requests": 8,
                }
            ],
            # 10. version_rows
            [
                {
                    "agent_type": "claude_code",
                    "client_surface": "cli",
                    "client_version": "1.0.50",
                    "active_users": 14,
                    "requests": 120,
                    "last_seen_at": datetime(2026, 11, 28, 10, 0, tzinfo=UTC),
                }
            ],
            # 11. latency_summary_row
            {
                "requests": 98,
                "errors": 2,
                "rate_limit_errors": 1,
                "p50_ms": 1420.0,
                "p95_ms": 3890.0,
                "p99_ms": 4420.0,
            },
            # 12. latency_model_rows
            [
                {
                    "model": "claude-opus-4-6",
                    "agent_type": "claude_code",
                    "requests": 98,
                    "errors": 2,
                    "rate_limit_errors": 1,
                    "p50_ms": 1420.0,
                    "p95_ms": 3890.0,
                    "p99_ms": 4420.0,
                }
            ],
            # 13. right_sizing_rows
            [
                {
                    "model": "claude-opus-4-6",
                    "agent_type": "claude_code",
                    "total_sessions": 20,
                    "short_sessions": 8,
                    "priced_short_sessions": 6,
                    "short_cost_usd": 100.0,
                    "total_frontier_sessions": 25,
                    "total_short_sessions": 10,
                    "total_priced_short_sessions": 8,
                    "total_short_cost_usd": 120.0,
                    "total_comparable_short_sessions": 4,
                    "comparable_short_sessions": 4,
                    "savings": 12.0,
                    "total_savings": 12.0,
                }
            ],
            # 14. tool_hotspot_rows
            [
                {
                    "tool_name": "Bash",
                    "calls": 50,
                    "failure_count": 5,
                    "success_known": 50,
                    "reject_count": 10,
                    "decision_known": 50,
                    "avg_duration_ms": 620.0,
                    "p95_duration_ms": 2100.0,
                }
            ],
            [],  # coverage
            [],  # provider report imports
            [],  # delivery outcomes
        ]
    )
    repo = AnalyticsRepository(_FakePool(conn))  # type: ignore[arg-type]

    result = await repo.get_deep_insights(org_id, days=30, team="Platform,Core", agent="claude_code")

    assert result["productivity"]["summary"]["net_loc"] == 330
    assert result["productivity"]["summary"]["loc_per_commit"] == 90.0
    assert result["mcp"]["summary"]["mcp_share_pct"] == 60.0
    assert result["mcp"]["summary"]["unique_servers"] == 26
    assert result["mcp"]["servers"][0]["server_name"] == "github"
    assert result["mcp"]["servers"][0]["accept_rate_pct"] == 90.0
    assert result["session_depth"]["summary"]["median_turns"] == 6.0
    assert result["session_depth"]["summary"]["priced_sessions"] == 18
    assert result["session_depth"]["buckets"] == [
        {"bucket": "6-15 turns", "sessions": 12, "priced_sessions": 12, "avg_cost_usd": 0.15},
        {"bucket": "16-30 turns", "sessions": 2, "priced_sessions": 0, "avg_cost_usd": 0.0},
    ]
    assert result["heatmap"]["peak_dow"] == 2
    assert result["heatmap"]["peak_hour"] == 14
    cohorts = {c["tier"]: c["users"] for c in result["cohorts"]["summary"]}
    assert cohorts == {"power": 1, "regular": 1, "casual": 1, "dormant": 1}
    assert result["reasoning"]["summary"]["reasoning_share_pct"] == 40.0
    assert result["reasoning"]["by_model"][0]["reasoning_tokens"] == 6000
    assert result["client_versions"][0]["client_version"] == "1.0.50"
    assert result["latency_reliability"]["summary"]["p95_ms"] == 3890.0
    assert result["latency_reliability"]["summary"]["rate_limit_errors"] == 1
    assert result["latency_reliability"]["summary"]["error_rate_pct"] == 2.0
    assert result["right_sizing"]["summary"]["frontier_short_sessions"] == 10
    assert result["right_sizing"]["summary"]["priced_short_sessions"] == 8
    assert result["right_sizing"]["candidates"][0]["priced_short_sessions"] == 6
    assert result["right_sizing"]["summary"]["estimated_monthly_savings_usd"] == 12.0
    assert result["tool_hotspots"][0]["tool_name"] == "Bash"
    assert result["tool_hotspots"][0]["failure_rate_pct"] == 10.0
    assert result["tool_hotspots"][0]["reject_rate_pct"] == 20.0
    assert result["tool_hotspots"][0]["p95_duration_ms"] == 2100.0
    assert result["productivity_insights"]["highlights"]
    assert result["mcp_insights"]["highlights"]
    assert result["reliability_insights"]["highlights"]


async def test_get_deep_insights_handles_empty_dataset() -> None:
    org_id = uuid4()
    conn = _FakeConn(
        [
            [],
            [],
            [],
            [],
            {"total_tool_calls": 0},
            [],
            {
                "total_sessions": 0,
                "avg_turns": 0,
                "median_turns": 0,
                "p90_turns": 0,
                "avg_cost_usd": 0,
                "avg_tokens": 0,
                "avg_duration_min": 0,
            },
            [],  # session buckets
            [],  # heatmap
            [],  # maturity cohorts
            None,  # first-use retention and adoption mix
            [],  # reasoning
            [],  # client versions
            {
                "requests": 0,
                "errors": 0,
                "rate_limit_errors": 0,
                "p50_ms": 0,
                "p95_ms": 0,
                "p99_ms": 0,
            },
            [],
            [],
            [],
            [],  # coverage
            [],  # provider report imports
            [],  # delivery outcomes
        ]
    )
    repo = AnalyticsRepository(_FakePool(conn))  # type: ignore[arg-type]

    result = await repo.get_deep_insights(org_id, days=14)
    assert result["productivity"]["summary"]["loc_added"] == 0
    assert result["mcp"]["summary"]["mcp_share_pct"] == 0.0
    assert result["session_depth"]["summary"]["total_sessions"] == 0
    assert result["heatmap"]["peak_dow"] is None
    assert result["cohorts"]["total_seats"] == 0
    assert result["reasoning"]["summary"]["reasoning_share_pct"] == 0.0
    assert result["client_versions"] == []
    assert result["latency_reliability"]["summary"]["p95_ms"] == 0.0
    assert result["right_sizing"]["summary"]["estimated_monthly_savings_usd"] is None
    assert result["tool_hotspots"] == []


@pytest.mark.parametrize(
    ("section", "fields", "responses"),
    [
        ("spend", {"reasoning", "right_sizing", "exporter_tokens", "exporter_cost", "imported_billing"}, [[], [], [], []]),
        ("adoption", {"cohorts", "heatmap", "adoption_retention", "adoption_mix", "imported_adoption"}, [[], [], None, []]),
        ("productivity", {"productivity", "session_depth", "exporter_productivity", "delivery_outcomes",
                          "productivity_insights"},
         [[], [], [], [], None, [], []]),
        ("mcp", {"mcp", "tool_hotspots", "exporter_mcp", "exporter_mcp_latency", "mcp_insights"}, [[], None, [], []]),
        ("reliability", {"client_versions", "latency_reliability", "exporter_latency", "exporter_reliability_activity",
                         "telemetry_coverage", "reliability_insights"}, [[], [], None, [], []]),
    ],
)
async def test_deep_insights_runs_only_section_queries(section, fields, responses) -> None:
    conn = _FakeConn(responses)
    repo = AnalyticsRepository(_FakePool(conn))  # type: ignore[arg-type]
    org_id = uuid4()
    start = date(2026, 11, 1)
    end = date(2026, 11, 7)
    result = await repo.get_deep_insights(
        org_id,
        section=section,
        team="Platform,Core",
        agent="claude_code,codex",
        start_date=start,
        end_date=end,
    )

    assert result.keys() == fields | {"days"}
    assert result["days"] == 7
    assert len(conn.queries) == len(responses)
    for query, args in conn.queries:
        assert args[0] == org_id
        assert "$1" in query
        if "WITH points AS NOT MATERIALIZED" in query:
            assert "ANY($5::text[])" in query and "ANY($6::text[])" in query
            assert args[4:] == (["Platform", "Core"], ["claude_code", "codex"])
            assert args[1:3] == (datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 11, 8, tzinfo=UTC))
            continue
        if "FROM provider_report_values" in query:
            assert args[1:3] == (start, end)
            assert args[4:] == (["Platform", "Core"], ["claude_code", "codex"])
            continue
        if "FROM delivery_report_events" in query:
            assert args[1:3] == (datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 11, 8, tzinfo=UTC))
            assert args[3:] == (["Platform", "Core"], ["claude_code", "codex"])
            continue
        assert "ANY($3::text[])" in query
        assert "ANY($4::text[])" in query
        assert args[2:4] == (["Platform", "Core"], ["claude_code", "codex"])
        if "WITH user_activity" in query or "first_uses AS" in query or "WITH developer_usage" in query:
            assert (args[1], args[4]) == (start, end)
        else:
            assert args[1] == datetime(2026, 11, 1, tzinfo=UTC)
            assert args[4] == datetime(2026, 11, 8, tzinfo=UTC)
            assert "LEFT JOIN seats s USING (org_id, user_identifier)" in query


async def test_deep_insights_route_uses_demo_org_and_validates_section(monkeypatch) -> None:
    live_org, demo_org = uuid4(), uuid4()
    conn = _FakeConn([None, [], [], [], []])
    repo = AnalyticsRepository(_FakePool(conn))  # type: ignore[arg-type]
    monkeypatch.setattr(app.state, "analytics_repo", repo, raising=False)
    monkeypatch.setattr(app.state, "default_org_id", live_org, raising=False)
    monkeypatch.setattr(app.state, "demo_org_id", demo_org, raising=False)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        invalid = await client.get("/api/v1/deep-insights?section=unknown")
        response = await client.get(
            "/api/v1/deep-insights?section=spend&days=14",
            headers={"X-Metis-Workspace": "demo"},
        )

    assert invalid.status_code == 422
    assert response.status_code == 200
    assert response.json().keys() == {"days", "reasoning", "right_sizing", "exporter_tokens", "exporter_cost", "imported_billing"}
    assert response.json()["days"] == 14
    assert [args[0] for _, args in conn.queries] == [demo_org] * 5


@pytest.mark.parametrize(("params", "lookback"), [("days=14&weeks=8", 14), ("weeks=8", 56)])
async def test_adoption_route_honors_relative_days_and_legacy_weeks(monkeypatch, params, lookback):
    class _FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 28, 10, tzinfo=tz)

    monkeypatch.setattr("metis.analytics.repository.datetime", _FixedDateTime)
    conn = _FakeConn([None, [], [], [], [], []])
    org_id = uuid4()
    monkeypatch.setattr(app.state, "default_org_id", org_id, raising=False)
    monkeypatch.setattr(app.state, "analytics_repo", AnalyticsRepository(_FakePool(conn)), raising=False)  # type: ignore[arg-type]

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        response = await client.get(f"/api/v1/adoption?{params}&team=Core&agent=codex")

    assert response.status_code == 200
    expected_date = date(2026, 11, 15) if lookback == 14 else date(2026, 10, 4)
    assert conn.queries[1][1] == (
        org_id, datetime.combine(expected_date, datetime.min.time(), UTC),
        datetime(2026, 11, 29, tzinfo=UTC), "Core", "codex",
    )
    queries = conn.queries[2:]
    assert [args[:1] + args[2:4] for _, args in queries] == [(org_id, "Core", "codex")] * 4
    assert queries[0][1][4] == datetime(2026, 11, 29, tzinfo=UTC)
    assert queries[1][1][4] == date(2026, 11, 28)
    assert queries[0][1][1].date() == expected_date
    assert queries[1][1][1] == expected_date


def test_otlp_parsers_capture_reasoning_tokens_without_leaking_prompts() -> None:
    import json

    org_id = uuid4()
    log_payload = json.dumps(
        {
            "resourceLogs": [
                {
                    "resource": {
                        "attributes": [
                            {"key": "service.name", "value": {"stringValue": "claude-code"}},
                            {"key": "service.version", "value": {"stringValue": "1.0.50"}},
                        ]
                    },
                    "scopeLogs": [
                        {
                            "logRecords": [
                                {
                                    "timeUnixNano": "1764300000000000000",
                                    "attributes": [
                                        {"key": "event.name", "value": {"stringValue": "claude_code.api_request"}},
                                        {"key": "user.email", "value": {"stringValue": "dev@acme.dev"}},
                                        {"key": "model", "value": {"stringValue": "claude-opus-4-6"}},
                                        {"key": "input_tokens", "value": {"intValue": "1000"}},
                                        {"key": "output_tokens", "value": {"intValue": "900"}},
                                        {"key": "reasoning_tokens", "value": {"intValue": "450"}},
                                        {"key": "prompt", "value": {"stringValue": "SECRET_PROMPT"}},
                                    ],
                                }
                            ]
                        }
                    ],
                }
            ]
        }
    ).encode("utf-8")

    log_items = parse_otlp_logs(log_payload, "application/json", org_id)
    api_events = [i for i in log_items if isinstance(i, ApiEvent)]
    assert len(api_events) == 1
    assert api_events[0].reasoning_tokens == 450

    trace_payload = json.dumps(
        {
            "resourceSpans": [
                {
                    "resource": {
                        "attributes": [
                            {"key": "service.name", "value": {"stringValue": "openrouter"}},
                        ]
                    },
                    "scopeSpans": [
                        {
                            "spans": [
                                {
                                    "traceId": "0102030405060708090a0b0c0d0e0f10",
                                    "spanId": "0102030405060708",
                                    "startTimeUnixNano": "1764300000000000000",
                                    "endTimeUnixNano": "1764300002000000000",
                                    "attributes": [
                                        {"key": "gen_ai.request.model", "value": {"stringValue": "openai/o3"}},
                                        {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "500"}},
                                        {"key": "gen_ai.usage.output_tokens", "value": {"intValue": "800"}},
                                        {"key": "gen_ai.usage.reasoning_tokens", "value": {"intValue": "520"}},
                                        {"key": "gen_ai.prompt", "value": {"stringValue": "SECRET_TRACE"}},
                                    ],
                                }
                            ]
                        }
                    ],
                }
            ]
        }
    ).encode("utf-8")

    trace_items = parse_otlp_traces(trace_payload, "application/json", org_id)
    trace_events = [i for i in trace_items if isinstance(i, ApiEvent)]
    assert len(trace_events) == 1
    assert trace_events[0].reasoning_tokens == 520


async def test_productivity_by_team_always_joins_seats_and_coalesces_unassigned() -> None:
    conn = _FakeConn(
        [
            [],  # exporter metrics
            [],
            [{"team_name": None, "loc_added": 100, "loc_removed": 20, "commits": 1, "prs": 0}],
            [],
            None,
            [],
            [],  # delivery outcomes
        ]
    )
    repo = AnalyticsRepository(_FakePool(conn))  # type: ignore[arg-type]

    result = await repo.get_deep_insights(uuid4(), days=30, section="productivity")

    team_sql = conn.queries[2][0]
    assert "LEFT JOIN seats s USING (org_id, user_identifier)" in team_sql
    assert "COALESCE(NULLIF(s.team_name, ''), NULLIF(e.team_name, ''), 'Unassigned')" in team_sql
    assert result["productivity"]["by_team"][0]["team_name"] == "Unassigned"


async def test_disconnected_report_cancels_repository_work(monkeypatch) -> None:
    import asyncio

    started, cancelled = asyncio.Event(), asyncio.Event()
    messages = asyncio.Queue()
    responses = []

    class Repository:
        async def get_app_settings(self, _org_id):
            return {"settings": {"timezone": "UTC"}}

        async def get_deep_insights(self, _org_id, **_filters):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

    monkeypatch.setattr(app.state, "analytics_repo", Repository(), raising=False)
    monkeypatch.setattr(app.state, "default_org_id", uuid4(), raising=False)

    async def send(message):
        responses.append(message)

    path = "/api/v1/deep-insights"
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "method": "GET", "scheme": "http",
        "server": ("localhost", 80), "client": ("127.0.0.1", 19090),
        "path": path, "raw_path": path.encode(), "query_string": b"section=spend",
        "root_path": "", "headers": [(b"host", b"localhost")], "http_version": "1.1",
    }
    messages.put_nowait({"type": "http.request", "body": b"", "more_body": False})
    request = asyncio.create_task(app(scope, messages.get, send))
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        messages.put_nowait({"type": "http.disconnect"})
        await asyncio.wait_for(request, timeout=2)
        assert cancelled.is_set()
        assert responses[0]["status"] == 499
    finally:
        if not request.done():
            request.cancel()
            await asyncio.gather(request, return_exceptions=True)



@pytest.mark.parametrize("interval", ["day", "month"])
async def test_adoption_route_computes_insights_for_day_and_month_intervals(monkeypatch, interval: str) -> None:
    conn = _FakeConn([
        None,
        [],
        [
            {"period_start": date(2026, 10, 1), "wau": 10, "sessions": 30, "requests": 100, "errors": 0},
            {"period_start": date(2026, 10, 2) if interval == "day" else date(2026, 11, 1), "wau": 12, "sessions": 36, "requests": 120, "errors": 1},
        ],
        [{"client_surface": "cli", "users": 12, "requests": 220}],
        [],
        [],
    ])
    org_id = uuid4()
    monkeypatch.setattr(app.state, "default_org_id", org_id, raising=False)
    monkeypatch.setattr(app.state, "analytics_repo", AnalyticsRepository(_FakePool(conn)), raising=False)  # type: ignore[arg-type]

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        response = await client.get(f"/api/v1/adoption?interval={interval}&days=30")

    assert response.status_code == 200
    body = response.json()
    assert body["insights"]["metrics"]["interval"] == interval
    assert body["insights"]["highlights"]
    assert "periods" in body
