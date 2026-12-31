from __future__ import annotations

import csv
import io
import json
from contextlib import asynccontextmanager
from datetime import date
from uuid import uuid4
from zipfile import ZipFile

import httpx
import pytest
from fastapi import FastAPI

from metis.analytics.repository import AnalyticsRepository
from metis.analytics.router import router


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
async def test_spend_and_tokens_returns_by_provider_and_honors_filters() -> None:
    conn = _FakeConn(
        fetchrow_results=[
            {
                "totals": json.dumps(
                    {
                        "cost_usd": 125.5,
                        "requests": 30,
                        "input_tokens": 10000,
                        "output_tokens": 4000,
                        "cache_read_tokens": 50000,
                        "cache_creation_tokens": 2000,
                        "reported_cost_count": 20,
                        "estimated_cost_count": 10,
                        "historical_cost_count": 0,
                        "subscription_cost_count": 0,
                    }
                ),
                "daily": "[]",
                "by_provider": json.dumps(
                    [
                        {
                            "agent_type": "claude_code",
                            "active_users": 4,
                            "requests": 20,
                            "cost_usd": 95.25,
                            "input_tokens": 7000,
                            "output_tokens": 3000,
                            "cache_read_tokens": 40000,
                            "cache_creation_tokens": 2000,
                            "reported_cost_count": 20,
                            "estimated_cost_count": 0,
                            "historical_cost_count": 0,
                            "subscription_cost_count": 0,
                        },
                        {
                            "agent_type": "codex",
                            "active_users": 2,
                            "requests": 10,
                            "cost_usd": 30.25,
                            "input_tokens": 3000,
                            "output_tokens": 1000,
                            "cache_read_tokens": 10000,
                            "cache_creation_tokens": 0,
                            "reported_cost_count": 0,
                            "estimated_cost_count": 10,
                            "historical_cost_count": 0,
                            "subscription_cost_count": 0,
                        },
                    ]
                ),
                "by_model": "[]",
                "by_team": "[]",
                "by_user": "[]",
            }
        ]
    )
    repo = AnalyticsRepository(_FakePool(conn))  # type: ignore[arg-type]
    org_id = uuid4()

    res = await repo.get_spend_and_tokens(
        org_id,
        days=30,
        team="Platform,Core",
        agent="claude_code,codex",
        start_date=date(2026, 11, 1),
        end_date=date(2026, 11, 15),
    )

    assert len(res["by_provider"]) == 2
    assert res["by_provider"][0] == {
        "agent_type": "claude_code",
        "active_users": 4,
        "requests": 20,
        "cost_usd": 95.25,
        "cost_coverage": {
            "reported": 20,
            "estimated": 0,
            "historical": 0,
            "unavailable": 0,
            "subscription": 0,
        },
        "total_tokens": 52000,
    }
    assert res["by_provider"][1]["agent_type"] == "codex"
    assert res["by_provider"][1]["total_tokens"] == 14000

    sql, args = conn.queries[0]
    assert "d.org_id = $1" in sql
    assert "GROUP BY agent_type" in sql
    assert args[0] == org_id
    assert args[2] == ["Platform", "Core"]
    assert args[3] == ["claude_code", "codex"]


@pytest.mark.asyncio
async def test_cache_efficiency_returns_by_team_and_by_model_including_empty() -> None:
    conn = _FakeConn(
        fetchrow_results=[
            {
                "app_settings": {"cache_hit_target_pct": 75},
                "input_tokens": 2000,
                "cache_creation_tokens": 1000,
                "cache_read_tokens": 7000,
                "priced_cache_reads": 7000,
                "estimated_savings_usd": 1.89,
                "net_cache_savings_usd": 1.5,
            },
            {
                "total_cache_upside_usd": 0.45,
                "by_user": json.dumps(
                    [
                        {
                            "user_identifier": "dev1@acme.dev",
                            "display_name": "Dev 1",
                            "team_name": "Platform",
                            "input_tokens": 2000,
                            "cache_creation_tokens": 1000,
                            "cache_read_tokens": 7000,
                            "priced_cache_reads": 7000,
                            "estimated_savings_usd": 1.89,
                            "cache_upside_usd": 0.45,
                        }
                    ]
                ),
                "by_team": json.dumps(
                    [
                        {
                            "team_name": "Platform",
                            "active_users": 3,
                            "input_tokens": 2000,
                            "cache_creation_tokens": 1000,
                            "cache_read_tokens": 7000,
                            "priced_cache_reads": 7000,
                            "estimated_savings_usd": 1.89,
                            "cache_upside_usd": 0.45,
                        },
                        {
                            "team_name": "Core",
                            "active_users": 1,
                            "input_tokens": 0,
                            "cache_creation_tokens": 0,
                            "cache_read_tokens": 0,
                            "priced_cache_reads": 0,
                            "estimated_savings_usd": 0.0,
                            "cache_upside_usd": None,
                        },
                    ]
                ),
                "by_model": json.dumps(
                    [
                        {
                            "model": "claude-sonnet-4-20250514",
                            "active_users": 4,
                            "input_tokens": 2000,
                            "cache_creation_tokens": 1000,
                            "cache_read_tokens": 7000,
                            "priced_cache_reads": 7000,
                            "estimated_savings_usd": 1.89,
                            "cache_upside_usd": 0.45,
                        }
                    ]
                ),
            },
        ],
        fetch_results=[[], []],
    )
    repo = AnalyticsRepository(_FakePool(conn))  # type: ignore[arg-type]
    org_id = uuid4()

    res = await repo.get_cache_efficiency(org_id, days=14, team="Platform", agent="claude_code")

    assert res["by_team"] == [
        {
            "team_name": "Platform",
            "active_users": 3,
            "cache_hit_ratio_pct": 70.0,
            "estimated_savings_usd": 1.89,
            "cache_upside_usd": 0.45,
            "cache_read_tokens": 7000,
            "priced_cache_reads": 7000,
            "cache_creation_tokens": 1000,
            "uncached_input_tokens": 2000,
            "total_prompt_tokens": 10000,
        },
        {
            "team_name": "Core",
            "active_users": 1,
            "cache_hit_ratio_pct": 0.0,
            "estimated_savings_usd": 0.0,
            "cache_upside_usd": None,
            "cache_read_tokens": 0,
            "priced_cache_reads": 0,
            "cache_creation_tokens": 0,
            "uncached_input_tokens": 0,
            "total_prompt_tokens": 0,
        },
    ]
    assert res["by_model"][0]["model"] == "claude-sonnet-4-20250514"
    assert res["by_model"][0]["cache_hit_ratio_pct"] == 70.0
    assert res["insights"]["metrics"]["potential_extra_savings_usd"] == 0.45

    breakdown_sql, breakdown_args = conn.queries[3]
    assert "GROUP BY team_name" in breakdown_sql
    assert "GROUP BY model" in breakdown_sql
    assert breakdown_args[0] == org_id
    assert breakdown_args[2] == "Platform"
    assert breakdown_args[3] == "claude_code"

    empty_conn = _FakeConn(
        fetchrow_results=[
            {
                "app_settings": {},
                "input_tokens": 0,
                "cache_creation_tokens": 0,
                "cache_read_tokens": 0,
                "priced_cache_reads": 0,
                "estimated_savings_usd": 0.0,
                "net_cache_savings_usd": None,
            },
            None,
        ],
        fetch_results=[[], []],
    )
    empty_res = await AnalyticsRepository(_FakePool(empty_conn)).get_cache_efficiency(org_id, days=7)  # type: ignore[arg-type]
    assert empty_res["by_user"] == []
    assert empty_res["by_team"] == []
    assert empty_res["by_model"] == []


@pytest.mark.asyncio
async def test_adoption_and_reliability_return_errors_by_status() -> None:
    org_id = uuid4()
    adoption_conn = _FakeConn(
        fetch_results=[
            [],  # _active_time_days
            [],  # period_rows
            [],  # surface_rows
            [],  # tool_rows
        ],
        fetchrow_results=[
            {
                "errors": json.dumps([{"error_type": "auth_error", "count": 3}, {"error_type": "rate_limit", "count": 2}]),
                "errors_by_status": json.dumps(
                    [
                        {"status_code": 401, "count": 2},
                        {"status_code": 429, "count": 2},
                        {"status_code": 403, "count": 1},
                        {"status_code": None, "count": 1},
                    ]
                ),
            }
        ],
    )
    adoption = await AnalyticsRepository(_FakePool(adoption_conn)).get_weekly_adoption(  # type: ignore[arg-type]
        org_id, weeks=4, team="Core", agent="codex"
    )
    assert adoption["errors_by_status"] == [
        {"status_code": 401, "count": 2},
        {"status_code": 429, "count": 2},
        {"status_code": 403, "count": 1},
        {"status_code": None, "count": 1},
    ]

    rel_conn = _FakeConn(
        fetch_results=[
            [],  # version_rows
            [],  # latency_model_rows
            [],  # coverage_rows
        ],
        fetchrow_results=[
            {
                "requests": 50,
                "timed_requests": 45,
                "errors": 6,
                "rate_limit_errors": 2,
                "p50_ms": 400.0,
                "p95_ms": 1100.0,
                "p99_ms": 1800.0,
                "daily": "[]",
                "errors_by_status": json.dumps(
                    [
                        {"status_code": 400, "count": 3},
                        {"status_code": 500, "count": 2},
                        {"status_code": 429, "count": 1},
                    ]
                ),
            }
        ],
    )
    rel = await AnalyticsRepository(_FakePool(rel_conn)).get_deep_insights(  # type: ignore[arg-type]
        org_id, section="reliability_overview", team="Core", agent="claude_code"
    )
    assert rel["latency_reliability"]["errors_by_status"] == [
        {"status_code": 400, "count": 3},
        {"status_code": 500, "count": 2},
        {"status_code": 429, "count": 1},
    ]
    lat_sql, lat_args = rel_conn.queries[1]
    assert "error_statuses AS" in lat_sql
    assert "GROUP BY status_code" in lat_sql
    assert lat_args[0] == org_id
    assert lat_args[2] == "Core"
    assert lat_args[3] == "claude_code"


@pytest.mark.asyncio
async def test_exports_include_new_breakdown_csvs_and_blank_unpriced_cache() -> None:
    app = FastAPI()
    app.include_router(router)
    org_id = uuid4()

    class Repo:
        async def get_app_settings(self, org):
            return {"settings": {"default_dormant_days": 14, "timezone": "UTC"}}

        async def get_spend_and_tokens(self, org, *, user_limit=50, **filters):
            cov = {"reported": 4, "estimated": 0, "historical": 0, "unavailable": 0, "subscription": 0}
            return {
                "summary": {"total_cost_usd": 10.0, "total_requests": 4, "total_tokens": 1000, "cost_coverage": cov},
                "daily": [],
                "by_provider": [{"agent_type": "claude_code", "active_users": 2, "requests": 4, "total_tokens": 1000, "cost_usd": 10.0, "cost_coverage": cov}],
                "by_model": [],
                "by_team": [],
                "top_users": [],
            }

        async def get_cache_efficiency(self, org, *, user_limit=50, **filters):
            return {
                "summary": {"cache_hit_ratio_pct": 75.0, "estimated_savings_usd": 1.2, "cache_read_tokens": 750, "priced_cache_reads": 750, "cache_creation_tokens": 50, "uncached_input_tokens": 200},
                "daily": [],
                "by_user": [],
                "by_team": [{"team_name": "Core", "active_users": 1, "cache_hit_ratio_pct": 75.0, "estimated_savings_usd": 1.2, "cache_read_tokens": 750, "priced_cache_reads": 0, "cache_creation_tokens": 50, "uncached_input_tokens": 200, "total_prompt_tokens": 1000, "cache_upside_usd": None}],
                "by_model": [{"model": "claude-sonnet-4", "active_users": 1, "cache_hit_ratio_pct": 75.0, "estimated_savings_usd": 1.2, "cache_read_tokens": 750, "priced_cache_reads": 750, "cache_creation_tokens": 50, "uncached_input_tokens": 200, "total_prompt_tokens": 1000, "cache_upside_usd": 0.3}],
            }

        async def get_weekly_adoption(self, org, *, interval="week", **filters):
            return {
                "weekly": [],
                "surfaces": [],
                "top_tools": [],
                "errors": [{"error_type": "bad_request", "count": 2}],
                "errors_by_status": [{"status_code": 400, "count": 2}],
            }

        async def get_deep_insights(self, org, *, section=None, **filters):
            if section == "spend":
                return {"reasoning": {"by_model": []}, "right_sizing": {"candidates": []}}
            if section == "adoption":
                return {"cohorts": {"summary": [], "by_team": []}, "heatmap": {"timezone": "UTC", "cells": []}}
            if section == "reliability":
                return {
                    "latency_reliability": {
                        "summary": {"total_requests": 10, "total_errors": 2, "rate_limit_errors": 0, "error_rate_pct": 16.7, "p50_ms": 100, "p95_ms": 200, "p99_ms": 250},
                        "by_model": [],
                        "daily": [],
                        "errors_by_status": [{"status_code": 400, "count": 2}, {"status_code": 500, "count": 1}],
                    },
                    "client_versions": [],
                }
            raise AssertionError(f"Unexpected section {section}")

    app.state.default_org_id = org_id
    app.state.analytics_repo = Repo()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        resp = await client.post(
            "/api/v1/exports",
            json={"sections": ["spend", "cache", "adoption", "reliability"]},
        )
    assert resp.status_code == 200
    with ZipFile(io.BytesIO(resp.content)) as archive:
        names = set(archive.namelist())
        assert {
            "spend-providers.csv",
            "cache-teams.csv",
            "cache-models.csv",
            "adoption-error-statuses.csv",
            "reliability-status-errors.csv",
        }.issubset(names)
        provider_row = next(csv.DictReader(io.StringIO(archive.read("spend-providers.csv").decode("utf-8-sig"))))
        assert provider_row["agent_type"] == "claude_code" and provider_row["cost_usd"] == "10.0"
        team_row = next(csv.DictReader(io.StringIO(archive.read("cache-teams.csv").decode("utf-8-sig"))))
        assert team_row["team_name"] == "Core" and team_row["estimated_savings_usd"] == ""
        model_row = next(csv.DictReader(io.StringIO(archive.read("cache-models.csv").decode("utf-8-sig"))))
        assert model_row["model"] == "claude-sonnet-4" and model_row["estimated_savings_usd"] == "1.2"
        rel_status = list(csv.DictReader(io.StringIO(archive.read("reliability-status-errors.csv").decode("utf-8-sig"))))
        assert [(r["status_code"], r["count"]) for r in rel_status] == [("400", "2"), ("500", "1")]
