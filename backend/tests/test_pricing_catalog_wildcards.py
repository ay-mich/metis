from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from metis.analytics.repository import AnalyticsRepository
from metis.analytics.router import ModelPricingRequest
from metis.main import app
from metis.pricing import matching_rate, workspace_pattern_match_sql


class _RecordingConn:
    def __init__(
        self,
        fetchrow_results: list | None = None,
        fetch_results: list | None = None,
    ) -> None:
        self._fetchrow_iter = iter(fetchrow_results or [])
        self._fetch_iter = iter(fetch_results or [])
        self.executed: list[tuple[str, tuple]] = []
        self.fetch_calls: list[tuple[str, tuple]] = []

    @asynccontextmanager
    async def transaction(self):
        yield

    async def fetchrow(self, query: str, *args):
        return next(self._fetchrow_iter)

    async def fetch(self, query: str, *args):
        self.fetch_calls.append((query, args))
        return next(self._fetch_iter)

    async def execute(self, query: str, *args):
        self.executed.append((query, args))
        return "DELETE 1" if query.lstrip().startswith("DELETE") else "INSERT 0 1"


class _RecordingPool:
    def __init__(self, conn: _RecordingConn) -> None:
        self.conn = conn

    @asynccontextmanager
    async def acquire(self, timeout: float | None = None):
        yield self.conn


def test_matching_rate_supports_workspace_wildcards_after_exact_matches() -> None:
    sql_fragment = matching_rate("d.org_id", "d.agent_type", "d.model")
    assert workspace_pattern_match_sql("d.model") in sql_fragment
    assert "replace(lower(model_pattern), '_', '\\_')" in sql_fragment
    assert (
        "ORDER BY priority, (position('%' in model_pattern) > 0), "
        "length(replace(model_pattern, '%', '')) DESC, model_pattern"
    ) in sql_fragment


@pytest.mark.parametrize(
    "pattern",
    [
        "claude-sonnet-4-20250514",
        "claude-sonnet-4%",
        "%sonnet-4",
        "%sonnet%",
        "o3%",
        "gemini-3%pro%",
        "anthropic/%",
        "openai/gpt-5%",
    ],
)
def test_model_pricing_request_accepts_exact_and_safe_wildcards(pattern: str) -> None:
    req = ModelPricingRequest(
        agent_type="claude_code",
        model_pattern=pattern,
        input_per_1m=Decimal("3.0"),
        output_per_1m=Decimal("15.0"),
        cache_write_per_1m=Decimal("3.75"),
        cache_read_per_1m=Decimal("0.3"),
    )
    assert req.model_pattern == pattern


@pytest.mark.parametrize(
    "pattern",
    [
        "%",
        "%%",
        "a%",
        "%a",
        "-%",
        "._%",
        "a%%b",
        "claude%%",
        "a%b%c%",
        ".-foo%",
        "claude sonnet%",
    ],
)
def test_model_pricing_request_rejects_unsafe_or_broad_wildcards(pattern: str) -> None:
    with pytest.raises(ValidationError):
        ModelPricingRequest(
            agent_type="claude_code",
            model_pattern=pattern,
            input_per_1m=Decimal("3.0"),
            output_per_1m=Decimal("15.0"),
            cache_write_per_1m=Decimal("3.75"),
            cache_read_per_1m=Decimal("0.3"),
        )


def test_model_pricing_request_rejects_wildcards_in_replacement_model() -> None:
    with pytest.raises(ValidationError):
        ModelPricingRequest(
            agent_type="claude_code",
            model_pattern="claude-opus-4%",
            input_per_1m=Decimal("15.0"),
            output_per_1m=Decimal("75.0"),
            cache_write_per_1m=Decimal("18.75"),
            cache_read_per_1m=Decimal("1.5"),
            replacement_model="claude-sonnet-4%",
        )


@pytest.mark.asyncio
async def test_pricing_endpoint_returns_catalog_and_audits_wildcard_crud(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org, demo = uuid4(), uuid4()
    updated_at = datetime(2026, 12, 28, 0, 0, tzinfo=UTC)
    saved_rule = {
        "agent_type": "claude_code",
        "model_pattern": "claude-sonnet-4%",
        "billing_mode": "per_token",
        "input_per_1m": 3.0,
        "output_per_1m": 15.0,
        "cache_write_per_1m": 3.75,
        "cache_read_per_1m": 0.3,
        "replacement_model": None,
        "updated_at": updated_at,
    }
    catalog_entry = {
        "agent_type": None,
        "model_pattern": "claude-opus-4%",
        "input_per_1m": 15.0,
        "output_per_1m": 75.0,
        "cache_write_per_1m": 18.75,
        "cache_read_per_1m": 1.5,
        "billing_mode": "per_token",
        "updated_at": updated_at,
    }
    conn = _RecordingConn(
        fetchrow_results=[None, saved_rule],
        fetch_results=[
            [saved_rule],  # rules
            [],  # provider_subs
            [],  # unpriced_models
            [],  # schema_observations
            [catalog_entry],  # catalog_rules
        ],
    )
    pool = _RecordingPool(conn)
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    monkeypatch.setattr(app.state, "analytics_repo", AnalyticsRepository(pool), raising=False)  # type: ignore[arg-type]
    monkeypatch.setattr(app.state, "default_org_id", org, raising=False)
    monkeypatch.setattr(app.state, "demo_org_id", demo, raising=False)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        put_resp = await client.put(
            "/api/v1/pricing",
            json={
                "agent_type": "claude_code",
                "model_pattern": "Claude-Sonnet-4%",
                "billing_mode": "per_token",
                "input_per_1m": 3.0,
                "output_per_1m": 15.0,
                "cache_write_per_1m": 3.75,
                "cache_read_per_1m": 0.3,
                "replacement_model": None,
            },
        )
        get_resp = await client.get("/api/v1/pricing")
        del_resp = await client.delete("/api/v1/pricing/claude-sonnet-4%25?agent_type=claude_code")

    assert put_resp.status_code == 200
    assert put_resp.json()["model_pattern"] == "claude-sonnet-4%"
    assert get_resp.status_code == 200
    body = get_resp.json()
    assert len(body["rules"]) == 1
    assert body["rules"][0]["model_pattern"] == "claude-sonnet-4%"
    assert len(body["catalog_rules"]) == 1
    assert body["catalog_rules"][0]["model_pattern"] == "claude-opus-4%"
    assert del_resp.status_code == 200
    assert del_resp.json() == {"deleted": True, "model_pattern": "claude-sonnet-4%"}

    audits = [args for query, args in conn.executed if "INSERT INTO audit_logs" in query]
    assert len(audits) == 2
    assert audits[0][3] == "pricing.created"
    assert audits[0][5] == "claude_code/claude-sonnet-4%"
    assert audits[1][3] == "pricing.deleted"
    assert audits[1][5] == "claude_code/claude-sonnet-4%"
    assert json.loads(audits[1][-1]) == {"model_pattern": {"from": "claude-sonnet-4%", "to": None}}


@pytest.mark.asyncio
async def test_right_sizing_query_falls_back_to_catalog_and_supports_wildcards() -> None:
    org_id = uuid4()
    conn = _RecordingConn(
        fetch_results=[
            [],  # exporter metrics
            [],  # reasoning_rows
            [
                {
                    "model": "claude-opus-4-6",
                    "agent_type": "claude_code",
                    "replacement_model": "claude-sonnet-4",
                    "total_sessions": 5,
                    "short_sessions": 4,
                    "priced_short_sessions": 4,
                    "comparable_short_sessions": 4,
                    "short_cost_usd": 20.0,
                    "savings": 16.0,
                    "total_frontier_sessions": 5,
                    "total_short_sessions": 4,
                    "total_priced_short_sessions": 4,
                    "total_comparable_short_sessions": 4,
                    "total_short_cost_usd": 20.0,
                    "total_savings": 16.0,
                }
            ],  # right_sizing_rows
            [],  # imported_billing
        ]
    )
    repo = AnalyticsRepository(_RecordingPool(conn))  # type: ignore[arg-type]

    result = await repo.get_deep_insights(org_id, days=30, section="spend")
    rs = result["right_sizing"]
    assert rs["summary"]["estimated_monthly_savings_usd"] == 16.0
    assert rs["candidates"][0]["replacement_model"] == "claude-sonnet-4"

    rs_sql, _ = conn.fetch_calls[2]
    assert workspace_pattern_match_sql("p.model", "w") in rs_sql
    assert "FROM model_pricing" in rs_sql
    assert "'claude-sonnet-4'" in rs_sql
    assert "'gemini-2.5-flash'" in rs_sql
    assert "'gpt-4.1-mini'" in rs_sql
    assert "'o4-mini'" in rs_sql
