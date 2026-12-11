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
        fetchval_results: list | None = None,
    ) -> None:
        self._fetchrow_iter = iter(fetchrow_results or [])
        self._fetch_iter = iter(fetch_results or [])
        self._fetchval_iter = iter(fetchval_results or [])
        self.executed: list[tuple[str, tuple]] = []
        self.fetchrow_calls: list[tuple[str, tuple]] = []
        self.fetch_calls: list[tuple[str, tuple]] = []
        self.executemany_calls: list[tuple[str, list]] = []

    @asynccontextmanager
    async def transaction(self):
        yield

    async def fetchrow(self, query: str, *args):
        self.fetchrow_calls.append((query, args))
        return next(self._fetchrow_iter)

    async def fetch(self, query: str, *args):
        self.fetch_calls.append((query, args))
        return next(self._fetch_iter)

    async def fetchval(self, query: str, *args):
        return next(self._fetchval_iter)

    async def execute(self, query: str, *args):
        self.executed.append((query, args))
        return "INSERT 0 1"

    async def executemany(self, query: str, records):
        self.executemany_calls.append((query, list(records)))


async def test_pricing_rule_audit_records_only_actual_workspace_changes(monkeypatch) -> None:
    org, demo = uuid4(), uuid4()
    old = {
        "agent_type": "codex", "model_pattern": "example-price",
        "billing_mode": "per_token", "input_per_1m": 3.0, "output_per_1m": 4.0,
        "cache_write_per_1m": 3.0, "cache_read_per_1m": 0.3, "replacement_model": None,
    }
    conn = _RecordingConn([None, old, old, old])

    class Pool:
        @asynccontextmanager
        async def acquire(self):
            yield conn

    pool = Pool()
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    monkeypatch.setattr(app.state, "analytics_repo", AnalyticsRepository(pool), raising=False)
    monkeypatch.setattr(app.state, "default_org_id", org, raising=False)
    monkeypatch.setattr(app.state, "demo_org_id", demo, raising=False)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        first = await client.put("/api/v1/pricing", json=old)
        repeated = await client.put("/api/v1/pricing", json=old)
        forbidden = await client.put("/api/v1/pricing", json=old, headers={"X-Metis-Workspace": "demo"})
    assert first.status_code == repeated.status_code == 200
    assert forbidden.status_code == 403
    audit = [args for query, args in conn.executed if "INSERT INTO audit_logs" in query]
    assert len(audit) == 1
    assert audit[0][0] == org and audit[0][3] == "pricing.created"
    assert audit[0][5] == "codex/example-price"
    assert json.loads(audit[0][-1])["input_per_1m"] == {"from": None, "to": 3.0}


class _RecordingPool:
    def __init__(
        self,
        fetchrow_results: list | None = None,
        fetch_results: list | None = None,
        fetchval_results: list | None = None,
    ) -> None:
        self.conn = _RecordingConn(fetchrow_results, fetch_results, fetchval_results)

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
        fetchval_results=[3],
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
        limit=50,
        offset=10,
    )

    assert result["days"] == 9
    assert result["total"] == 3
    assert result["limit"] == 50
    assert result["offset"] == 10
    assert result["summary"]["total_changes"] == 4
    assert result["summary"]["by_category"]["account"] == 3
    assert result["summary"]["by_category"]["provider"] == 1
    assert result["summary"]["unique_actors"] == 2
    assert result["summary"]["latest_change_at"] == newer.isoformat()
    assert result["actors"] == ["admin", "system (telemetry)"]
    assert len(result["changes"]) == 1
    assert result["changes"][0]["id"] == str(entry_id)
    assert result["changes"][0]["changes"] == {"team_name": {"from": "Core", "to": "Platform"}}
    main_query, main_args = pool.conn.fetch_calls[0]
    assert "OFFSET" in main_query
    assert main_args[-2:] == (50, 10)


@pytest.mark.asyncio
async def test_update_seat_fallback_insert_preserves_unset_fields_on_conflict() -> None:
    now = datetime(2026, 11, 28, 12, 30, tzinfo=UTC)
    pool = _RecordingPool(
        fetchrow_results=[
            None,  # initial UPDATE finds no row yet
            {"first_day": date(2026, 11, 1), "last_day": date(2026, 11, 28)},  # fallback stats
            {
                "user_identifier": "dev@acme.dev",
                "display_name": "Dev Name",
                "team_name": "Platform",
                "is_licensed": True,
                "monthly_seat_cost": 39.0,
                "first_seen_at": now,
                "last_seen_at": now,
                "is_dormant": False,
            },
        ]
    )
    repo = AnalyticsRepository(pool)  # type: ignore[arg-type]
    profile = await repo.update_user_profile(
        uuid4(),
        "dev@acme.dev",
        is_licensed=True,
        is_licensed_set=True,
    )
    assert profile is not None
    assert profile["is_licensed"] is True
    insert_query, insert_args = pool.conn.fetchrow_calls[2]
    assert "CASE WHEN $10::boolean THEN EXCLUDED.display_name ELSE seats.display_name END" in insert_query
    assert "CASE WHEN $11::boolean THEN EXCLUDED.team_name ELSE seats.team_name END" in insert_query
    assert "CASE WHEN $12::boolean THEN EXCLUDED.is_licensed ELSE seats.is_licensed END" in insert_query
    assert "WHEN $13::boolean THEN EXCLUDED.monthly_seat_cost" in insert_query
    assert "ELSE seats.monthly_seat_cost" in insert_query
    assert insert_args[-5:] == (False, False, True, False, False)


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


@pytest.mark.asyncio
async def test_privacy_mode_update_records_audit_log_and_invalidates_key_cache() -> None:
    pool = _RecordingPool(
        fetchrow_results=[
            {
                "enabled_agents": ["claude_code"],
                "onboarding_completed": True,
                "privacy_mode": "privacy_first",
                "content_retention_days": 14,
            },
            {
                "enabled_agents": ["claude_code"],
                "onboarding_completed": True,
                "privacy_mode": "full_capture",
                "content_retention_days": 7,
            },
        ]
    )
    cache = _DummyKeyCache()
    app.state.pool = pool
    app.state.analytics_repo = AnalyticsRepository(pool)  # type: ignore[arg-type]
    app.state.key_cache = cache
    app.state.default_org_id = uuid4()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        resp = await client.put(
            "/api/v1/setup/preferences",
            json={
                "enabled_agents": ["claude_code"],
                "privacy_mode": "full_capture",
                "content_retention_days": 7,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["privacy_mode"] == "full_capture"
        assert body["content_retention_days"] == 7

    assert cache.invalidated == 1
    assert len(pool.conn.executed) == 1
    args = pool.conn.executed[0][1]
    assert args[2] == "system"
    assert args[3] == "privacy.updated"
    diff = json.loads(args[-1])
    assert diff["privacy_mode"] == {"from": "privacy_first", "to": "full_capture"}
    assert diff["content_retention_days"] == {"from": 14, "to": 7}


@pytest.mark.asyncio
async def test_usage_telemetry_toggle_records_audit_log_only_on_change(monkeypatch) -> None:
    from metis.config import settings
    from metis.usage_telemetry import UsageTelemetryClient

    for var in ("DO_NOT_TRACK", "CI", "GITHUB_ACTIONS", "PYTEST_CURRENT_TEST"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(settings, "metis_telemetry_enabled", None)
    monkeypatch.setattr(settings, "metis_telemetry_endpoint", "https://us.i.posthog.com/i/v0/e/")
    monkeypatch.setattr(settings, "metis_telemetry_posthog_key", "phc_test_key_only")

    now = datetime.now(UTC)
    initial_row = {
        "instance_id": None,
        "installed_at": now,
        "telemetry_enabled_override": None,
        "prompt_dismissed_at": None,
        "milestones_sent": {},
        "last_heartbeat_at": None,
    }
    updated_row = {
        **initial_row,
        "telemetry_enabled_override": False,
        "prompt_dismissed_at": now,
    }
    pool = _RecordingPool(
        fetchrow_results=[
            initial_row,
            updated_row,
            updated_row,
            updated_row,
        ]
    )
    org_id = uuid4()
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    monkeypatch.setattr(app.state, "analytics_repo", AnalyticsRepository(pool), raising=False)  # type: ignore[arg-type]
    monkeypatch.setattr(app.state, "default_org_id", org_id, raising=False)
    monkeypatch.setattr(app.state, "demo_org_id", uuid4(), raising=False)
    monkeypatch.setattr(app.state, "usage_telemetry", UsageTelemetryClient(pool), raising=False)  # type: ignore[arg-type]

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        first = await client.put("/api/v1/system/telemetry", json={"enabled": False})
        assert first.status_code == 200
        assert first.json()["effective_enabled"] is False

        noop = await client.put("/api/v1/system/telemetry", json={"enabled": False})
        assert noop.status_code == 200

    assert len(pool.conn.executed) == 1
    args = pool.conn.executed[0][1]
    assert args[2] == "system"
    assert args[3] == "telemetry.updated"
    assert json.loads(args[-1]) == {"usage_telemetry_enabled": {"from": True, "to": False}}
