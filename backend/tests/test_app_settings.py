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
