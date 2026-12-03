from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import uuid4

from metis.analytics.repository import AnalyticsRepository


class _FakeConn:
    def __init__(self, responses: list[object]) -> None:
        self._responses = list(responses)
        self.queries: list[tuple[str, tuple]] = []

    async def execute(self, sql: str, *args):
        return "SET"

    async def fetch(self, sql: str, *args):
        self.queries.append((sql, args))
        return self._responses.pop(0)

    async def fetchrow(self, sql: str, *args):
        self.queries.append((sql, args))
        return self._responses.pop(0)

    def transaction(self):
        class _Tx:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

        return _Tx()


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


async def test_get_tool_detail_populated_and_empty() -> None:
    org_id = uuid4()
    conn = _FakeConn(
        [
            {
                "calls": 40,
                "unique_users": 5,
                "accepted": 36,
                "rejected": 4,
                "succeeded": 38,
                "failed": 2,
                "avg_duration_ms": 210.4,
                "p95_duration_ms": 840.2,
            },
            [
                {
                    "day": date(2026, 11, 29),
                    "calls": 20,
                    "accepted": 18,
                    "rejected": 2,
                    "failed": 1,
                    "avg_duration_ms": 200.0,
                }
            ],
            [
                {
                    "user_identifier": "dev@acme.dev",
                    "display_name": "Dev One",
                    "team_name": "Platform",
                    "calls": 25,
                    "accepted": 23,
                    "rejected": 2,
                    "succeeded": 24,
                    "failed": 1,
                    "avg_duration_ms": 195.0,
                }
            ],
            [
                {
                    "agent_type": "claude_code",
                    "team_name": "Platform",
                    "calls": 40,
                    "unique_users": 5,
                    "accepted": 36,
                    "rejected": 4,
                    "failed": 2,
                    "avg_duration_ms": 210.4,
                }
            ],
        ]
    )
    repo = AnalyticsRepository(_FakePool(conn))  # type: ignore[arg-type]

    res = await repo.get_tool_detail(org_id, "Bash", days=30, team="Platform")
    assert res["tool_name"] == "Bash"
    assert res["summary"]["calls"] == 40
    assert res["summary"]["accept_rate_pct"] == 90.0
    assert res["summary"]["success_rate_pct"] == 95.0
    assert res["summary"]["p95_duration_ms"] == 840.0
    assert res["daily"][0]["accept_rate_pct"] == 90.0
    assert res["by_user"][0]["user_identifier"] == "dev@acme.dev"

    # Empty dataset handles zero denominators cleanly
    empty_conn = _FakeConn([None, [], [], []])
    empty_repo = AnalyticsRepository(_FakePool(empty_conn))  # type: ignore[arg-type]
    empty = await empty_repo.get_tool_detail(org_id, "MissingTool", days=14)
    assert empty["summary"]["calls"] == 0
    assert empty["summary"]["accept_rate_pct"] is None
    assert empty["summary"]["success_rate_pct"] is None


async def test_get_model_detail_populated_and_empty() -> None:
    org_id = uuid4()
    conn = _FakeConn(
        [
            {
                "requests": 90,
                "errors": 10,
                "rate_limit_errors": 4,
                "unique_users": 8,
                "cost_usd": 42.5,
                "priced_requests": 90,
                "input_tokens": 20000,
                "output_tokens": 10000,
                "cache_read_tokens": 60000,
                "cache_creation_tokens": 20000,
                "reasoning_tokens": 3000,
                "p50_ms": 950.0,
                "p95_ms": 3200.0,
                "p99_ms": 4800.0,
            },
            [
                {
                    "day": date(2026, 11, 29),
                    "requests": 45,
                    "errors": 5,
                    "cost_usd": 21.25,
                    "input_tokens": 10000,
                    "output_tokens": 5000,
                    "cache_read_tokens": 30000,
                    "cache_creation_tokens": 10000,
                    "reasoning_tokens": 1500,
                    "p50_ms": 900.0,
                    "p95_ms": 3100.0,
                }
            ],
            [
                {
                    "user_identifier": "dev@acme.dev",
                    "display_name": "Dev One",
                    "team_name": "Core",
                    "requests": 50,
                    "errors": 2,
                    "cost_usd": 25.0,
                    "priced_requests": 50,
                    "total_tokens": 60000,
                    "reasoning_tokens": 1500,
                }
            ],
            [
                {"error_type": "rate_limit", "agent_type": "claude_code", "count": 4},
            ],
        ]
    )
    repo = AnalyticsRepository(_FakePool(conn))  # type: ignore[arg-type]

    res = await repo.get_model_detail(org_id, "claude-opus-4-6", days=30)
    assert res["model"] == "claude-opus-4-6"
    assert res["summary"]["error_rate_pct"] == 10.0
    assert res["summary"]["cache_hit_ratio_pct"] == 60.0
    assert res["summary"]["reasoning_share_pct"] == 30.0
    assert res["summary"]["p95_ms"] == 3200.0
    assert res["errors_by_type"][0]["error_type"] == "rate_limit"

    empty_conn = _FakeConn([None, [], [], []])
    empty_repo = AnalyticsRepository(_FakePool(empty_conn))  # type: ignore[arg-type]
    empty = await empty_repo.get_model_detail(org_id, "unknown-model", days=7)
    assert empty["summary"]["requests"] == 0
    assert empty["summary"]["error_rate_pct"] == 0.0
    assert empty["summary"]["cache_hit_ratio_pct"] == 0.0


async def test_get_client_version_detail_populated_and_empty() -> None:
    org_id = uuid4()
    now = datetime(2026, 11, 30, 5, 0, tzinfo=UTC)
    conn = _FakeConn(
        [
            {
                "active_users": 6,
                "requests": 190,
                "errors": 10,
                "rate_limit_errors": 2,
                "avg_ms": 1150.0,
                "p95_ms": 2900.0,
                "last_seen_at": now,
            },
            [
                {
                    "day": date(2026, 11, 29),
                    "active_users": 4,
                    "requests": 95,
                    "errors": 5,
                    "avg_ms": 1100.0,
                }
            ],
            [
                {
                    "user_identifier": "dev@acme.dev",
                    "display_name": "Dev One",
                    "team_name": "Platform",
                    "client_surface": "cli",
                    "requests": 100,
                    "errors": 4,
                    "last_seen_at": now,
                }
            ],
        ]
    )
    repo = AnalyticsRepository(_FakePool(conn))  # type: ignore[arg-type]

    res = await repo.get_client_version_detail(org_id, "claude_code", "1.0.50", days=30)
    assert res["agent_type"] == "claude_code"
    assert res["client_version"] == "1.0.50"
    assert res["summary"]["active_users"] == 6
    assert res["summary"]["error_rate_pct"] == 5.0
    assert res["daily"][0]["error_rate_pct"] == 5.0
    assert res["by_user"][0]["client_surface"] == "cli"

    empty_conn = _FakeConn([None, [], []])
    empty_repo = AnalyticsRepository(_FakePool(empty_conn))  # type: ignore[arg-type]
    empty = await empty_repo.get_client_version_detail(org_id, "claude_code", "0.0.1", days=7)
    assert empty["summary"]["active_users"] == 0
    assert empty["summary"]["error_rate_pct"] == 0.0


async def test_drilldowns_coalesce_seat_and_event_team_name() -> None:
    org_id = uuid4()
    expected_expr = "COALESCE(NULLIF(s.team_name, ''), NULLIF(e.team_name, ''), 'Unassigned')"

    tool_conn = _FakeConn([None, [], [], []])
    await AnalyticsRepository(_FakePool(tool_conn)).get_tool_detail(org_id, "Bash", days=30, team="Core")  # type: ignore[arg-type]
    assert len(tool_conn.queries) == 4
    for sql, _ in tool_conn.queries:
        assert f"AND {expected_expr} =" in sql
    assert f"GROUP BY e.user_identifier, s.display_name, {expected_expr}" in tool_conn.queries[2][0]
    assert f"GROUP BY e.agent_type, {expected_expr}" in tool_conn.queries[3][0]

    model_conn = _FakeConn([None, [], [], []])
    await AnalyticsRepository(_FakePool(model_conn)).get_model_detail(org_id, "claude-opus-4-6", days=30, team="Core")  # type: ignore[arg-type]
    assert len(model_conn.queries) == 4
    for sql, _ in model_conn.queries:
        assert f"AND {expected_expr} =" in sql
    assert f"GROUP BY e.user_identifier, s.display_name, {expected_expr}" in model_conn.queries[2][0]

    ver_conn = _FakeConn([None, [], []])
    await AnalyticsRepository(_FakePool(ver_conn)).get_client_version_detail(org_id, "claude_code", "1.0.50", days=30, team="Core")  # type: ignore[arg-type]
    assert len(ver_conn.queries) == 3
    for sql, _ in ver_conn.queries:
        assert f"AND {expected_expr} =" in sql
    assert f"GROUP BY e.user_identifier, s.display_name, {expected_expr}" in ver_conn.queries[2][0]
