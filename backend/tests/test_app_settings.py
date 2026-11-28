from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from metis.analytics.repository import (
    DEFAULT_APP_SETTINGS,
    AnalyticsRepository,
    normalize_app_settings,
)
from metis.analytics.router import router


class _FakeConn:
    def __init__(self, row: dict | None = None) -> None:
        self.row = row
        self.executed: list[tuple[str, tuple]] = []

    async def fetchrow(self, sql: str, *args):
        return self.row

    async def execute(self, sql: str, *args):
        self.executed.append((sql, args))
        return "UPDATE 1"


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


def test_normalize_app_settings_merges_defaults_and_json_string() -> None:
    assert normalize_app_settings(None) == DEFAULT_APP_SETTINGS
    merged = normalize_app_settings(json.dumps({"timezone": "Australia/Sydney", "time_format": "12h"}))
    assert merged["timezone"] == "Australia/Sydney"
    assert merged["time_format"] == "12h"
    assert merged["date_format"] == "iso"
    assert merged["cache_hit_target_pct"] == 70


async def test_repository_update_app_settings_returns_before_and_after() -> None:
    org_id = uuid4()
    conn = _FakeConn(row={"name": "Acme Corp", "app_settings": {"timezone": "UTC"}})
    repo = AnalyticsRepository(_FakePool(conn))  # type: ignore[arg-type]

    before, after = await repo.update_app_settings(
        org_id,
        updates={"timezone": "Australia/Sydney", "cache_hit_target_pct": 80},
        org_name="Acme ANZ",
    )

    assert before["org_name"] == "Acme Corp"
    assert before["settings"]["timezone"] == "UTC"
    assert after["org_name"] == "Acme ANZ"
    assert after["storage_timezone"] == "UTC"
    assert after["settings"]["timezone"] == "Australia/Sydney"
    assert after["settings"]["cache_hit_target_pct"] == 80
    assert len(conn.executed) == 1


def _build_test_client(initial_settings: dict | None = None):
    app = FastAPI()
    app.include_router(router)
    org_id = uuid4()
    audit_entries: list[dict] = []

    state = {
        "org_name": "Acme Corp",
        "storage_timezone": "UTC",
        "settings": normalize_app_settings(initial_settings),
    }

    class _FakeRepo:
        async def get_app_settings(self, _org_id):
            return {
                "org_name": state["org_name"],
                "storage_timezone": "UTC",
                "settings": dict(state["settings"]),
            }

        async def update_app_settings(self, _org_id, updates, org_name=None):
            before = {
                "org_name": state["org_name"],
                "storage_timezone": "UTC",
                "settings": dict(state["settings"]),
            }
            if org_name:
                state["org_name"] = org_name
            state["settings"].update(updates)
            after = {
                "org_name": state["org_name"],
                "storage_timezone": "UTC",
                "settings": dict(state["settings"]),
            }
            return before, after

        async def record_audit_log(self, **kwargs):
            audit_entries.append(kwargs)

    app.state.analytics_repo = _FakeRepo()
    app.state.default_org_id = org_id
    app.state.demo_org_id = uuid4()
    app.state.pool = SimpleNamespace()
    return TestClient(app), audit_entries


def test_settings_endpoints_validate_timezone_and_record_audit_log() -> None:
    client, audit_entries = _build_test_client()

    get_res = client.get("/api/v1/settings")
    assert get_res.status_code == 200
    assert get_res.json()["storage_timezone"] == "UTC"
    assert get_res.json()["settings"]["timezone"] == "UTC"

    # Invalid IANA timezone is rejected
    bad_res = client.put("/api/v1/settings", json={"timezone": "Mars/Olympus_Mons"})
    assert bad_res.status_code == 400
    assert len(audit_entries) == 0

    # Valid update persists and records structured audit diff
    ok_res = client.put(
        "/api/v1/settings",
        json={
            "timezone": "Australia/Sydney",
            "date_format": "dmy",
            "default_dormant_days": 21,
        },
    )
    assert ok_res.status_code == 200
    body = ok_res.json()
    assert body["settings"]["timezone"] == "Australia/Sydney"
    assert body["settings"]["date_format"] == "dmy"
    assert body["settings"]["default_dormant_days"] == 21
    assert len(audit_entries) == 1
    assert audit_entries[0]["action"] == "settings.updated"
    assert audit_entries[0]["changes"]["timezone"] == {"from": "UTC", "to": "Australia/Sydney"}

    # No-op save does not spam the audit log
    noop_res = client.put("/api/v1/settings", json={"timezone": "Australia/Sydney"})
    assert noop_res.status_code == 200
    assert len(audit_entries) == 1
