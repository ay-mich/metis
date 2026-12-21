from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import date
from uuid import uuid4

import httpx
import pytest

from metis.analytics.report_imports import (
    SOURCE_AGENTS,
    ReportImportValidationError,
    delete_report_import,
    get_report_import_summary,
    parse_report_import,
    store_report_import,
)
from metis.analytics.repository import AnalyticsRepository
from metis.config import settings
from metis.main import app


class _FakeConn:
    def __init__(self, *, fetch_results=None, fetchval_results=None) -> None:
        self._fetch_iter = iter(fetch_results or [])
        self._fetchval_iter = iter(fetchval_results or [])
        self.fetch_calls: list[tuple[str, tuple]] = []
        self.fetchval_calls: list[tuple[str, tuple]] = []
        self.execute_calls: list[tuple[str, tuple]] = []

    @asynccontextmanager
    async def transaction(self):
        yield

    async def fetch(self, query: str, *args):
        self.fetch_calls.append((query, args))
        return next(self._fetch_iter, [])

    async def fetchval(self, query: str, *args):
        self.fetchval_calls.append((query, args))
        return next(self._fetchval_iter, 0)

    async def execute(self, query: str, *args):
        self.execute_calls.append((query, args))
        return "INSERT 0 1"


class _FakePool:
    def __init__(self, conn: _FakeConn) -> None:
        self.conn = conn

    @asynccontextmanager
    async def acquire(self, timeout: float | None = None):
        yield self.conn


def test_openrouter_source_maps_to_openrouter_agent() -> None:
    assert SOURCE_AGENTS["openrouter"] == "openrouter"
    rows = parse_report_import(
        "billing",
        json.dumps([{"day": "2026-11-01", "source": "openrouter", "unit": "USD", "amount": "12.50"}]).encode(),
        uuid4(),
    )
    assert len(rows) == 1
    assert rows[0]["source"] == "openrouter"
    assert rows[0]["agent_type"] == "openrouter"


def test_parse_report_import_exposes_sanitized_row_and_field_errors() -> None:
    payload = json.dumps([
        {"day": "2026-11-01", "source": "openrouter", "unit": "USD", "amount": "1.00"},
        {"day": "2026-11-02", "source": "openrouter", "unit": "USD", "amount": "not-a-number", "secret_col": "top-secret-val"},
        {"day": "2099-01-01", "source": "openrouter", "unit": "USD", "amount": "2.00"},
    ]).encode()

    with pytest.raises(ReportImportValidationError) as exc_info:
        parse_report_import("billing", payload, uuid4())

    err = exc_info.value
    assert "top-secret-val" not in err.detail
    assert "not-a-number" not in err.detail
    assert [(e.row, e.field) for e in err.errors] == [(1, "amount"), (1, "secret_col")]
    assert "Row 2 (index 1)" in err.detail

    future_only = json.dumps([
        {"day": "2026-11-01", "source": "openrouter", "unit": "USD", "amount": "1.00"},
        {"day": "2099-01-01", "source": "openrouter", "unit": "USD", "amount": "2.00"},
    ]).encode()
    with pytest.raises(ReportImportValidationError) as future_exc:
        parse_report_import("billing", future_only, uuid4())
    assert [(e.row, e.field) for e in future_exc.value.errors] == [(1, "day")]


def test_parse_report_import_supports_csv_and_duplicate_row_errors() -> None:
    csv_payload = (
        b"day,source,measure,unit,amount,team_name\n"
        b"2026-11-01,openrouter,billed,USD,18.26,\n"
        b"2026-11-01,openrouter,billed,USD,19.00,\n"
    )
    with pytest.raises(ReportImportValidationError) as exc_info:
        parse_report_import("billing", csv_payload, uuid4(), content_format="csv")
    assert [(e.row, e.field) for e in exc_info.value.errors] == [(1, "day")]

    valid_csv = (
        b"day,source,unit,amount\n"
        b"2026-11-01,openrouter,USD,18.26\n"
    )
    parsed = parse_report_import("billing", valid_csv, uuid4(), content_format="csv")
    assert parsed[0]["agent_type"] == "openrouter"
    assert parsed[0]["measure"] == "billed"


async def test_store_report_import_identifies_unknown_team_row() -> None:
    org_id = uuid4()
    conn = _FakeConn(fetch_results=[[{"team_name": "Platform"}]])
    rows = parse_report_import(
        "billing",
        json.dumps([
            {"day": "2026-11-01", "source": "openrouter", "unit": "USD", "amount": "1.00", "team_name": "Platform"},
            {"day": "2026-11-02", "source": "openrouter", "unit": "USD", "amount": "2.00", "team_name": "NoSuchTeam"},
        ]).encode(),
        org_id,
    )
    with pytest.raises(ReportImportValidationError) as exc_info:
        await store_report_import(conn, org_id, "billing", rows)  # type: ignore[arg-type]
    assert "NoSuchTeam" not in exc_info.value.detail
    assert [(e.row, e.field) for e in exc_info.value.errors] == [(1, "team_name")]


async def test_get_and_delete_report_import_helpers_scope_by_org_and_filters() -> None:
    org_id = uuid4()
    conn = _FakeConn(
        fetch_results=[
            [
                {
                    "day": date(2026, 11, 1),
                    "source": "openrouter",
                    "agent_type": "openrouter",
                    "team_name": "",
                    "row_count": 2,
                    "measures": ["billed"],
                    "units": ["USD"],
                    "total_rows": 2,
                }
            ]
        ],
        fetchval_results=[2],
    )
    summary = await get_report_import_summary(conn, org_id, "billing")  # type: ignore[arg-type]
    assert summary == {
        "dataset": "billing",
        "total_rows": 2,
        "batches": [
            {
                "day": "2026-11-01",
                "source": "openrouter",
                "kind": None,
                "agent_type": "openrouter",
                "team_name": "",
                "row_count": 2,
                "measures": ["billed"],
                "units": ["USD"],
            }
        ],
    }

    deleted = await delete_report_import(
        conn, org_id, "billing", day=date(2026, 11, 1), source="openrouter", team_name=""
    )  # type: ignore[arg-type]
    assert deleted == 2
    del_sql, del_args = conn.fetchval_calls[0]
    assert "DELETE FROM provider_report_values" in del_sql
    assert del_args == (org_id, "billing", date(2026, 11, 1), "openrouter", "")


async def test_report_import_endpoints_return_row_errors_summary_and_delete_audit(monkeypatch) -> None:
    org_id, demo_id = uuid4(), uuid4()
    conn = _FakeConn(
        fetch_results=[
            [
                {
                    "day": date(2026, 11, 1),
                    "source": "openrouter",
                    "agent_type": "openrouter",
                    "team_name": "",
                    "row_count": 1,
                    "measures": ["billed"],
                    "units": ["USD"],
                    "total_rows": 1,
                }
            ]
        ],
        fetchval_results=[1],
    )
    pool = _FakePool(conn)
    monkeypatch.setattr(settings, "deployment_mode", "local")
    monkeypatch.setattr(settings, "auth_mode", "none")
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    monkeypatch.setattr(app.state, "analytics_repo", AnalyticsRepository(pool), raising=False)  # type: ignore[arg-type]
    monkeypatch.setattr(app.state, "default_org_id", org_id, raising=False)
    monkeypatch.setattr(app.state, "demo_org_id", demo_id, raising=False)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        bad = await client.post(
            "/api/v1/report-import/billing",
            json=[{"day": "2026-11-01", "source": "openrouter", "unit": "USD", "amount": "bad", "prompt": "secret"}],
        )
        assert bad.status_code == 422
        assert "secret" not in bad.text and "bad" not in bad.text
        assert {e["field"] for e in bad.json()["errors"]} == {"amount", "prompt"}

        summary = await client.get("/api/v1/report-import/billing")
        assert summary.status_code == 200
        assert summary.json()["batches"][0]["agent_type"] == "openrouter"

        demo_del = await client.delete("/api/v1/report-import/billing", headers={"X-Metis-Workspace": "demo"})
        assert demo_del.status_code == 403

        deleted = await client.delete("/api/v1/report-import/billing?day=2026-11-01&source=openrouter&team_name=")
        assert deleted.status_code == 200
        assert deleted.json() == {"deleted": 1}

    audit_calls = [args for q, args in conn.execute_calls if "INSERT INTO audit_logs" in q]
    assert len(audit_calls) == 1
    assert audit_calls[0][0] == org_id
    assert audit_calls[0][3] == "report.deleted"
    assert audit_calls[0][5] == "billing"


async def test_delivery_summary_delete_and_csv_endpoint(monkeypatch) -> None:
    org_id, demo_id = uuid4(), uuid4()
    conn = _FakeConn(
        fetch_results=[
            [
                {
                    "day": date(2026, 11, 1),
                    "source": "pull_request",
                    "kind": "pull_request",
                    "agent_type": "github_copilot",
                    "team_name": "",
                    "row_count": 3,
                    "total_rows": 3,
                }
            ]
        ],
        fetchval_results=[1, 3],
    )
    pool = _FakePool(conn)
    monkeypatch.setattr(settings, "deployment_mode", "local")
    monkeypatch.setattr(settings, "auth_mode", "none")
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    monkeypatch.setattr(app.state, "analytics_repo", AnalyticsRepository(pool), raising=False)  # type: ignore[arg-type]
    monkeypatch.setattr(app.state, "default_org_id", org_id, raising=False)
    monkeypatch.setattr(app.state, "demo_org_id", demo_id, raising=False)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        csv_resp = await client.post(
            "/api/v1/report-import/billing",
            content=b"day,source,unit,amount\n2026-11-01,openrouter,USD,4.50\n",
            headers={"Content-Type": "text/csv"},
        )
        assert csv_resp.status_code == 200
        assert csv_resp.json() == {"processed": 1, "changed": 1}

        delivery_summary = await client.get("/api/v1/report-import/delivery")
        assert delivery_summary.status_code == 200
        assert delivery_summary.json()["batches"][0]["kind"] == "pull_request"

        delivery_del = await client.delete(
            "/api/v1/report-import/delivery?day=2026-11-01&kind=pull_request&agent_type=github_copilot&team_name="
        )
        assert delivery_del.status_code == 200
        assert delivery_del.json() == {"deleted": 3}

    del_sql, del_args = conn.fetchval_calls[1]
    assert "DELETE FROM delivery_report_events" in del_sql
    assert del_args == (org_id, date(2026, 11, 1), "pull_request", "github_copilot", "")
