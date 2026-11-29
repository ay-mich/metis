from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from uuid import uuid4

import httpx
import pytest

from metis import __version__
from metis.analytics.repository import AnalyticsRepository
from metis.main import app


class _RecordingConn:
    def __init__(
        self,
        fetchrow_results: list | None = None,
        fetch_results: list | None = None,
    ) -> None:
        self._fetchrow_iter = iter(fetchrow_results or [])
        self._fetch_iter = iter(fetch_results or [])
        self.executed: list[tuple[str, tuple]] = []
        self.executemany_calls: list[tuple[str, list]] = []

    @asynccontextmanager
    async def transaction(self):
        yield

    async def fetchrow(self, query: str, *args):
        return next(self._fetchrow_iter)

    async def fetch(self, query: str, *args):
        return next(self._fetch_iter)

    async def execute(self, query: str, *args):
        self.executed.append((query, args))
        return "INSERT 0 1"

    async def executemany(self, query: str, records):
        self.executemany_calls.append((query, list(records)))


class _RecordingPool:
    def __init__(
        self,
        fetchrow_results: list | None = None,
        fetch_results: list | None = None,
    ) -> None:
        self.conn = _RecordingConn(fetchrow_results, fetch_results)

    @asynccontextmanager
    async def acquire(self, timeout: float | None = None):
        yield self.conn


class _DummyKeyCache:
    def __init__(self) -> None:
        self.invalidated = 0

    def invalidate(self) -> None:
        self.invalidated += 1


@pytest.mark.asyncio
async def test_get_audit_logs_returns_summary_actors_and_entries() -> None:
    now = datetime(2026, 11, 28, 12, 30, tzinfo=UTC)
    newer = datetime(2026, 11, 28, 14, 0, tzinfo=UTC)
    entry_id = uuid4()
    pool = _RecordingPool(
        fetch_results=[
            # main rows
            [
                {
                    "id": entry_id,
                    "occurred_at": now,
                    "actor": "admin",
                    "category": "account",
                    "action": "account.updated",
                    "entity_type": "seat",
                    "entity_id": "dev001@acme.dev",
                    "summary": 'Updated dev001@acme.dev: team "Core" → "Platform"',
                    "changes": json.dumps({"team_name": {"from": "Core", "to": "Platform"}}),
                }
            ],
            # summary_rows (unfiltered across categories)
            [
                {"category": "account", "cnt": 3, "latest_at": now},
                {"category": "provider", "cnt": 1, "latest_at": newer},
            ],
            # actor_rows
            [
                {"actor": "admin"},
                {"actor": "system (telemetry)"},
            ],
        ]
    )

    repo = AnalyticsRepository(pool)  # type: ignore[arg-type]
    result = await repo.get_audit_logs(
        uuid4(),
        days=30,
        start_date=date(2026, 11, 20),
        end_date=date(2026, 11, 28),
        category="account",
    )

    assert result["days"] == 9
    assert result["summary"]["total_changes"] == 4
    assert result["summary"]["by_category"]["account"] == 3
    assert result["summary"]["by_category"]["provider"] == 1
    assert result["summary"]["unique_actors"] == 2
    assert result["summary"]["latest_change_at"] == newer.isoformat()
    assert result["actors"] == ["admin", "system (telemetry)"]
    assert len(result["changes"]) == 1
    assert result["changes"][0]["id"] == str(entry_id)
    assert result["changes"][0]["changes"] == {"team_name": {"from": "Core", "to": "Platform"}}


@pytest.mark.asyncio
async def test_changes_endpoint_rejects_write_only_ingest_key() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        resp = await client.get(
            "/api/v1/changes",
            headers={"Authorization": "Bearer mt_live_secret_token"},
        )
        assert resp.status_code == 403


@pytest.mark.asyncio
async def test_auth_status_exposes_app_version() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        resp = await client.get("/api/v1/auth/status")
        assert resp.status_code == 200
        assert resp.json()["version"] == __version__


@pytest.mark.asyncio
async def test_update_user_profile_records_team_and_budget_audit_logs() -> None:
    now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
    pool = _RecordingPool(
        fetchrow_results=[
            # 1st PATCH: seat cost only -> categorized as "budget"
            {
                "user_identifier": "dev001@acme.dev",
                "display_name": "Alex Chen",
                "team_name": "Platform",
                "is_licensed": True,
                "monthly_seat_cost": 50.0,
                "first_seen_at": now,
                "last_seen_at": now,
                "is_dormant": False,
                "prev_display_name": "Alex Chen",
                "prev_team_name": "Platform",
                "prev_monthly_seat_cost": 30.0,
                "prev_is_licensed": True,
            },
            # 2nd PATCH: team label changed -> categorized as "account"
            {
                "user_identifier": "dev001@acme.dev",
                "display_name": "Alex Chen",
                "team_name": "Security",
                "is_licensed": True,
                "monthly_seat_cost": 50.0,
                "first_seen_at": now,
                "last_seen_at": now,
                "is_dormant": False,
                "prev_display_name": "Alex Chen",
                "prev_team_name": "Platform",
                "prev_monthly_seat_cost": 50.0,
                "prev_is_licensed": True,
            },
        ]
    )
    app.state.pool = pool
    app.state.analytics_repo = AnalyticsRepository(pool)  # type: ignore[arg-type]
    app.state.default_org_id = uuid4()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        r1 = await client.patch(
            "/api/v1/users/dev001@acme.dev",
            json={"monthly_seat_cost": 50},
            headers={"X-Metis-Actor": "alice"},
        )
        assert r1.status_code == 200

        r2 = await client.patch(
            "/api/v1/users/dev001@acme.dev",
            json={"team_name": "Security"},
        )
        assert r2.status_code == 200

    assert len(pool.conn.executed) == 2
    _, args1 = pool.conn.executed[0]
    assert args1[1] == "admin"
    assert args1[2] == "budget"
    assert args1[3] == "account.updated"
    assert "$30.00 → $50.00/mo" in args1[6]

    _, args2 = pool.conn.executed[1]
    assert args2[1] == "admin"
    assert args2[2] == "account"
    assert 'team "Platform" → "Security"' in args2[6]


@pytest.mark.asyncio
async def test_setup_preferences_records_provider_add_and_remove() -> None:
    pool = _RecordingPool(
        fetchrow_results=[
            # prev_org
            {"enabled_agents": ["claude_code", "cursor"], "onboarding_completed": True},
            # updated row
            {"enabled_agents": ["claude_code", "codex"], "onboarding_completed": True},
        ]
    )
    app.state.pool = pool
    app.state.analytics_repo = AnalyticsRepository(pool)  # type: ignore[arg-type]
    app.state.default_org_id = uuid4()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        resp = await client.put(
            "/api/v1/setup/preferences",
            json={"enabled_agents": ["claude_code", "codex"]},
        )
        assert resp.status_code == 200

    assert len(pool.conn.executed) == 2
    actions = [(args[2], args[3], args[5], args[6]) for _, args in pool.conn.executed]
    assert ("provider", "provider.added", "codex", 'Added provider "OpenAI Codex"') in actions
    assert ("provider", "provider.removed", "cursor", 'Removed provider "Cursor"') in actions


@pytest.mark.asyncio
async def test_ingest_key_lifecycle_records_audit_logs() -> None:
    now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
    key_id = uuid4()
    pool = _RecordingPool(
        fetchrow_results=[
            # POST /keys
            {"id": key_id, "created_at": now, "expires_at": now},
            # PATCH /keys/{id}
            {
                "id": key_id,
                "name": "CI Key Renamed",
                "default_team": "Platform",
                "key_prefix": "mt_live_test01",
                "prev_name": "CI Key",
                "prev_default_team": None,
            },
            # DELETE /keys/{id}
            {"name": "CI Key Renamed", "key_prefix": "mt_live_test01"},
        ]
    )
    app.state.pool = pool
    app.state.analytics_repo = AnalyticsRepository(pool)  # type: ignore[arg-type]
    app.state.key_cache = _DummyKeyCache()
    app.state.default_org_id = uuid4()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        c = await client.post("/api/v1/keys", json={"name": "CI Key"})
        assert c.status_code == 200

        u = await client.patch(
            f"/api/v1/keys/{key_id}",
            json={"name": "CI Key Renamed", "default_team": "Platform"},
        )
        assert u.status_code == 200

        d = await client.delete(f"/api/v1/keys/{key_id}")
        assert d.status_code == 200

    assert len(pool.conn.executed) == 3
    recorded_actions = [args[3] for _, args in pool.conn.executed]
    assert recorded_actions == ["api_key.created", "api_key.updated", "api_key.revoked"]
