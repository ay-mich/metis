from __future__ import annotations

import csv
import io
from uuid import uuid4
from zipfile import ZipFile

import httpx
import pytest
from fastapi import FastAPI

from metis.analytics import exports
from metis.analytics.router import router


def test_report_csv_enforces_budgets_and_protects_formula_prefixes(monkeypatch):
    rows = [{"user_identifier": "＝formula", "team_name": "\tformula"}]
    data = exports._encode_csv("seat-roster", rows, budget=4096)
    exported = next(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    assert exported["user_identifier"] == "'＝formula"
    assert exported["team_name"] == "'\tformula"

    with pytest.raises(exports.ReportExportTooLarge):
        exports._encode_csv("seat-roster", rows, budget=len(data) - 1)
    monkeypatch.setattr(exports, "MAX_REPORT_ROWS", 1)
    with pytest.raises(exports.ReportExportTooLarge):
        exports._encode_csv("seat-roster", rows * 2, budget=4096)


async def test_report_bundle_is_scoped_and_uses_explicit_csv_columns():
    app = FastAPI()
    app.include_router(router)
    live, demo = uuid4(), uuid4()
    calls = []

    class Repo:
        async def get_app_settings(self, org):
            assert org == demo
            return {"settings": {"default_dormant_days": 14}}

        async def get_seat_utilization(self, org, **filters):
            calls.append((org, filters))
            return {
                "summary": {"licensed_seats": 1},
                "seats": [{
                    "user_identifier": "fixture-developer", "display_name": "=fixture",
                    "monthly_seat_cost": 30, "cost_usd": 0,
                    "cost_coverage": {"reported": 0, "estimated": 0, "historical": 0, "unavailable": 1},
                    "raw_payload": "not_an_export_column",
                }],
            }

        async def get_audit_logs(self, org, **filters):
            assert org == demo and "team" not in filters
            return {"changes": [{"summary": "fixture action", "changes": {"example": {"from": 1, "to": 2}}}]}

    app.state.default_org_id = live
    app.state.demo_org_id = demo
    app.state.analytics_repo = Repo()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        invalid = await client.post("/api/v1/exports", json={"sections": ["keys"]})
        assert invalid.status_code == 422
        accepted = await client.post(
            "/api/v1/exports", headers={"X-Metis-Workspace": "demo"},
            json={"sections": ["seats", "changes", "seats"], "team": "Core", "agent": "codex", "days": 14},
        )

    assert accepted.status_code == 200 and accepted.headers["cache-control"] == "no-store"
    assert len(calls) == 1
    assert calls[0][0] == demo and calls[0][1]["team"] == "Core" and calls[0][1]["agent"] == "codex"
    with ZipFile(io.BytesIO(accepted.content)) as archive:
        assert set(archive.namelist()) == {"seat-summary.csv", "seat-roster.csv", "changes.csv"}
        row = next(csv.DictReader(io.StringIO(archive.read("seat-roster.csv").decode("utf-8-sig"))))
        assert row["display_name"] == "'=fixture"
        assert row["monthly_seat_cost_usd"] == "30" and row["cost_usd"] == ""
        assert row["unavailable_requests"] == "1"
        assert "raw_payload" not in row


async def test_bulk_developer_patch_validates_fields_and_keeps_demo_read_only():
    app = FastAPI()
    app.include_router(router)
    demo = uuid4()
    calls = []

    class Repo:
        async def update_developer_seats(self, org, identifiers, **patch):
            calls.append((org, identifiers, patch))
            return 1

    live = app.state.default_org_id = uuid4()
    app.state.demo_org_id = demo
    app.state.analytics_repo = Repo()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        for fields in ({}, {"monthly_seat_cost": -1}, {"monthly_seat_cost": "Infinity"}):
            response = await client.patch("/api/v1/seats/bulk", json={"identifiers": ["fixture"], **fields})
            assert response.status_code == 422
        payload = {"identifiers": ["fixture", "fixture"], "team_name": " ", "monthly_seat_cost": 0}
        rejected = await client.patch("/api/v1/seats/bulk", headers={"X-Metis-Workspace": "demo"}, json=payload)
        assert rejected.status_code == 403
        assert calls == []
        response = await client.patch("/api/v1/seats/bulk", json=payload)
        reclaim = await client.patch("/api/v1/seats/bulk", json={"identifiers": ["fixture"], "is_licensed": False})
        reclaim_demo = await client.patch(
            "/api/v1/seats/bulk",
            headers={"X-Metis-Workspace": "demo"},
            json={"identifiers": ["fixture"], "is_licensed": False},
        )
        restore = await client.patch("/api/v1/seats/bulk", json={"identifiers": ["fixture"], "is_licensed": True})

    assert response.json() == {"selected": 1, "updated": 1}
    assert calls[0][:2] == (live, ["fixture"])
    assert calls[0][2]["team_name"] == "Unassigned" and calls[0][2]["monthly_seat_cost"] == 0
    assert calls[0][2]["is_licensed"] is None
    assert reclaim.status_code == 200 and reclaim.json() == {"selected": 1, "updated": 1}
    assert calls[1][2]["is_licensed"] is False and calls[1][2]["team_name"] is None
    assert reclaim_demo.status_code == 403
    assert restore.status_code == 200 and calls[2][2]["is_licensed"] is True


async def test_bulk_developer_patch_rejects_unknown_and_missing_seats():
    app = FastAPI()
    app.include_router(router)
    calls = []

    class Repo:
        async def update_developer_seats(self, org, identifiers, **patch):
            calls.append((org, identifiers, patch))
            return None if "missing@acme.dev" in identifiers else len(identifiers)

    app.state.default_org_id = uuid4()
    app.state.analytics_repo = Repo()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        for bad_ids in (["unknown"], [" unknown "], ["   "]):
            resp = await client.patch(
                "/api/v1/seats/bulk",
                json={"identifiers": bad_ids, "team_name": "Platform"},
            )
            assert resp.status_code == 422

        missing = await client.patch(
            "/api/v1/seats/bulk",
            json={"identifiers": ["missing@acme.dev"], "team_name": "Platform"},
        )
        assert missing.status_code == 404

        trimmed = await client.patch(
            "/api/v1/seats/bulk",
            json={"identifiers": [" dev@acme.dev ", "dev@acme.dev"], "team_name": "Platform"},
        )
        assert trimmed.status_code == 200
        assert trimmed.json() == {"selected": 1, "updated": 1}

    assert calls[-1][1] == ["dev@acme.dev"]


async def test_report_exports_all_sections_user_limit_and_date_validation():
    app = FastAPI()
    app.include_router(router)
    org_id = uuid4()
    spend_user_limits: list[int | None] = []
    cache_user_limits: list[int | None] = []
    adoption_intervals: list[str] = []

    class Repo:
        async def get_app_settings(self, org):
            return {"settings": {"default_dormant_days": 14, "timezone": "UTC"}}

        async def get_spend_and_tokens(self, org, *, user_limit=50, **filters):
            spend_user_limits.append(user_limit)
            cov = {"reported": 5, "estimated": 1, "historical": 0, "unavailable": 0}
            return {
                "summary": {"total_cost_usd": 12.5, "total_requests": 6, "total_tokens": 1000, "cost_coverage": cov},
                "daily": [{"day": "2026-11-27", "cost_usd": 12.5, "cost_coverage": cov}],
                "by_model": [{"model": "claude-sonnet-4", "requests": 6, "cost_usd": 12.5, "cost_coverage": cov}],
                "by_team": [{"team_name": "Core", "active_users": 2, "cost_usd": 12.5, "cost_coverage": cov}],
                "top_users": [{"user_identifier": "dev1@acme.dev", "display_name": "Dev 1", "team_name": "Core", "requests": 6, "cost_usd": 12.5, "cost_coverage": cov}],
            }

        async def get_cache_efficiency(self, org, *, user_limit=50, **filters):
            cache_user_limits.append(user_limit)
            return {
                "summary": {"cache_hit_ratio_pct": 80.0, "estimated_savings_usd": 2.5, "cache_read_tokens": 800, "priced_cache_reads": 800, "cache_creation_tokens": 100, "uncached_input_tokens": 100},
                "daily": [{"day": "2026-11-27", "cache_hit_ratio_pct": 80.0, "cache_read_tokens": 800}],
                "by_user": [{"user_identifier": "dev1@acme.dev", "display_name": "Dev 1", "team_name": "Core", "cache_hit_ratio_pct": 80.0, "estimated_savings_usd": 2.5, "cache_read_tokens": 800, "priced_cache_reads": 800, "total_prompt_tokens": 1000}],
            }

        async def get_weekly_adoption(self, org, *, interval="week", **filters):
            adoption_intervals.append(interval)
            base = {
                "surfaces": [{"surface": "cli", "users": 2, "requests": 10}],
                "errors": [{"error_type": "rate_limit", "count": 1}],
                "top_tools": [{"tool_name": "Read", "calls": 5, "accepted": 5, "rejected": 0, "accept_rate_pct": 100.0, "avg_duration_ms": 20}],
            }
            if interval == "week":
                base["weekly"] = [{"week_start": "2026-11-23", "wau": 2, "is_complete": True, "requests": 10, "sessions": 4, "active_hours": 2.0, "errors": 1, "sessions_per_user": 2.0, "error_rate_pct": 9.1}]
            else:
                base["periods"] = [{"period_start": "2026-11-27", "active_users": 2, "is_complete": True, "requests": 10, "sessions": 4, "active_hours": 2.0, "errors": 1, "sessions_per_user": 2.0, "error_rate_pct": 9.1}]
            return base

        async def get_deep_insights(self, org, *, section=None, **filters):
            if section == "spend":
                return {
                    "reasoning": {"by_model": [{"model": "claude-opus-4", "agent_type": "claude_code", "reasoning_tokens": 500, "output_tokens": 1000, "reasoning_share_pct": 50.0, "requests": 2}]},
                    "right_sizing": {"candidates": [{"model": "claude-opus-4", "agent_type": "claude_code", "total_sessions": 10, "short_sessions": 4, "priced_short_sessions": 4, "short_cost_usd": 12.0, "estimated_monthly_savings_usd": 8.4}]},
                }
            if section == "adoption":
                return {
                    "cohorts": {
                        "summary": [{"tier": "power", "label": "Power Users", "users": 2, "pct": 100.0, "total_requests": 10}],
                        "by_team": [{"team_name": "Core", "power": 2, "regular": 0, "casual": 0, "dormant": 0, "total": 2}],
                    },
                    "heatmap": {"timezone": "UTC", "cells": [{"dow": 1, "hour": 10, "requests": 5, "active_users": 2}]},
                }
            if section == "productivity":
                return {
                    "productivity": {
                        "summary": {"loc_added": 200, "loc_removed": 50, "net_loc": 150, "commits": 2, "prs": 1, "loc_per_commit": 100.0},
                        "daily": [{"day": "2026-11-27", "loc_added": 200, "loc_removed": 50, "commits": 2, "prs": 1}],
                        "by_team": [{"team_name": "Core", "loc_added": 200, "loc_removed": 50, "net_loc": 150, "commits": 2, "prs": 1}],
                    },
                    "session_depth": {
                        "buckets": [
                            {"bucket": "1-2 turns", "sessions": 4, "priced_sessions": 4, "avg_cost_usd": 0.25},
                            {"bucket": "3-5 turns", "sessions": 2, "priced_sessions": 0, "avg_cost_usd": 0.0},
                        ]
                    },
                }
            if section == "mcp":
                return {
                    "mcp": {
                        "summary": {"total_mcp_calls": 3, "total_tool_calls": 10, "mcp_share_pct": 30.0, "unique_servers": 1},
                        "servers": [{"server_name": "github", "calls": 3, "unique_users": 1, "accepted": 3, "rejected": 0, "accept_rate_pct": 100.0, "success_rate_pct": 100.0, "avg_duration_ms": 120}],
                    },
                    "tool_hotspots": [{"tool_name": "Bash", "calls": 5, "failure_count": 1, "failure_rate_pct": 20.0, "reject_count": 0, "reject_rate_pct": 0.0, "avg_duration_ms": 100, "p95_duration_ms": 300}],
                }
            if section == "reliability":
                return {
                    "latency_reliability": {
                        "summary": {"total_requests": 10, "total_errors": 1, "rate_limit_errors": 1, "error_rate_pct": 9.1, "p50_ms": 500, "p95_ms": 1200, "p99_ms": 1500},
                        "by_model": [{"agent_type": "claude_code", "model": "claude-sonnet-4", "requests": 10, "errors": 1, "rate_limit_errors": 1, "error_rate_pct": 9.1, "p50_ms": 500, "p95_ms": 1200, "p99_ms": 1500}],
                        "daily": [{"day": "2026-11-27", "requests": 10, "errors": 1, "rate_limit_errors": 1, "timed_requests": 4, "p50_ms": 500, "p95_ms": 1200}],
                    },
                    "client_versions": [{"agent_type": "claude_code", "client_surface": "cli", "client_version": "1.0.50", "active_users": 2, "requests": 10, "last_seen_at": "2026-11-27T10:00:00+00:00"}],
                }
            raise AssertionError(f"Unexpected section {section}")

        async def get_seat_utilization(self, org, **filters):
            return {"summary": {}, "seats": []}

        async def get_audit_logs(self, org, **filters):
            return {"changes": []}

        async def get_capture_export_rows(self, org, **filters):
            assert org == org_id
            assert filters["limit"] == exports.MAX_REPORT_ROWS + 1
            assert filters["agent"] == "codex" and filters["team"] == "Core"
            return [{
                "occurred_at": "2026-11-27T00:00:00+00:00", "session_id": "capture-fixture",
                "user_identifier": "fixture-developer", "capture_type": "exchange", "content_bytes": 42,
                "prompt_text": "synthetic prompt", "response_text": "synthetic response",
                "tool_arguments": "synthetic arguments",
            }]

        async def get_user_detail(self, org, developer_id, **filters):
            if developer_id == "missing@acme.dev":
                return None
            cov = {"reported": 4, "estimated": 0, "historical": 0, "unavailable": 0, "subscription": 0}
            return {
                "profile": {
                    "user_identifier": developer_id,
                    "display_name": "Dev One",
                    "team_name": "Core",
                    "is_licensed": True,
                    "monthly_seat_cost": 30.0,
                    "first_seen_at": "2026-11-01T00:00:00+00:00",
                    "last_seen_at": "2026-11-27T12:00:00+00:00",
                    "status": "active",
                },
                "summary": {
                    "total_cost_usd": 1.25,
                    "cost_coverage": cov,
                    "total_requests": 4,
                    "sessions": 1,
                    "active_hours": 0.5,
                    "active_time_source": "measured",
                    "errors": 0,
                    "error_rate_pct": 0.0,
                    "avg_latency_ms": 420.0,
                    "tool_calls": 3,
                    "total_tokens": 470,
                    "input_tokens": 100,
                    "output_tokens": 50,
                    "cache_creation_tokens": 20,
                    "cache_read_tokens": 300,
                    "cache_hit_ratio_pct": 71.4,
                    "estimated_savings_usd": 0.45,
                    "priced_cache_reads": 300,
                },
                "daily": [{
                    "day": "2026-11-27", "requests": 4, "sessions": 1, "active_hours": 0.5, "errors": 0,
                    "input_tokens": 100, "output_tokens": 50, "cache_creation_tokens": 20, "cache_read_tokens": 300,
                    "cache_hit_ratio_pct": 71.4, "cost_usd": 1.25, "active_time_source": "measured",
                    "cost_coverage": cov,
                }],
                "by_model": [{
                    "model": "claude-sonnet-4", "requests": 4, "total_tokens": 470,
                    "cost_usd": 1.25, "cost_coverage": cov,
                }],
                "surfaces": [{
                    "surface": "cli", "requests": 4, "cost_usd": 1.25, "cost_coverage": cov,
                }],
                "top_tools": [{
                    "tool_name": "Read", "calls": 3, "accepted": 3, "rejected": 0, "failed": 0,
                    "accept_rate_pct": 100.0, "avg_duration_ms": 18,
                }],
            }

    app.state.default_org_id = org_id
    app.state.analytics_repo = Repo()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        # Date validation errors
        bad_order = await client.post(
            "/api/v1/exports",
            json={"sections": ["spend"], "start_date": "2026-11-28", "end_date": "2026-11-20"},
        )
        assert bad_order.status_code == 422

        end_only = await client.post(
            "/api/v1/exports",
            json={"sections": ["spend"], "end_date": "2026-11-28"},
        )
        assert end_only.status_code == 422

        get_end_only = await client.get("/api/v1/spend?end_date=2026-11-28")
        assert get_end_only.status_code == 422

        get_bad_order = await client.get("/api/v1/spend?start_date=2026-11-28&end_date=2026-11-20")
        assert get_bad_order.status_code == 422

        # Developer report 422 / 404 / 200
        dev_missing_id = await client.post("/api/v1/exports", json={"sections": ["developer"]})
        assert dev_missing_id.status_code == 422

        dev_not_found = await client.post(
            "/api/v1/exports",
            json={"sections": ["developer"], "developer_id": "missing@acme.dev"},
        )
        assert dev_not_found.status_code == 404

        dev_ok = await client.post(
            "/api/v1/exports",
            json={"sections": ["developer"], "developer_id": "dev1@acme.dev"},
        )
        assert dev_ok.status_code == 200
        with ZipFile(io.BytesIO(dev_ok.content)) as archive:
            assert set(archive.namelist()) == {
                "developer-summary.csv",
                "developer-daily.csv",
                "developer-models.csv",
                "developer-surfaces.csv",
                "developer-tools.csv",
            }
            dev_summary = next(csv.DictReader(io.StringIO(archive.read("developer-summary.csv").decode("utf-8-sig"))))
            assert dev_summary["user_identifier"] == "dev1@acme.dev"
            assert dev_summary["monthly_seat_cost_usd"] == "30.0"
            assert dev_summary["total_requests"] == "4"
            assert dev_summary["estimated_savings_usd"] == "0.45"
            dev_models = list(csv.DictReader(io.StringIO(archive.read("developer-models.csv").decode("utf-8-sig"))))
            assert dev_models[0]["model"] == "claude-sonnet-4" and dev_models[0]["total_tokens"] == "470"
            dev_surfaces = list(csv.DictReader(io.StringIO(archive.read("developer-surfaces.csv").decode("utf-8-sig"))))
            assert dev_surfaces[0]["surface"] == "cli" and dev_surfaces[0]["requests"] == "4"
            dev_tools = list(csv.DictReader(io.StringIO(archive.read("developer-tools.csv").decode("utf-8-sig"))))
            assert dev_tools[0]["tool_name"] == "Read" and dev_tools[0]["failed"] == "0"

        # Every section advertised by the catalog builds into one report bundle.
        catalog = await client.get("/api/v1/exports/catalog")
        assert catalog.status_code == 200
        catalog_entries = catalog.json()["reports"]
        sections = [report["id"] for report in catalog_entries]
        schema = app.openapi()["components"]["schemas"]["ReportExportRequest"]
        assert sections == schema["properties"]["sections"]["items"]["enum"]
        assert [r["id"] for r in catalog_entries if r["requires_developer"]] == ["developer"]
        assert next(r["label"] for r in catalog_entries if r["id"] == "captures") == "Prompt Captures"
        bundle = await client.post(
            "/api/v1/exports",
            json={
                "sections": sections,
                "adoption_interval": "week",
                "developer_id": "dev1@acme.dev",
                "team": "Core",
                "agent": "codex",
            },
        )
        assert bundle.status_code == 200
        with ZipFile(io.BytesIO(bundle.content)) as archive:
            names = set(archive.namelist())
            assert {
                "spend-summary.csv", "spend-daily.csv", "spend-models.csv", "spend-teams.csv",
                "spend-developers.csv", "spend-reasoning.csv", "spend-right-sizing.csv",
                "cache-summary.csv", "cache-daily.csv", "cache-developers.csv",
                "adoption-activity.csv", "adoption-surfaces.csv", "adoption-errors.csv",
                "adoption-tools.csv", "adoption-cohorts.csv", "adoption-cohorts-by-team.csv",
                "adoption-heatmap.csv",
                "productivity-summary.csv", "productivity-daily.csv", "productivity-teams.csv",
                "session-depth.csv",
                "mcp-summary.csv", "mcp-servers.csv", "tool-hotspots.csv",
                "reliability-summary.csv", "reliability-models.csv", "reliability-daily.csv", "client-versions.csv",
                "seat-summary.csv", "seat-roster.csv", "changes.csv",
                "developer-summary.csv", "developer-daily.csv", "developer-models.csv",
                "developer-surfaces.csv", "developer-tools.csv", "prompt-captures.csv",
            }.issubset(names)
            captures_csv = archive.read("prompt-captures.csv").decode("utf-8-sig")
            capture = next(csv.DictReader(io.StringIO(captures_csv)))
            assert capture["session_id"] == "capture-fixture" and capture["content_bytes"] == "42"
            assert {"prompt_text", "response_text", "tool_arguments"}.isdisjoint(capture)
            assert "synthetic" not in captures_csv
            depth_rows = list(csv.DictReader(io.StringIO(archive.read("session-depth.csv").decode("utf-8-sig"))))
            assert depth_rows[0]["avg_cost_usd"] == "0.25"
            assert depth_rows[1]["avg_cost_usd"] == ""

        # Adoption with day and month intervals
        for interval in ("day", "month"):
            resp = await client.post(
                "/api/v1/exports",
                json={"sections": ["adoption"], "adoption_interval": interval},
            )
            assert resp.status_code == 200

    assert spend_user_limits == [50_001]
    assert cache_user_limits == [50_001]
    assert adoption_intervals == ["week", "day", "month"]


async def test_exports_blank_unpriced_right_sizing_and_cache_savings():
    app = FastAPI()
    app.include_router(router)

    class Repo:
        async def get_app_settings(self, org):
            return {"settings": {"timezone": "UTC"}}

        async def get_spend_and_tokens(self, org, *, user_limit=50, **filters):
            return {"summary": {}, "daily": [], "by_model": [], "by_team": [], "top_users": []}

        async def get_deep_insights(self, org, *, section=None, **filters):
            return {
                "reasoning": {"by_model": []},
                "right_sizing": {
                    "candidates": [
                        {
                            "model": "claude-opus-4",
                            "agent_type": "claude_code",
                            "total_sessions": 10,
                            "short_sessions": 5,
                            "priced_short_sessions": 0,
                            "short_cost_usd": 0.0,
                            "estimated_monthly_savings_usd": 0.0,
                        },
                        {
                            "model": "claude-sonnet-4",
                            "agent_type": "claude_code",
                            "total_sessions": 10,
                            "short_sessions": 5,
                            "priced_short_sessions": 3,
                            "short_cost_usd": 12.5,
                            "estimated_monthly_savings_usd": 8.75,
                        },
                    ]
                },
            }

        async def get_cache_efficiency(self, org, *, user_limit=50, **filters):
            return {
                "summary": {
                    "cache_hit_ratio_pct": 60.0,
                    "estimated_savings_usd": 0.0,
                    "cache_read_tokens": 5000,
                    "priced_cache_reads": 0,
                    "cache_creation_tokens": 1000,
                    "uncached_input_tokens": 2000,
                },
                "daily": [],
                "by_user": [
                    {
                        "user_identifier": "unpriced@acme.dev",
                        "display_name": "Unpriced",
                        "team_name": "Core",
                        "cache_hit_ratio_pct": 60.0,
                        "estimated_savings_usd": 0.0,
                        "cache_read_tokens": 5000,
                        "priced_cache_reads": 0,
                        "total_prompt_tokens": 8000,
                    },
                    {
                        "user_identifier": "zero@acme.dev",
                        "display_name": "Zero",
                        "team_name": "Core",
                        "cache_hit_ratio_pct": 0.0,
                        "estimated_savings_usd": 0.0,
                        "cache_read_tokens": 0,
                        "priced_cache_reads": 0,
                        "total_prompt_tokens": 1000,
                    },
                ],
            }

    app.state.default_org_id = uuid4()
    app.state.analytics_repo = Repo()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        resp = await client.post("/api/v1/exports", json={"sections": ["spend", "cache"]})
    assert resp.status_code == 200
    with ZipFile(io.BytesIO(resp.content)) as archive:
        rs_rows = list(csv.DictReader(io.StringIO(archive.read("spend-right-sizing.csv").decode("utf-8-sig"))))
        assert rs_rows[0]["short_cost_usd"] == ""
        assert rs_rows[0]["estimated_monthly_savings_usd"] == ""
        assert rs_rows[1]["short_cost_usd"] == "12.5"
        assert rs_rows[1]["estimated_monthly_savings_usd"] == "8.75"

        cs_rows = list(csv.DictReader(io.StringIO(archive.read("cache-summary.csv").decode("utf-8-sig"))))
        assert cs_rows[0]["estimated_savings_usd"] == ""

        cd_rows = list(csv.DictReader(io.StringIO(archive.read("cache-developers.csv").decode("utf-8-sig"))))
        assert cd_rows[0]["estimated_savings_usd"] == ""
        assert cd_rows[1]["estimated_savings_usd"] == "0.0"


async def test_validation_guards_date_bounds_csv_import_user_patch_and_offset():
    app = FastAPI()
    app.include_router(router)

    class Repo:
        async def import_roster(self, org, rows, *, actor=None):
            return len(rows)

    app.state.default_org_id = uuid4()
    app.state.analytics_repo = Repo()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        # Custom date range >365 days -> 422
        too_wide = await client.get("/api/v1/spend?start_date=2025-01-01&end_date=2026-01-02")
        assert too_wide.status_code == 422

        # Extreme future/past dates (9999-12-31, 1999-12-31) -> 422 (never 500)
        extreme_hi = await client.get("/api/v1/spend?start_date=9999-12-31&end_date=9999-12-31")
        assert extreme_hi.status_code == 422
        extreme_lo = await client.get("/api/v1/spend?start_date=1999-12-31&end_date=2000-01-01")
        assert extreme_lo.status_code == 422

        # CSV import > 5 MiB -> 413
        oversized = await client.post(
            "/api/v1/seats/import",
            files={"file": ("big.csv", b"a" * (5 * 1024 * 1024 + 1), "text/csv")},
        )
        assert oversized.status_code == 413

        # CSV import negative / Inf / NaN / overflow -> 422
        for bad_cost in ("-5", "inf", "NaN", "1e20", "not-a-number"):
            csv_bytes = f"email,monthly_seat_cost\ndev@acme.dev,{bad_cost}\n".encode()
            resp = await client.post(
                "/api/v1/seats/import",
                files={"file": ("bad.csv", csv_bytes, "text/csv")},
            )
            assert resp.status_code == 422, f"Expected 422 for {bad_cost}, got {resp.status_code}"

        # UpdateUserRequest Inf / NaN / negative / overflow -> 422
        for bad_payload in (
            {"monthly_seat_cost": -1},
            {"monthly_seat_cost": "Infinity"},
            {"monthly_seat_cost": "NaN"},
            {"monthly_seat_cost": 1e20},
        ):
            resp = await client.patch("/api/v1/users/dev@acme.dev", json=bad_payload)
            assert resp.status_code == 422, f"Expected 422 for {bad_payload}, got {resp.status_code}"

        # Events offset > 1_000_000 -> 422
        bad_offset = await client.get("/api/v1/users/dev@acme.dev/events?offset=1000001")
        assert bad_offset.status_code == 422


async def test_changes_csv_exports_more_than_one_page_and_rejects_oversized_reports(monkeypatch):
    class Repo:
        async def get_app_settings(self, org):
            return {"settings": {"timezone": "UTC"}}

        async def get_audit_logs(self, org, *, limit, **_filters):
            return {"changes": [{"actor": "fixture", "action": "test"}] * min(limit, 501)}

    request = exports.ReportExportRequest(sections=["changes"])
    report = await exports.build_report_archive(Repo(), uuid4(), request, {"timezone": "UTC"})
    with ZipFile(io.BytesIO(report)) as archive:
        assert len(archive.read("changes.csv").splitlines()) == 502

    monkeypatch.setattr(exports, "MAX_REPORT_ROWS", 500)
    with pytest.raises(exports.ReportExportTooLarge):
        await exports.build_report_archive(Repo(), uuid4(), request, {"timezone": "UTC"})


async def test_developer_export_blanks_unpriced_cache_savings_and_neutralizes_formulas():
    class Repo:
        async def get_user_detail(self, org, developer_id, **filters):
            cov = {"reported": 0, "estimated": 0, "historical": 0, "unavailable": 2, "subscription": 0}
            return {
                "profile": {
                    "user_identifier": "=dev",
                    "display_name": "+Formula Dev",
                    "team_name": "@Core",
                    "is_licensed": False,
                    "monthly_seat_cost": 0.0,
                    "first_seen_at": "2026-11-01T00:00:00+00:00",
                    "last_seen_at": None,
                    "status": "dormant",
                },
                "summary": {
                    "total_cost_usd": 0.0,
                    "cost_coverage": cov,
                    "total_requests": 2,
                    "sessions": 1,
                    "active_hours": 0.2,
                    "active_time_source": "estimated",
                    "errors": 0,
                    "error_rate_pct": 0.0,
                    "avg_latency_ms": 0.0,
                    "tool_calls": 0,
                    "total_tokens": 500,
                    "input_tokens": 100,
                    "output_tokens": 50,
                    "cache_creation_tokens": 50,
                    "cache_read_tokens": 300,
                    "cache_hit_ratio_pct": 66.7,
                    "estimated_savings_usd": 0.0,
                    "priced_cache_reads": 0,
                },
                "daily": [],
                "by_model": [],
                "surfaces": [],
                "top_tools": [],
            }

    request = exports.ReportExportRequest(sections=["developer"], developer_id="=dev")
    archive_bytes = await exports.build_report_archive(
        Repo(), uuid4(), request, {"timezone": "Australia/Sydney", "default_dormant_days": 14}
    )
    with ZipFile(io.BytesIO(archive_bytes)) as archive:
        summary = next(csv.DictReader(io.StringIO(archive.read("developer-summary.csv").decode("utf-8-sig"))))
        assert summary["user_identifier"] == "'=dev"
        assert summary["display_name"] == "'+Formula Dev"
        assert summary["team_name"] == "'@Core"
        assert summary["total_cost_usd"] == ""
        assert summary["estimated_savings_usd"] == ""
        assert summary["first_seen_at"].endswith("+11:00")
