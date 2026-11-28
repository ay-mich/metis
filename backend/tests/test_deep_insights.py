from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import uuid4

from metis.analytics.repository import AnalyticsRepository
from metis.ingest.otlp import parse_otlp_logs, parse_otlp_traces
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
            # 3. total_tools_row
            {"total_tool_calls": 100},
            # 4. mcp_rows
            [
                {
                    "server_name": "github",
                    "calls": 30,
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
                "avg_cost_usd": 0.1234,
                "avg_tokens": 25000.0,
                "avg_duration_min": 8.4,
            },
            # 6. sess_bucket_rows
            [{"bucket": "6-15 turns", "sort_order": 3, "sessions": 12, "avg_cost_usd": 0.15}],
            # 7. heatmap_rows
            [{"dow": 2, "hour": 14, "requests": 42, "active_users": 8}],
            # 8. cohort_rows
            [
                {"team_name": "Platform", "active_days": 12, "requests": 80, "cost_usd": 12.5},
                {"team_name": "Platform", "active_days": 4, "requests": 15, "cost_usd": 2.0},
                {"team_name": "Core", "active_days": 1, "requests": 3, "cost_usd": 0.5},
                {"team_name": "Core", "active_days": 0, "requests": 0, "cost_usd": 0.0},
            ],
            # 9. reasoning_rows
            [
                {
                    "model": "claude-opus-4-6",
                    "agent_type": "claude_code",
                    "reasoning_tokens": 6000,
                    "output_tokens": 12000,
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
                    "short_cost_usd": 100.0,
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
        ]
    )
    repo = AnalyticsRepository(_FakePool(conn))  # type: ignore[arg-type]

    result = await repo.get_deep_insights(org_id, days=30, team="Platform,Core", agent="claude_code")

    assert result["productivity"]["summary"]["net_loc"] == 330
    assert result["productivity"]["summary"]["loc_per_commit"] == 90.0
    assert result["mcp"]["summary"]["mcp_share_pct"] == 30.0
    assert result["mcp"]["servers"][0]["server_name"] == "github"
    assert result["mcp"]["servers"][0]["accept_rate_pct"] == 90.0
    assert result["session_depth"]["summary"]["median_turns"] == 6.0
    assert result["heatmap"]["peak_dow"] == 2
    assert result["heatmap"]["peak_hour"] == 14
    cohorts = {c["tier"]: c["users"] for c in result["cohorts"]["summary"]}
    assert cohorts == {"power": 1, "regular": 1, "casual": 1, "dormant": 1}
    assert result["reasoning"]["summary"]["reasoning_share_pct"] == 50.0
    assert result["reasoning"]["by_model"][0]["reasoning_tokens"] == 6000
    assert result["client_versions"][0]["client_version"] == "1.0.50"
    assert result["latency_reliability"]["summary"]["p95_ms"] == 3890.0
    assert result["latency_reliability"]["summary"]["rate_limit_errors"] == 1
    assert result["latency_reliability"]["summary"]["error_rate_pct"] == 2.0
    assert result["right_sizing"]["summary"]["frontier_short_sessions"] == 8
    assert result["right_sizing"]["summary"]["estimated_monthly_savings_usd"] == 70.0
    assert result["tool_hotspots"][0]["tool_name"] == "Bash"
    assert result["tool_hotspots"][0]["failure_rate_pct"] == 10.0
    assert result["tool_hotspots"][0]["reject_rate_pct"] == 20.0
    assert result["tool_hotspots"][0]["p95_duration_ms"] == 2100.0


async def test_get_deep_insights_handles_empty_dataset() -> None:
    org_id = uuid4()
    conn = _FakeConn(
        [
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
            [],
            [],
            [],
            [],
            [],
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
    assert result["right_sizing"]["summary"]["estimated_monthly_savings_usd"] == 0.0
    assert result["tool_hotspots"] == []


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
