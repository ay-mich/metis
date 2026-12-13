from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import ValidationError

from metis.analytics.repository import AnalyticsRepository
from metis.config import Settings, settings
from metis.main import app
from metis.usage_telemetry import (
    ALLOWED_ROUTE_GROUPS,
    SCHEMA_VERSION,
    UsageTelemetryClient,
    _format_state_row,
    bucket_seat_count,
    build_milestone_payload,
    resolve_telemetry_policy,
)


def _clear_env_blockers(monkeypatch) -> None:
    for var in ("DO_NOT_TRACK", "CI", "GITHUB_ACTIONS", "PYTEST_CURRENT_TEST"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(settings, "metis_telemetry_enabled", None)
    monkeypatch.setattr(settings, "metis_telemetry_endpoint", "https://us.i.posthog.com/i/v0/e/")
    monkeypatch.setattr(settings, "metis_telemetry_posthog_key", "phc_test_key_only")


class _TelemetryFakeConn:
    """In-memory asyncpg stand-in simulating instance_telemetry_state and aggregate queries."""

    def __init__(self, state_store: dict, *, jsonb_as_str: bool = False) -> None:
        self.state = state_store
        self.jsonb_as_str = jsonb_as_str
        self.audit_rows: list[tuple] = []
        self.milestone_updates: int = 0
        self.tenant_aggregate_queries: list[UUID] = []

    def _serialize_state(self) -> dict:
        row = dict(self.state)
        if self.jsonb_as_str and isinstance(row.get("milestones_sent"), dict):
            row["milestones_sent"] = json.dumps(row["milestones_sent"])
        return row

    @asynccontextmanager
    async def transaction(self):
        yield

    async def execute(self, query: str, *args):
        if "INSERT INTO instance_telemetry_state" in query:
            return "INSERT 0 0"
        if "INSERT INTO audit_logs" in query:
            self.audit_rows.append(args)
            return "INSERT 0 1"
        return "OK"

    async def fetchrow(self, query: str, *args):
        if "WITH recent_stats AS" in query:
            org_id = args[0]
            self.tenant_aggregate_queries.append(org_id)
            return {
                "active_providers": list(self.state.get("org_providers", {}).get(org_id, [])),
                "active_seats_count": self.state.get("org_seats", {}).get(org_id, 0),
                "has_live_telemetry": org_id in self.state.get("orgs_with_telemetry", set()),
                "has_report_import": org_id in self.state.get("orgs_with_imports", set()),
            }
        if "FROM instance_telemetry_state" in query:
            return self._serialize_state()
        if "UPDATE instance_telemetry_state" in query and "telemetry_enabled_override = $1" in query:
            self.state["telemetry_enabled_override"] = args[0]
            if args[1] and self.state["prompt_dismissed_at"] is None:
                self.state["prompt_dismissed_at"] = datetime.now(UTC)
            self.state["updated_at"] = datetime.now(UTC)
            return self._serialize_state()
        if "UPDATE instance_telemetry_state" in query and "milestones_sent" in query:
            self.milestone_updates += 1
            milestone, ts = args[0], args[1]
            if milestone in self.state["milestones_sent"]:
                return None
            self.state["milestones_sent"][milestone] = ts
            self.state["updated_at"] = datetime.now(UTC)
            return self._serialize_state()
        if "UPDATE instance_telemetry_state" in query and "last_heartbeat_at" in query:
            last_hb = self.state["last_heartbeat_at"]
            now = datetime.now(UTC)
            if last_hb is not None and last_hb >= now - timedelta(hours=23):
                return None
            self.state["last_heartbeat_at"] = now
            self.state["updated_at"] = now
            return self._serialize_state()
        return None

    async def fetchval(self, query: str, *args):
        if "UPDATE instance_telemetry_state" in query and "COALESCE(instance_id, gen_random_uuid())" in query:
            if self.state["instance_id"] is None:
                self.state["instance_id"] = uuid4()
            return self.state["instance_id"]
        if "FROM ingest_keys" in query:
            return self.state.get("has_ingest_key", False)
        return None

    async def fetch(self, query: str, *args):
        if "FROM organizations" in query:
            demo_org_id = args[0]
            return [
                {"id": org["id"]}
                for org in self.state.get("organizations", [])
                if org["slug"] != "demo"
                and org.get("plan_tier") != "demo"
                and (demo_org_id is None or org["id"] != demo_org_id)
            ]
        if "FROM platform_workspace_http_hourly" in query:
            org_ids = set(args[0])
            totals: dict[str, int] = {}
            for row in self.state.get("http_rows", []):
                if row["org_id"] in org_ids:
                    totals[row["route_group"]] = totals.get(row["route_group"], 0) + row["request_count"]
            return [{"route_group": k, "total_requests": v} for k, v in totals.items()]
        return []


class _TelemetryFakePool:
    def __init__(self, state_store: dict | None = None, *, jsonb_as_str: bool = False) -> None:
        self.state = state_store if state_store is not None else {
            "instance_id": None,
            "installed_at": datetime.now(UTC) - timedelta(hours=5),
            "telemetry_enabled_override": None,
            "prompt_dismissed_at": None,
            "milestones_sent": {},
            "last_heartbeat_at": None,
            "updated_at": datetime.now(UTC),
            "organizations": [],
            "org_providers": {},
            "org_seats": {},
            "http_rows": [],
            "has_ingest_key": False,
            "orgs_with_telemetry": set(),
            "orgs_with_imports": set(),
        }
        self.conn = _TelemetryFakeConn(self.state, jsonb_as_str=jsonb_as_str)

    @asynccontextmanager
    async def acquire(self):
        yield self.conn


def test_settings_empty_telemetry_flag_normalizes_to_none() -> None:
    parsed = Settings(metis_telemetry_enabled="")  # type: ignore[arg-type]
    assert parsed.metis_telemetry_enabled is None


@pytest.mark.parametrize(
    "endpoint",
    [
        "",
        "   ",
        "https://us.i.posthog.com/i/v0/e/",
        "https://telemetry.internal:8443/capture",
    ],
)
def test_settings_telemetry_endpoint_allows_empty_or_https(endpoint: str) -> None:
    parsed = Settings(metis_telemetry_endpoint=endpoint)
    assert parsed.metis_telemetry_endpoint == endpoint.strip()


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://us.i.posthog.com/i/v0/e/",
        "ftp://example.com/telemetry",
        "https://",
        "https://user:secret@us.i.posthog.com/i/v0/e/",
        "/relative/path",
    ],
)
def test_settings_telemetry_endpoint_rejects_non_https_or_invalid(endpoint: str) -> None:
    with pytest.raises(ValidationError, match="HTTPS URL"):
        Settings(metis_telemetry_endpoint=endpoint)


@pytest.mark.parametrize(
    ("raw_milestones", "expected"),
    [
        (
            '{"instance_installed": "2026-12-10T00:00:00+00:00", "unknown_event": "x"}',
            ["instance_installed"],
        ),
        (
            {"first_ingest_key_created": "2026-12-10T01:00:00+00:00", "instance_installed": "2026-12-10T00:00:00+00:00"},
            ["first_ingest_key_created", "instance_installed"],
        ),
        ("not-json", []),
        ('["instance_installed"]', []),
        (None, []),
    ],
)
def test_format_state_row_decodes_jsonb_str_and_dict(raw_milestones: object, expected: list[str]) -> None:
    now = datetime(2026, 12, 10, 2, 0, tzinfo=UTC)
    row = {
        "instance_id": uuid4(),
        "installed_at": now,
        "telemetry_enabled_override": None,
        "prompt_dismissed_at": None,
        "milestones_sent": raw_milestones,
        "last_heartbeat_at": None,
    }
    formatted = _format_state_row(row)  # type: ignore[arg-type]
    assert formatted["milestones_sent"] == expected


def test_bucket_seat_count_ranges() -> None:
    assert bucket_seat_count(0) == "0"
    assert bucket_seat_count(1) == "1-5"
    assert bucket_seat_count(5) == "1-5"
    assert bucket_seat_count(6) == "6-20"
    assert bucket_seat_count(20) == "6-20"
    assert bucket_seat_count(21) == "21-100"
    assert bucket_seat_count(100) == "21-100"
    assert bucket_seat_count(101) == "100+"


@pytest.mark.parametrize(
    ("env_vars", "setting_override", "db_override", "expected_enabled", "expected_locked", "expected_reason"),
    [
        ({}, None, None, True, False, None),
        ({}, None, False, False, False, None),
        ({"DO_NOT_TRACK": "1"}, True, True, False, True, "do_not_track"),
        ({"DO_NOT_TRACK": "true"}, None, True, False, True, "do_not_track"),
        ({"CI": "true"}, True, True, False, True, "ci"),
        ({"GITHUB_ACTIONS": "1"}, True, True, False, True, "ci"),
        ({"PYTEST_CURRENT_TEST": "some_test"}, True, True, False, True, "pytest"),
        ({}, False, True, False, True, "env_disabled"),
        ({}, True, False, True, True, "env_enabled"),
    ],
)
def test_policy_precedence_and_env_locks(
    monkeypatch,
    env_vars: dict[str, str],
    setting_override: bool | None,
    db_override: bool | None,
    expected_enabled: bool,
    expected_locked: bool,
    expected_reason: str | None,
) -> None:
    _clear_env_blockers(monkeypatch)
    for k, v in env_vars.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(settings, "metis_telemetry_enabled", setting_override)

    policy = resolve_telemetry_policy(db_override)
    assert policy.effective_enabled is expected_enabled
    assert policy.env_locked is expected_locked
    assert policy.env_locked_reason == expected_reason


async def test_kill_switches_make_zero_outbound_calls_and_leave_instance_id_null(monkeypatch) -> None:
    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"status": 1})

    pool = _TelemetryFakePool()
    pool.state["telemetry_enabled_override"] = True
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = UsageTelemetryClient(pool, http_client=http_client)  # type: ignore[arg-type]

        # 1. PYTEST_CURRENT_TEST active (default pytest env)
        await client.run_periodic_check()
        assert sent == []
        assert pool.state["instance_id"] is None

        # 2. DO_NOT_TRACK=1
        _clear_env_blockers(monkeypatch)
        monkeypatch.setenv("DO_NOT_TRACK", "1")
        await client.run_periodic_check()
        assert sent == []
        assert pool.state["instance_id"] is None

        # 3. METIS_TELEMETRY_ENABLED=false
        _clear_env_blockers(monkeypatch)
        monkeypatch.setattr(settings, "metis_telemetry_enabled", False)
        await client.run_periodic_check()
        assert sent == []
        assert pool.state["instance_id"] is None

        # 4. Unconfigured key
        _clear_env_blockers(monkeypatch)
        monkeypatch.setattr(settings, "metis_telemetry_posthog_key", "")
        await client.run_periodic_check()
        assert sent == []
        assert pool.state["instance_id"] is None


async def test_default_on_emits_milestones_and_deduplicates_heartbeat(monkeypatch) -> None:
    _clear_env_blockers(monkeypatch)
    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"status": 1})

    live_org = uuid4()
    demo_org = uuid4()
    pool = _TelemetryFakePool()
    pool.state.update({
        "organizations": [
            {"id": live_org, "slug": "default", "plan_tier": "self_hosted"},
            {"id": demo_org, "slug": "demo", "plan_tier": "demo"},
        ],
        "has_ingest_key": True,
        "orgs_with_telemetry": {live_org, demo_org},
        "orgs_with_imports": {demo_org},
        "org_providers": {
            live_org: ["claude_code", "unknown_agent_secret_name"],
            demo_org: ["codex", "cursor"],
        },
        "org_seats": {live_org: 8, demo_org: 120},
        "http_rows": [
            {"org_id": live_org, "route_group": "analytics_api", "request_count": 14},
            {"org_id": live_org, "route_group": "secret_unexpected_group", "request_count": 99},
            {"org_id": demo_org, "route_group": "analytics_api", "request_count": 5000},
        ],
    })

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = UsageTelemetryClient(
            pool,  # type: ignore[arg-type]
            demo_org_id=demo_org,
            http_client=http_client,
        )
        client.record_export(is_demo=False)
        client.record_export(is_demo=True)
        client.record_report_import(is_demo=True)

        await client.run_periodic_check()
        # Second check within 23h must NOT duplicate milestones or daily_heartbeat
        await client.run_periodic_check()

    events = [item["event"] for item in sent]
    assert events == [
        "instance_installed",
        "first_ingest_key_created",
        "first_live_telemetry_received",
        "daily_heartbeat",
    ]
    assert isinstance(pool.state["instance_id"], UUID)

    heartbeat = sent[-1]
    assert heartbeat["api_key"] == "phc_test_key_only"
    assert heartbeat["distinct_id"] == str(pool.state["instance_id"])
    props = heartbeat["properties"]
    assert props["$process_person_profile"] is False
    assert props["$geoip_disable"] is True
    assert props["schema_version"] == SCHEMA_VERSION
    assert set(props.keys()) == {
        "$process_person_profile",
        "$geoip_disable",
        "schema_version",
        "metis_version",
        "environment",
        "milestones",
        "usage_24h",
    }
    assert set(props["environment"].keys()) == {
        "deployment_mode",
        "auth_mode",
        "ingest_backend",
        "os",
        "arch",
        "demo_mode",
    }
    assert props["milestones"] == {
        "has_ingest_key": True,
        "has_live_telemetry": True,
        "has_report_import": False,
    }
    usage = props["usage_24h"]
    # Demo providers ("codex", "cursor") and unknown provider excluded
    assert usage["active_providers"] == ["claude_code"]
    # Demo 120 seats excluded -> 8 -> "6-20"
    assert usage["active_seats_bucket"] == "6-20"
    assert set(usage["route_groups"].keys()) == set(ALLOWED_ROUTE_GROUPS)
    assert usage["route_groups"]["analytics_api"] == 14
    assert usage["exports_count"] == 1
    assert usage["imports_count"] == 0
    # Counters reset after successful heartbeat
    assert client._exports_24h == 0
    # Single CTE query per live org per _collect_aggregates() call:
    # 1st run_periodic_check() -> _collect_aggregates() + maybe_send_heartbeat() -> build_heartbeat_payload() (2)
    # 2nd run_periodic_check() -> _collect_aggregates(), heartbeat skipped (1)
    assert pool.conn.tenant_aggregate_queries == [live_org, live_org, live_org]


async def test_jsonb_string_milestones_prevent_repeat_db_writes_across_ticks(monkeypatch) -> None:
    _clear_env_blockers(monkeypatch)
    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"status": 1})

    live_org = uuid4()
    pool = _TelemetryFakePool(jsonb_as_str=True)
    pool.state.update({
        "organizations": [{"id": live_org, "slug": "default", "plan_tier": "self_hosted"}],
        "has_ingest_key": True,
        "orgs_with_telemetry": {live_org},
        "orgs_with_imports": {live_org},
    })

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = UsageTelemetryClient(pool, http_client=http_client)  # type: ignore[arg-type]
        await client.run_periodic_check()
        first_tick_updates = pool.conn.milestone_updates
        assert first_tick_updates == 4

        # Simulate hourly tick with asyncpg returning milestones_sent as a JSON string
        await client.run_periodic_check()
        assert pool.conn.milestone_updates == first_tick_updates
        assert [item["event"] for item in sent] == [
            "instance_installed",
            "first_ingest_key_created",
            "first_live_telemetry_received",
            "first_report_imported",
            "daily_heartbeat",
        ]


async def test_post_event_hardens_http_client_and_blocks_redirects(monkeypatch) -> None:
    _clear_env_blockers(monkeypatch)
    pool = _TelemetryFakePool()
    captured_kwargs: list[dict] = []

    class _FakeAsyncClient:
        def __init__(self, **kwargs) -> None:
            captured_kwargs.append(kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args) -> None:
            return None

        async def post(self, _url: str, **_kwargs) -> httpx.Response:
            return httpx.Response(200, json={"status": 1})

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)
    client = UsageTelemetryClient(pool)  # type: ignore[arg-type]
    assert await client._post_event({"event": "daily_heartbeat"}) is True
    assert captured_kwargs == [
        {"timeout": 3.0, "trust_env": False, "follow_redirects": False}
    ]

    # Non-HTTPS endpoint mutated in runtime settings must not send
    monkeypatch.setattr(settings, "metis_telemetry_endpoint", "http://insecure.example.com/e/")
    assert await client._post_event({"event": "daily_heartbeat"}) is False
    assert len(captured_kwargs) == 1


async def test_post_event_does_not_follow_redirects_with_injected_client(monkeypatch) -> None:
    _clear_env_blockers(monkeypatch)
    pool = _TelemetryFakePool()
    requested_urls: list[str] = []

    def redirect_handler(request: httpx.Request) -> httpx.Response:
        requested_urls.append(str(request.url))
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(redirect_handler)) as http_client:
        client = UsageTelemetryClient(pool, http_client=http_client)  # type: ignore[arg-type]
        assert await client._post_event({"event": "daily_heartbeat"}) is False
        assert requested_urls == ["https://us.i.posthog.com/i/v0/e/"]


async def test_silent_resilience_on_network_errors_and_5xx(monkeypatch) -> None:
    _clear_env_blockers(monkeypatch)
    pool = _TelemetryFakePool()

    def timeout_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    async with httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler)) as http_client:
        client = UsageTelemetryClient(pool, http_client=http_client)  # type: ignore[arg-type]
        assert await client.emit_milestone("instance_installed") is False

    def server_error_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "unavailable"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(server_error_handler)) as http_client:
        client = UsageTelemetryClient(pool, http_client=http_client)  # type: ignore[arg-type]
        assert await client.maybe_send_heartbeat() is False


def test_build_milestone_payload_strict_allowlist() -> None:
    installed = datetime(2026, 12, 10, 0, 0, tzinfo=UTC)
    now = datetime(2026, 12, 10, 4, 30, tzinfo=UTC)
    payload = build_milestone_payload(uuid4(), "first_ingest_key_created", installed, now=now, redact_api_key=True)
    assert payload["api_key"] == "<configured>"
    assert payload["properties"]["$process_person_profile"] is False
    assert payload["properties"]["$geoip_disable"] is True
    assert payload["properties"]["hours_since_install"] == 4.5
    with pytest.raises(ValueError, match="Unsupported telemetry milestone"):
        build_milestone_payload(uuid4(), "arbitrary_event", installed)


async def test_telemetry_api_endpoints_opt_out_lock_preview_and_demo_guard(monkeypatch) -> None:
    _clear_env_blockers(monkeypatch)
    org_id, demo_id = uuid4(), uuid4()
    pool = _TelemetryFakePool()
    pool.state["organizations"] = [{"id": org_id, "slug": "default", "plan_tier": "self_hosted"}]
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    monkeypatch.setattr(app.state, "analytics_repo", AnalyticsRepository(pool), raising=False)  # type: ignore[arg-type]
    monkeypatch.setattr(app.state, "default_org_id", org_id, raising=False)
    monkeypatch.setattr(app.state, "demo_org_id", demo_id, raising=False)
    monkeypatch.setattr(
        app.state,
        "usage_telemetry",
        UsageTelemetryClient(pool, demo_org_id=demo_id),  # type: ignore[arg-type]
        raising=False,
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        # Initial state: default ON, notice banner visible
        initial = await client.get("/api/v1/system/telemetry")
        assert initial.status_code == 200
        body = initial.json()
        assert body["effective_enabled"] is True
        assert body["show_notice_banner"] is True
        assert body["env_locked"] is False

        # Preview redacts api_key and matches heartbeat schema
        preview = await client.get("/api/v1/system/telemetry-preview")
        assert preview.status_code == 200
        preview_json = preview.json()
        assert preview_json["payload"]["api_key"] == "<configured>"
        assert preview_json["payload"]["event"] == "daily_heartbeat"
        assert preview_json["payload"]["properties"]["$process_person_profile"] is False

        # Opt out via UI toggle -> hides banner + records 1 audit log
        disabled = await client.put("/api/v1/system/telemetry", json={"enabled": False})
        assert disabled.status_code == 200
        assert disabled.json()["effective_enabled"] is False
        assert disabled.json()["show_notice_banner"] is False

        # Repeat opt-out -> no duplicate audit log
        repeated = await client.put("/api/v1/system/telemetry", json={"enabled": False})
        assert repeated.status_code == 200
        assert len(pool.conn.audit_rows) == 1

        # Env lock returns 409 on UI toggle change
        monkeypatch.setattr(settings, "metis_telemetry_enabled", False)
        locked = await client.put("/api/v1/system/telemetry", json={"enabled": True})
        assert locked.status_code == 409

        # Demo workspace is read-only / restricted
        demo_get = await client.get("/api/v1/system/telemetry", headers={"X-Metis-Workspace": "demo"})
        assert demo_get.status_code == 200
        assert demo_get.json()["can_manage"] is False
        demo_put = await client.put(
            "/api/v1/system/telemetry",
            json={"enabled": False},
            headers={"X-Metis-Workspace": "demo"},
        )
        assert demo_put.status_code == 403
        demo_preview = await client.get(
            "/api/v1/system/telemetry-preview",
            headers={"X-Metis-Workspace": "demo"},
        )
        assert demo_preview.status_code == 403
