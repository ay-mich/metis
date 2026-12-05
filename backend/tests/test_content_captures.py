from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from starlette.requests import Request

from metis.analytics.content_analysis import (
    classify_prompt_intent,
    detect_sensitive_patterns,
    has_code_context,
    normalize_prompt_fingerprint,
    prompt_length_bucket,
)
from metis.analytics.insights import compute_content_capture_insights
from metis.analytics.repository import AnalyticsRepository
from metis.analytics.router import get_content_captures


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


def test_classify_prompt_intent_rules() -> None:
    assert classify_prompt_intent(None) == "other"
    assert classify_prompt_intent("   ") == "other"
    assert classify_prompt_intent("Fix this TypeError exception in router.py") == "debugging"
    assert classify_prompt_intent("Write pytest unit tests with mock coverage") == "testing"
    assert classify_prompt_intent("Refactor and simplify the repository helper") == "refactoring"
    assert classify_prompt_intent("Review our pull request architecture and diff") == "review_plan"
    assert classify_prompt_intent("Explain how OTLP batching works") == "explanation"
    assert classify_prompt_intent("Implement a new FastAPI endpoint for exports") == "generation"
    assert classify_prompt_intent("hello there") == "other"


def test_code_context_and_length_buckets_and_fingerprint() -> None:
    assert has_code_context("plain question about workflows") is False
    assert has_code_context("Look at this:\n```python\ndef foo():\n  return 1\n```") is True
    assert has_code_context("def my_helper(x):\n    return x + 1") is True

    assert prompt_length_bucket(0) == "short"
    assert prompt_length_bucket(199) == "short"
    assert prompt_length_bucket(200) == "medium"
    assert prompt_length_bucket(999) == "medium"
    assert prompt_length_bucket(1000) == "long"
    assert prompt_length_bucket(3999) == "long"
    assert prompt_length_bucket(4000) == "very_long"

    assert normalize_prompt_fingerprint("short") is None
    fp1 = normalize_prompt_fingerprint("  Fix the failing   pytest build in backend ")
    fp2 = normalize_prompt_fingerprint("fix the failing pytest build in backend")
    assert fp1 is not None
    assert fp1 == fp2


def test_detect_sensitive_patterns_is_boolean_only() -> None:
    fake_openai = "sk-AbCdEfGhIjKlMnOpQrStUvWxYz123456"
    fake_github = "ghp_0123456789abcdefghijklmnopqrstuvwxyz"
    assert detect_sensitive_patterns(None) is False
    assert detect_sensitive_patterns("Normal debugging prompt") is False
    assert detect_sensitive_patterns(f"Use key {fake_openai}") is True
    assert detect_sensitive_patterns(f"token={fake_github}") is True


def test_compute_content_capture_insights_empty_and_populated() -> None:
    empty = compute_content_capture_insights({"summary": {"total_captures": 0}}, 14)
    assert empty["highlights"] == []
    assert empty["metrics"]["dominant_intent"] is None

    populated = compute_content_capture_insights(
        {
            "summary": {
                "total_captures": 12,
                "unique_sessions": 4,
                "prompt_count": 10,
                "avg_prompt_chars": 850,
                "median_prompt_chars": 400,
                "p95_prompt_chars": 2400,
                "duplicate_prompt_count": 2,
                "duplicate_prompt_rate_pct": 20.0,
                "prompts_with_code_count": 6,
                "prompts_with_code_pct": 60.0,
                "sensitive_pattern_count": 1,
            },
            "by_intent": [
                {
                    "intent": "debugging",
                    "label": "Debugging & Errors",
                    "captures": 6,
                    "share_pct": 60.0,
                    "avg_prompt_chars": 920,
                    "avg_session_cost_usd": 0.45,
                }
            ],
            "by_length_bucket": [
                {
                    "bucket": "short",
                    "captures": 4,
                    "avg_session_tokens": 5000,
                    "avg_session_cost_usd": 0.08,
                },
                {
                    "bucket": "long",
                    "captures": 4,
                    "avg_session_tokens": 15000,
                    "avg_session_cost_usd": 0.32,
                },
            ],
        },
        14,
    )
    ids = {card["id"] for card in populated["highlights"]}
    assert {
        "capture_sensitive_hygiene",
        "capture_dominant_intent",
        "capture_retry_friction",
        "capture_length_efficiency",
        "capture_code_context",
    }.issubset(ids)
    hygiene = next(c for c in populated["highlights"] if c["id"] == "capture_sensitive_hygiene")
    assert hygiene["severity"] == "warning"
    assert "sk-" not in hygiene["detail"]


async def test_repository_get_content_captures_populated_and_empty() -> None:
    org_id = uuid4()
    now = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
    conn = _FakeConn(
        [
            {"privacy_mode": "full_capture", "content_retention_days": 21},
            {
                "total_captures": 3,
                "unique_sessions": 2,
                "unique_users": 2,
                "total_bytes": 420,
                "prompt_count": 3,
                "avg_prompt_chars": 60.0,
                "median_prompt_chars": 55.0,
                "p95_prompt_chars": 90.0,
            },
            [{"capture_type": "prompt", "captures": 3, "total_bytes": 420}],
            [
                {
                    "day": date(2026, 12, 2),
                    "captures": 3,
                    "unique_sessions": 2,
                    "avg_prompt_chars": 60.0,
                    "total_bytes": 420,
                }
            ],
            [
                {
                    "agent_type": "codex",
                    "model": "gpt-5.3-codex",
                    "captures": 3,
                    "avg_prompt_chars": 60.0,
                    "total_bytes": 420,
                }
            ],
            [
                {
                    "session_id": "sess-1",
                    "user_identifier": "dev1@acme.dev",
                    "display_name": "Dev One",
                    "team_name": "Platform",
                    "agent_type": "codex",
                    "model": "gpt-5.3-codex",
                    "captures": 2,
                    "avg_prompt_chars": 55.0,
                    "total_bytes": 280,
                    "last_occurred_at": now,
                    "api_requests": 6,
                    "total_tokens": 12000,
                    "cost_usd": 0.42,
                    "avg_duration_ms": 950.0,
                },
            ],
            [
                {
                    "user_identifier": "dev1@acme.dev",
                    "display_name": "Dev One",
                    "team_name": "Platform",
                    "captures": 2,
                    "unique_sessions": 1,
                    "avg_prompt_chars": 55.0,
                    "total_bytes": 280,
                    "api_requests": 6,
                    "total_tokens": 12000,
                    "cost_usd": 0.42,
                }
            ],
            [
                {
                    "session_id": "sess-1",
                    "user_identifier": "dev1@acme.dev",
                    "prompt_chars": 55,
                    "prompt_sample": "Fix this TypeError exception in router.py please",
                },
                {
                    "session_id": "sess-1",
                    "user_identifier": "dev1@acme.dev",
                    "prompt_chars": 55,
                    "prompt_sample": "Fix this TypeError exception in router.py please",
                },
                {
                    "session_id": "sess-2",
                    "user_identifier": "dev2@acme.dev",
                    "prompt_chars": 260,
                    "prompt_sample": "Write pytest tests for\n```python\ndef add(a, b):\n  return a + b\n```",
                },
            ],
            [
                {
                    "id": 11,
                    "occurred_at": now,
                    "session_id": "sess-1",
                    "user_identifier": "dev1@acme.dev",
                    "display_name": "Dev One",
                    "team_name": "Platform",
                    "agent_type": "codex",
                    "model": "gpt-5.3-codex",
                    "tool_name": None,
                    "capture_type": "prompt",
                    "prompt_text": "Fix this TypeError exception in router.py please",
                    "response_text": "AKIA" + "A" * 16,
                    "tool_arguments": None,
                    "content_bytes": 48,
                }
            ],
        ]
    )

    repo = AnalyticsRepository(_FakePool(conn))  # type: ignore[arg-type]
    result = await repo.get_content_captures(
        org_id=org_id,
        days=14,
        provider="codex",
        team="Platform",
        search="TypeError",
        user_identifier="dev1@acme.dev",
        session_id="sess-1",
        limit=25,
    )

    assert result["privacy_mode"] == "full_capture"
    assert result["content_retention_days"] == 21
    assert result["total_count"] == 3
    assert result["summary"]["duplicate_prompt_count"] == 1
    assert result["summary"]["prompts_with_code_count"] == 1
    assert result["summary"]["correlated_cost_usd"] == 0.42
    assert result["captures"][0]["intent"] == "debugging"
    assert result["captures"][0]["response_text"] == "[REDACTED_CREDENTIAL]"
    assert result["captures"][0]["session_requests"] == 6
    assert result["insights"]["highlights"]
    assert all(q_args[0] == org_id for _sql, q_args in conn.queries)

    # Empty dataset edge case
    empty_conn = _FakeConn(
        [
            None,
            {
                "total_captures": 0,
                "unique_sessions": 0,
                "unique_users": 0,
                "total_bytes": 0,
                "prompt_count": 0,
                "avg_prompt_chars": 0.0,
                "median_prompt_chars": 0.0,
                "p95_prompt_chars": 0.0,
            },
            [],
            [],
            [],
            [],
            [],
            [],
            [],
        ]
    )
    empty_res = await AnalyticsRepository(_FakePool(empty_conn)).get_content_captures(org_id=org_id)  # type: ignore[arg-type]
    assert empty_res["privacy_mode"] == "privacy_first"
    assert empty_res["total_count"] == 0
    assert empty_res["captures"] == []
    assert empty_res["insights"]["highlights"] == []


async def test_content_capture_summary_skips_the_payload_query() -> None:
    org_id = uuid4()
    conn = _FakeConn(
        [
            {"privacy_mode": "full_capture", "content_retention_days": 21},
            {
                "total_captures": 1,
                "unique_sessions": 0,
                "unique_users": 1,
                "total_bytes": 45,
                "prompt_count": 0,
                "avg_prompt_chars": 0.0,
                "median_prompt_chars": 0.0,
                "p95_prompt_chars": 0.0,
            },
            [],  # Types
            [],  # Daily totals
            [],  # Models
            [],  # Sessions
            [],  # Developers
            [],  # Prompt samples
        ]
    )
    repo = AnalyticsRepository(_FakePool(conn))  # type: ignore[arg-type]
    result = await repo.get_content_captures(org_id, limit=0)

    assert result["captures"] == []
    assert result["total_count"] == 1
    assert result["insights"]["headline"]
    assert len(conn.queries) == 8
    assert all(q_args[0] == org_id for _sql, q_args in conn.queries)


async def test_router_get_content_captures_forwards_filters_and_org_scope() -> None:
    org_id = uuid4()
    mock_repo = SimpleNamespace(
        get_app_settings=AsyncMock(return_value={"settings": {"timezone": "UTC"}}),
        get_content_captures=AsyncMock(return_value={"privacy_mode": "full_capture", "total_count": 0, "captures": []}),
    )
    req = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/content-captures",
            "headers": [],
            "query_string": b"",
            "app": SimpleNamespace(
                state=SimpleNamespace(analytics_repo=mock_repo, default_org_id=org_id, demo_org_id=None)
            ),
        }
    )

    out = await get_content_captures(
        request=req,
        days=30,
        start_date=date(2026, 11, 1),
        end_date=date(2026, 11, 30),
        provider="codex,claude_code",
        team="Platform",
        capture_type="prompt",
        search="pytest",
        user_identifier="dev@acme.dev",
        session_id="sess-xyz",
        limit=50,
        offset=25,
    )
    assert out["total_count"] == 0
    mock_repo.get_content_captures.assert_awaited_once_with(
        org_id=org_id,
        days=30,
        start_date=date(2026, 11, 1),
        end_date=date(2026, 11, 30),
        timezone="UTC",
        provider="codex,claude_code",
        team="Platform",
        capture_type="prompt",
        search="pytest",
        user_identifier="dev@acme.dev",
        session_id="sess-xyz",
        limit=50,
        offset=25,
    )
