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
            {"name": "Test", "app_settings": {}},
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
            {"name": "Test", "app_settings": {}},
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


@pytest.mark.asyncio
async def test_bulk_seat_license_reclamation_records_audit_log_and_enforces_seat_limit(monkeypatch) -> None:
    from metis.cloud.billing import SeatLimitExceededError
    from metis.config import settings

    org = uuid4()
    other_org = uuid4()
    seats: dict[tuple, dict] = {
        (org, "dev1@acme.dev"): {
            "user_identifier": "dev1@acme.dev",
            "team_name": "Core",
            "monthly_seat_cost": 30.0,
            "custom_seat_cost_override": False,
            "is_licensed": True,
        },
        (org, "dev2@acme.dev"): {
            "user_identifier": "dev2@acme.dev",
            "team_name": "Platform",
            "monthly_seat_cost": 30.0,
            "custom_seat_cost_override": False,
            "is_licensed": True,
        },
        (other_org, "dev1@acme.dev"): {
            "user_identifier": "dev1@acme.dev",
            "team_name": "Other",
            "monthly_seat_cost": 30.0,
            "custom_seat_cost_override": False,
            "is_licensed": True,
        },
    }
    seat_limit: int | None = 1

    class _BulkLicenseConn:
        def __init__(self) -> None:
            self.audits: list[tuple] = []

        @asynccontextmanager
        async def transaction(self):
            yield

        async def execute(self, query: str, *args):
            if "INSERT INTO audit_logs" in query:
                self.audits.append(args)
                return "INSERT 0 1"
            return "OK"

        async def fetch(self, query: str, *args):
            if "FROM seats" in query and "FOR UPDATE" in query:
                req_org, ids = args[0], args[1]
                return [
                    dict(seats[(req_org, uid)])
                    for uid in sorted(ids)
                    if (req_org, uid) in seats
                ]
            if "UPDATE seats" in query:
                req_org, ids, team, cost, auto_price, licensed = args
                updated = []
                for uid in ids:
                    row = seats[(req_org, uid)]
                    changed = False
                    if team is not None and row["team_name"] != team:
                        row["team_name"] = team
                        changed = True
                    if auto_price and row["custom_seat_cost_override"]:
                        row["monthly_seat_cost"] = 0.0
                        row["custom_seat_cost_override"] = False
                        changed = True
                    elif cost is not None and (row["monthly_seat_cost"] != float(cost) or not row["custom_seat_cost_override"]):
                        row["monthly_seat_cost"] = float(cost)
                        row["custom_seat_cost_override"] = True
                        changed = True
                    if licensed is not None and row["is_licensed"] != licensed:
                        row["is_licensed"] = licensed
                        changed = True
                    if changed:
                        updated.append(dict(row))
                return updated
            return []

        async def fetchrow(self, query: str, *args):
            if "FROM org_subscriptions" in query:
                return {"plan": "starter", "status": "active", "seat_limit": seat_limit}
            return None

        async def fetchval(self, query: str, *args):
            if "SELECT COUNT(*) FROM seats" in query and "is_licensed = TRUE" in query:
                req_org = args[0]
                return sum(1 for (oid, _), row in seats.items() if oid == req_org and row["is_licensed"])
            return None

    conn = _BulkLicenseConn()

    class _BulkPool:
        @asynccontextmanager
        async def acquire(self):
            yield conn

    repo = AnalyticsRepository(_BulkPool())  # type: ignore[arg-type]

    # Reclaim both licenses in bulk
    changed = await repo.update_developer_seats(
        org,
        ["dev1@acme.dev", "dev2@acme.dev"],
        is_licensed=False,
        actor="admin@acme.dev",
    )
    assert changed == 2
    assert seats[(org, "dev1@acme.dev")]["is_licensed"] is False
    assert seats[(org, "dev2@acme.dev")]["is_licensed"] is False
    assert seats[(other_org, "dev1@acme.dev")]["is_licensed"] is True
    assert len(conn.audits) == 1
    assert conn.audits[0][1] == "admin@acme.dev"
    assert conn.audits[0][2] == "account"
    assert conn.audits[0][3] == "account.bulk_updated"
    diff = json.loads(conn.audits[0][-1])
    assert diff["is_licensed"] == {"from": True, "to": False}
    assert diff["affected_developers"] == {"from": None, "to": ["dev1@acme.dev", "dev2@acme.dev"]}

    # No-op repeat writes nothing and records no audit entry
    assert await repo.update_developer_seats(
        org,
        ["dev1@acme.dev", "dev2@acme.dev"],
        is_licensed=False,
        actor="admin@acme.dev",
    ) == 0
    assert len(conn.audits) == 1

    # Missing seat returns None and touches nothing
    assert await repo.update_developer_seats(
        org,
        ["dev1@acme.dev", "missing@acme.dev"],
        is_licensed=True,
        actor="admin@acme.dev",
    ) is None
    assert len(conn.audits) == 1

    # Enforces seat_limit when billing_enabled=True and restoring licenses exceeds cap
    monkeypatch.setattr(settings, "billing_enabled", True)
    with pytest.raises(SeatLimitExceededError) as exc_info:
        await repo.update_developer_seats(
            org,
            ["dev1@acme.dev", "dev2@acme.dev"],
            is_licensed=True,
            actor="admin@acme.dev",
        )
    assert exc_info.value.seat_limit == 1
    assert exc_info.value.requested_seats == 2
    assert seats[(org, "dev1@acme.dev")]["is_licensed"] is False
    assert len(conn.audits) == 1

    # Restoring within limit succeeds and audits is_licensed flip
    seat_limit = 5
    restored = await repo.update_developer_seats(
        org,
        ["dev1@acme.dev", "dev2@acme.dev"],
        is_licensed=True,
        actor="admin@acme.dev",
    )
    assert restored == 2
    assert len(conn.audits) == 2
    assert json.loads(conn.audits[1][-1])["is_licensed"] == {"from": False, "to": True}


@pytest.mark.asyncio
async def test_get_audit_logs_filters_by_entity_type_and_entity_id() -> None:
    org_id = uuid4()
    entry_id = uuid4()
    now = datetime(2026, 11, 28, 12, 30, tzinfo=UTC)
    pool = _RecordingPool(
        fetchval_results=[1],
        fetch_results=[
            [
                {
                    "id": entry_id,
                    "occurred_at": now,
                    "actor": "admin",
                    "category": "api_key",
                    "action": "api_key.updated",
                    "entity_type": "ingest_key",
                    "entity_id": "mt_live_key1",
                    "summary": 'Updated API key "CI Key"',
                    "changes": json.dumps({"name": {"from": "Old", "to": "CI Key"}}),
                }
            ],
            [{"category": "api_key", "cnt": 1, "latest_at": now}],
            [{"actor": "admin"}],
        ],
    )

    repo = AnalyticsRepository(pool)  # type: ignore[arg-type]
    result = await repo.get_audit_logs(
        org_id,
        days=30,
        entity_type="ingest_key",
        entity_id="mt_live_key1",
    )

    assert result["total"] == 1
    assert len(result["changes"]) == 1
    assert result["changes"][0]["entity_type"] == "ingest_key"
    assert result["changes"][0]["entity_id"] == "mt_live_key1"

    main_query, main_args = pool.conn.fetch_calls[0]
    assert "org_id = $1" in main_query
    assert "entity_type = $4" in main_query
    assert "entity_id = $5" in main_query
    assert main_args[0] == org_id
    assert main_args[3] == "ingest_key"
    assert main_args[4] == "mt_live_key1"


@pytest.mark.asyncio
async def test_changes_endpoint_passes_entity_filters_scoped_by_org(monkeypatch) -> None:
    org_id = uuid4()
    recorded: list[tuple[str, dict]] = []

    class _StubRepo:
        async def get_app_settings(self, org):
            return {"settings": {"timezone": "UTC"}}

        async def get_audit_logs(self, org, **kwargs):
            recorded.append((str(org), kwargs))
            return {
                "days": kwargs["days"],
                "total": 0,
                "limit": kwargs["limit"],
                "offset": kwargs["offset"],
                "summary": {
                    "total_changes": 0,
                    "by_category": {},
                    "unique_actors": 0,
                    "latest_change_at": None,
                },
                "actors": [],
                "changes": [],
            }

    monkeypatch.setattr(app.state, "analytics_repo", _StubRepo(), raising=False)
    monkeypatch.setattr(app.state, "default_org_id", org_id, raising=False)
    monkeypatch.setattr(app.state, "demo_org_id", uuid4(), raising=False)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        resp = await client.get(
            "/api/v1/changes",
            params={"entity_type": " seat ", "entity_id": " dev001@acme.dev "},
        )
        assert resp.status_code == 200

        blank_resp = await client.get(
            "/api/v1/changes",
            params={"entity_type": "   ", "entity_id": ""},
        )
        assert blank_resp.status_code == 200

    assert recorded[0][0] == str(org_id)
    assert recorded[0][1]["entity_type"] == "seat"
    assert recorded[0][1]["entity_id"] == "dev001@acme.dev"
    assert recorded[1][1]["entity_type"] is None
    assert recorded[1][1]["entity_id"] is None
