from __future__ import annotations

import json
from contextlib import asynccontextmanager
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

    @asynccontextmanager
    async def transaction(self):
        yield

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

        async def update_app_settings(self, _org_id, updates, org_name=None, *, connection=None):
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

        async def get_seat_utilization(self, _org_id, **kwargs):
            return {"summary": {"dormant_threshold_days": kwargs["dormant_days"]}, "seats": []}

        async def get_user_detail(self, _org_id, user_identifier, **kwargs):
            return {"profile": {"user_identifier": user_identifier}, "dormant_days": kwargs["dormant_days"]}

    app.state.analytics_repo = _FakeRepo()
    app.state.default_org_id = org_id
    app.state.demo_org_id = uuid4()
    app.state.pool = _FakePool(_FakeConn())
    return TestClient(app), audit_entries


def test_settings_endpoints_validate_timezone_and_record_audit_log(monkeypatch) -> None:
    async def fake_rate(currency: str):
        return {"currency": currency, "rate_per_usd": 1.5, "as_of": "2026-11-27"}

    monkeypatch.setattr("metis.analytics.router.get_display_exchange_rate", fake_rate)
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
    assert body["display_exchange_rate"] == {
        "currency": "AUD",
        "rate_per_usd": 1.5,
        "as_of": "2026-11-27",
    }
    assert len(audit_entries) == 1
    assert audit_entries[0]["action"] == "settings.updated"
    assert audit_entries[0]["changes"]["timezone"] == {"from": "UTC", "to": "Australia/Sydney"}

    # No-op save does not spam the audit log
    noop_res = client.put("/api/v1/settings", json={"timezone": "Australia/Sydney"})
    assert noop_res.status_code == 200
    assert len(audit_entries) == 1


def test_currency_override_is_validated_and_audited(monkeypatch) -> None:
    async def unavailable_rate(_currency: str):
        return None

    monkeypatch.setattr("metis.analytics.router.get_display_exchange_rate", unavailable_rate)
    client, audit_entries = _build_test_client({"timezone": "Australia/Sydney"})
    result = client.get("/api/v1/settings").json()
    assert result["settings"]["display_currency"] == "auto"
    assert result["display_exchange_rate"] is None
    assert client.put("/api/v1/settings", json={"display_currency": "CHF"}).status_code == 422

    for currency in ("USD", "AUD", "EUR", "GBP", "CAD", "NZD", "SGD", "JPY"):
        res = client.put("/api/v1/settings", json={"display_currency": currency})
        assert res.status_code == 200
        assert res.json()["settings"]["display_currency"] == currency

    assert audit_entries[0]["changes"] == {"display_currency": {"from": "auto", "to": "USD"}}
    assert audit_entries[-1]["changes"] == {"display_currency": {"from": "SGD", "to": "JPY"}}


def test_currency_fx_fetch_behavior_org_name_validation_and_dormant_days_365(monkeypatch) -> None:
    fx_calls: list[str] = []
    rates = {
        "AUD": 1.52,
        "EUR": 0.91,
        "GBP": 0.78,
        "CAD": 1.38,
        "NZD": 1.66,
        "SGD": 1.34,
        "JPY": 152.5,
    }

    async def counting_rate(currency: str):
        fx_calls.append(currency)
        return {"currency": currency, "rate_per_usd": rates[currency], "as_of": "2026-11-27"}

    monkeypatch.setattr("metis.analytics.router.get_display_exchange_rate", counting_rate)

    # 1. display_currency="AUD" under UTC fetches FX
    client_utc, _ = _build_test_client({"timezone": "UTC", "display_currency": "AUD"})
    res_aud = client_utc.get("/api/v1/settings")
    assert res_aud.status_code == 200
    assert res_aud.json()["display_exchange_rate"] == {
        "currency": "AUD",
        "rate_per_usd": 1.52,
        "as_of": "2026-11-27",
    }
    assert fx_calls == ["AUD"]

    # 2. display_currency="EUR" and "JPY" under UTC fetch FX for the chosen currency
    res_eur = client_utc.put("/api/v1/settings", json={"display_currency": "EUR"})
    assert res_eur.status_code == 200
    assert res_eur.json()["display_exchange_rate"] == {
        "currency": "EUR",
        "rate_per_usd": 0.91,
        "as_of": "2026-11-27",
    }
    res_jpy = client_utc.put("/api/v1/settings", json={"display_currency": "JPY"})
    assert res_jpy.status_code == 200
    assert res_jpy.json()["display_exchange_rate"] == {
        "currency": "JPY",
        "rate_per_usd": 152.5,
        "as_of": "2026-11-27",
    }
    assert fx_calls == ["AUD", "EUR", "JPY"]

    # 3. display_currency="USD" under Australia/Sydney skips FX
    client_syd, _ = _build_test_client({"timezone": "Australia/Sydney", "display_currency": "USD"})
    res_usd = client_syd.get("/api/v1/settings")
    assert res_usd.status_code == 200
    assert res_usd.json()["display_exchange_rate"] is None
    assert fx_calls == ["AUD", "EUR", "JPY"]

    # 4. Whitespace-only org_name is rejected with 422
    blank_org = client_utc.put("/api/v1/settings", json={"org_name": "   "})
    assert blank_org.status_code == 422

    # 5. dormant_days=365 is accepted on /seats and /users/{id}
    seats_res = client_utc.get("/api/v1/seats?dormant_days=365")
    assert seats_res.status_code == 200
    assert seats_res.json()["summary"]["dormant_threshold_days"] == 365

    user_res = client_utc.get("/api/v1/users/dev001@acme.dev?dormant_days=365")
    assert user_res.status_code == 200
    assert user_res.json()["dormant_days"] == 365


def test_locale_setting_is_validated_and_audited(monkeypatch) -> None:
    async def unavailable_rate(_currency: str):
        return None

    monkeypatch.setattr("metis.analytics.router.get_display_exchange_rate", unavailable_rate)
    client, audit_entries = _build_test_client({"timezone": "Australia/Sydney"})

    get_res = client.get("/api/v1/settings").json()
    assert get_res["settings"]["locale"] == "auto"

    # Unsupported locale is rejected
    assert client.put("/api/v1/settings", json={"locale": "xx-YY"}).status_code == 422

    # Valid locale persists and logs audit diff
    put_res = client.put("/api/v1/settings", json={"locale": "en-AU"})
    assert put_res.status_code == 200
    assert put_res.json()["settings"]["locale"] == "en-AU"
    assert audit_entries[0]["changes"] == {"locale": {"from": "auto", "to": "en-AU"}}


def test_seats_and_user_detail_default_dormant_days_from_workspace_preferences() -> None:
    client, _ = _build_test_client({"default_dormant_days": 21})

    seats_default = client.get("/api/v1/seats")
    assert seats_default.status_code == 200
    assert seats_default.json()["summary"]["dormant_threshold_days"] == 21

    seats_override = client.get("/api/v1/seats?dormant_days=7")
    assert seats_override.status_code == 200
    assert seats_override.json()["summary"]["dormant_threshold_days"] == 7

    user_default = client.get("/api/v1/users/dev001@acme.dev")
    assert user_default.status_code == 200
    assert user_default.json()["dormant_days"] == 21

    user_override = client.get("/api/v1/users/dev001@acme.dev?dormant_days=30")
    assert user_override.status_code == 200
    assert user_override.json()["dormant_days"] == 30


async def test_workspace_default_seat_cost_used_across_queries_import_and_discovery() -> None:
    from datetime import UTC, date, datetime
    from pathlib import Path

    from alembic.config import Config
    from alembic.script import ScriptDirectory

    from metis.ingest.worker import IngestWorker

    class _SeatDefaultConn:
        def __init__(self, *, fetchrow_results: list | None = None, fetch_results: list | None = None) -> None:
            self._fetchrow_iter = iter(fetchrow_results or [])
            self._fetch_iter = iter(fetch_results or [])
            self.fetchrow_calls: list[tuple[str, tuple]] = []
            self.fetch_calls: list[tuple[str, tuple]] = []
            self.executed: list[tuple[str, tuple]] = []

        async def fetchrow(self, query: str, *args):
            self.fetchrow_calls.append((query, args))
            return next(self._fetchrow_iter, None)

        async def fetch(self, query: str, *args):
            self.fetch_calls.append((query, args))
            return next(self._fetch_iter, [])

        async def fetchval(self, query: str, *args):
            return None

        async def execute(self, query: str, *args):
            self.executed.append((query, args))
            return "INSERT 0 1"

        @asynccontextmanager
        async def transaction(self):
            yield

    class _SeatDefaultPool:
        def __init__(self, conn: _SeatDefaultConn) -> None:
            self._conn = conn

        @asynccontextmanager
        async def acquire(self, timeout: float | None = None):
            yield self._conn

    # 1. get_seat_utilization SQL uses default_seat_cost_usd in _effective_seat_fee_select
    seats_conn = _SeatDefaultConn(fetch_results=[[]])
    seats_repo = AnalyticsRepository(_SeatDefaultPool(seats_conn))  # type: ignore[arg-type]
    await seats_repo.get_seat_utilization(uuid4(), days=30, dormant_days=14)
    seats_sql = seats_conn.fetch_calls[0][0]
    assert "AS default_seat_cost_usd" in seats_sql
    assert "ELSE wsm.default_seat_cost_usd" in seats_sql

    # 2. get_user_detail fallback (un-materialized user) uses default_seat_cost_usd (including 0.0)
    today = date(2026, 12, 16)
    for configured_cost in (35.0, 0.0):
        detail_conn = _SeatDefaultConn(
            fetchrow_results=[
                None,  # no seats row
                {
                    "user_identifier": "unmat@acme.dev",
                    "team_name": "Platform",
                    "first_day": today,
                    "last_day": today,
                    "has_provider_subs": False,
                    "default_seat_cost_usd": configured_cost,
                    "provider_seat_cost": 0.0,
                    "matched_sub_count": 0,
                    "provider_subscriptions": "[]",
                },
                {
                    "cost_requests": 0,
                    "reported_cost_count": 0,
                    "estimated_cost_count": 0,
                    "historical_cost_count": 0,
                    "subscription_cost_count": 0,
                    "total_cost_usd": 0.0,
                    "total_requests": 0,
                    "errors": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cache_read_tokens": 0,
                    "cache_creation_tokens": 0,
                    "active_time_seconds": 0.0,
                    "tool_calls": 0,
                    "estimated_savings_usd": 0.0,
                    "priced_cache_reads": 0,
                    "total_cache_reads": 0,
                    "latency_samples": 0,
                    "latency_sum_ms": 0.0,
                    "avg_latency_ms": 0.0,
                },
                {
                    "total_cost_usd": 0.0,
                    "total_requests": 0,
                    "input_tokens": 0,
                    "cache_read_tokens": 0,
                    "cache_creation_tokens": 0,
                    "active_time_seconds": 0.0,
                },
                {
                    "curr_sessions": 0,
                    "prev_sessions": 0,
                    "avg_latency_ms": 0.0,
                },
            ],
            fetch_results=[[], [], [], [], [], [], []],
        )
        detail_repo = AnalyticsRepository(_SeatDefaultPool(detail_conn))  # type: ignore[arg-type]
        detail = await detail_repo.get_user_detail(uuid4(), "unmat@acme.dev", days=30, dormant_days=14)
        assert detail is not None
        assert detail["profile"]["monthly_seat_cost"] == configured_cost
        assert detail["profile"]["seat_cost_source"] == "workspace_default"

    # 3. import_roster defaults zero/unset monthly_seat_cost to org default_seat_cost_usd while keeping override=False
    import_conn = _SeatDefaultConn()
    import_repo = AnalyticsRepository(_SeatDefaultPool(import_conn))  # type: ignore[arg-type]
    changed = await import_repo.import_roster(
        uuid4(),
        [{"email": "new@acme.dev", "team_name": "Core"}],
        enforce_seat_limit=False,
    )
    assert changed == 1
    import_sql, import_args = import_conn.executed[0]
    assert "AS default_seat_cost_usd" in import_sql
    assert "WHEN imported.seat_cost::numeric(10, 2) > 0 THEN imported.seat_cost::numeric(10, 2)" in import_sql
    assert "ELSE org_defaults.default_seat_cost_usd" in import_sql
    assert "(imported.seat_cost::numeric(10, 2) > 0)" in import_sql
    assert len(import_args) == 5

    # 4. update_user_profile fallback insert writes and returns default_seat_cost_usd
    now = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)
    profile_conn = _SeatDefaultConn(
        fetchrow_results=[
            None,
            {
                "first_day": today,
                "last_day": today,
                "has_provider_subs": False,
                "default_seat_cost_usd": 35.0,
                "provider_seat_cost": 0.0,
                "matched_sub_count": 0,
                "provider_subscriptions": "[]",
            },
            {
                "user_identifier": "newdev@acme.dev",
                "display_name": "newdev@acme.dev",
                "team_name": "Core",
                "is_licensed": True,
                "monthly_seat_cost": 35.0,
                "custom_seat_cost_override": False,
                "first_seen_at": now,
                "last_seen_at": now,
                "is_dormant": False,
            },
        ]
    )
    profile_repo = AnalyticsRepository(_SeatDefaultPool(profile_conn))  # type: ignore[arg-type]
    profile = await profile_repo.update_user_profile(
        uuid4(), "newdev@acme.dev", is_licensed=True, is_licensed_set=True
    )
    assert profile is not None
    assert profile["monthly_seat_cost"] == 35.0
    assert profile["seat_cost_source"] == "workspace_default"
    insert_args = profile_conn.fetchrow_calls[2][1]
    assert insert_args[5] == 35.0

    # 5. IngestWorker._write_seats populates monthly_seat_cost from organizations.app_settings
    org_id = uuid4()
    worker_conn = _SeatDefaultConn(
        fetch_results=[
            [{"org_id": org_id, "user_identifier": "ping@acme.dev"}],
            [{"org_id": org_id, "user_identifier": "ping@acme.dev"}],
        ]
    )
    worker = IngestWorker(_SeatDefaultPool(worker_conn))  # type: ignore[arg-type]
    await worker._write_seats(
        worker_conn,  # type: ignore[arg-type]
        {(org_id, "ping@acme.dev"): [None, "Core", now, now]},
    )
    worker_insert_sql, worker_insert_args = worker_conn.fetch_calls[1]
    assert "monthly_seat_cost" in worker_insert_sql
    assert "o.default_seat_cost_usd" in worker_insert_sql
    assert "LEFT JOIN metis_worker_seat_defaults o ON o.id = input.org_id" in worker_insert_sql
    assert len(worker_insert_args) == 7

    # 6. Migration 0037 grants worker read/insert access cleanly on linear head
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    script = ScriptDirectory.from_config(cfg)
    assert len(script.get_heads()) == 1
    assert script.get_revision("0037_worker_seat_default_cost") is not None
