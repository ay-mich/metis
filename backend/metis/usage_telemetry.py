"""Anonymous, opt-out product usage telemetry for Metis (backend-only).

Sends coarse instance-level adoption milestones and daily aggregate heartbeats
to PostHog's HTTP Capture API without person profiles, GeoIP enrichment, or any
workspace, user, or prompt identifiers. Completely separate from local admin
observability in ``metis.platform_telemetry``.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import asyncpg
import httpx

from metis import __version__
from metis.config import settings
from metis.ingest.providers import PROVIDER_SPECS
from metis.tenant import control_connection, tenant_connection

logger = logging.getLogger("metis.usage_telemetry")

SCHEMA_VERSION = 1
_REQUEST_TIMEOUT_SEC = 3.0
_DEFAULT_STARTUP_DELAY_SEC = 30.0
_DEFAULT_CHECK_INTERVAL_SEC = 3600.0
_TRUTHY_ENV_VALUES = frozenset({"1", "true", "yes"})

ALLOWED_MILESTONES = frozenset({
    "instance_installed",
    "first_ingest_key_created",
    "first_live_telemetry_received",
    "first_report_imported",
})

ALLOWED_ROUTE_GROUPS = (
    "analytics_api",
    "auth_api",
    "health",
    "installer",
    "other",
    "otlp_logs",
    "otlp_metrics",
    "otlp_traces",
    "static_ui",
    "system_api",
)

ALLOWED_PROVIDERS = frozenset(PROVIDER_SPECS.keys())


@dataclass(frozen=True)
class TelemetryPolicy:
    effective_enabled: bool
    env_locked: bool
    env_locked_reason: str | None


def _is_env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in _TRUTHY_ENV_VALUES


def resolve_telemetry_policy(db_override: bool | None) -> TelemetryPolicy:
    """Resolve effective telemetry state and whether environment controls lock the UI toggle."""
    if _is_env_truthy("DO_NOT_TRACK"):
        return TelemetryPolicy(False, True, "do_not_track")
    if _is_env_truthy("CI") or _is_env_truthy("GITHUB_ACTIONS"):
        return TelemetryPolicy(False, True, "ci")
    if os.environ.get("PYTEST_CURRENT_TEST", "").strip():
        return TelemetryPolicy(False, True, "pytest")
    if not settings.metis_telemetry_endpoint.strip() or not settings.metis_telemetry_posthog_key.strip():
        return TelemetryPolicy(False, True, "unconfigured")
    if settings.metis_telemetry_enabled is False:
        return TelemetryPolicy(False, True, "env_disabled")
    if settings.metis_telemetry_enabled is True:
        return TelemetryPolicy(True, True, "env_enabled")
    effective = True if db_override is None else bool(db_override)
    return TelemetryPolicy(effective, False, None)


def bucket_seat_count(count: int) -> str:
    """Quantize seat counts into coarse buckets to prevent workspace size fingerprinting."""
    if count <= 0:
        return "0"
    if count <= 5:
        return "1-5"
    if count <= 20:
        return "6-20"
    if count <= 100:
        return "21-100"
    return "100+"


def build_environment_metadata() -> dict[str, Any]:
    """Return strictly allowlisted deployment metadata for telemetry payloads."""
    return {
        "deployment_mode": settings.deployment_mode,
        "auth_mode": settings.auth_mode,
        "ingest_backend": settings.ingest_backend,
        "os": platform.system().lower() or "unknown",
        "arch": platform.machine().lower() or "unknown",
        "demo_mode": bool(settings.metis_demo_mode),
    }


def _api_key_value(*, redact_api_key: bool) -> str:
    configured = bool(settings.metis_telemetry_posthog_key.strip())
    if redact_api_key:
        return "<configured>" if configured else "<unconfigured>"
    return settings.metis_telemetry_posthog_key.strip()


def build_milestone_payload(
    instance_id: UUID | str,
    event_name: str,
    installed_at: datetime,
    *,
    now: datetime | None = None,
    redact_api_key: bool = False,
) -> dict[str, Any]:
    """Build a PostHog capture payload for a one-time installation or activation milestone."""
    if event_name not in ALLOWED_MILESTONES:
        raise ValueError(f"Unsupported telemetry milestone: {event_name}")
    current = (now or datetime.now(UTC)).astimezone(UTC)
    installed = installed_at.astimezone(UTC)
    hours_since_install = round(max(0.0, (current - installed).total_seconds() / 3600.0), 2)
    return {
        "api_key": _api_key_value(redact_api_key=redact_api_key),
        "event": event_name,
        "distinct_id": str(instance_id),
        "timestamp": current.isoformat(),
        "properties": {
            "$process_person_profile": False,
            "$geoip_disable": True,
            "schema_version": SCHEMA_VERSION,
            "metis_version": __version__,
            "hours_since_install": hours_since_install,
            "environment": build_environment_metadata(),
        },
    }


def _decode_milestones_sent(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        try:
            decoded = json.loads(raw)
            return decoded if isinstance(decoded, dict) else {}
        except ValueError:
            return {}
    if isinstance(raw, Mapping):
        return dict(raw)
    return {}


def _format_state_row(row: asyncpg.Record) -> dict[str, Any]:
    db_override = row["telemetry_enabled_override"]
    policy = resolve_telemetry_policy(db_override)
    prompt_dismissed = row["prompt_dismissed_at"] is not None
    last_heartbeat = row["last_heartbeat_at"]
    milestones_sent = _decode_milestones_sent(row["milestones_sent"])
    return {
        "can_manage": True,
        "effective_enabled": policy.effective_enabled,
        "ui_override": db_override,
        "env_locked": policy.env_locked,
        "env_locked_reason": policy.env_locked_reason,
        "prompt_dismissed": prompt_dismissed,
        "show_notice_banner": (
            policy.effective_enabled
            and not policy.env_locked
            and db_override is None
            and not prompt_dismissed
        ),
        "instance_id": str(row["instance_id"]) if row["instance_id"] is not None else None,
        "installed_at": row["installed_at"].astimezone(UTC).isoformat(),
        "last_heartbeat_at": last_heartbeat.astimezone(UTC).isoformat() if last_heartbeat else None,
        "milestones_sent": sorted(k for k in milestones_sent if k in ALLOWED_MILESTONES),
        "endpoint_configured": bool(
            settings.metis_telemetry_endpoint.strip()
            and settings.metis_telemetry_posthog_key.strip()
        ),
    }


class UsageTelemetryClient:
    """Background emitter and preference store for anonymous Metis product telemetry."""

    def __init__(
        self,
        pool: asyncpg.Pool,
        *,
        demo_org_id: UUID | None = None,
        http_client: httpx.AsyncClient | None = None,
        startup_delay_seconds: float = _DEFAULT_STARTUP_DELAY_SEC,
        check_interval_seconds: float = _DEFAULT_CHECK_INTERVAL_SEC,
    ) -> None:
        self._pool = pool
        self._demo_org_id = demo_org_id
        self._http_client = http_client
        self._startup_delay_seconds = max(0.0, startup_delay_seconds)
        self._check_interval_seconds = max(1.0, check_interval_seconds)
        self._exports_24h = 0
        self._imports_24h = 0
        self._loop_task: asyncio.Task | None = None
        self._pending_tasks: set[asyncio.Task] = set()
        self._stop_event = asyncio.Event()

    def set_demo_org_id(self, demo_org_id: UUID | None) -> None:
        self._demo_org_id = demo_org_id

    def record_export(self, *, is_demo: bool = False) -> None:
        if not is_demo:
            self._exports_24h += 1

    def record_report_import(self, *, is_demo: bool = False) -> None:
        if not is_demo:
            self._imports_24h += 1

    async def _fetch_state_row(self, conn: asyncpg.Connection) -> asyncpg.Record:
        row = await conn.fetchrow(
            """
            SELECT instance_id, installed_at, telemetry_enabled_override,
                   prompt_dismissed_at, milestones_sent, last_heartbeat_at
            FROM instance_telemetry_state
            WHERE id = 1
            """
        )
        if row is not None:
            return row
        await conn.execute("INSERT INTO instance_telemetry_state (id) VALUES (1) ON CONFLICT (id) DO NOTHING")
        return await conn.fetchrow(
            """
            SELECT instance_id, installed_at, telemetry_enabled_override,
                   prompt_dismissed_at, milestones_sent, last_heartbeat_at
            FROM instance_telemetry_state
            WHERE id = 1
            """
        )

    async def get_state(self) -> dict[str, Any]:
        async with control_connection(self._pool, transaction=True) as conn:
            row = await self._fetch_state_row(conn)
        return _format_state_row(row)

    async def update_preference(
        self,
        *,
        enabled: bool | None = None,
        dismiss_prompt: bool = False,
    ) -> tuple[dict[str, Any], bool, bool]:
        async with control_connection(self._pool, transaction=True) as conn:
            current = await self._fetch_state_row(conn)
            prev_policy = resolve_telemetry_policy(current["telemetry_enabled_override"])
            if enabled is not None and prev_policy.env_locked:
                raise PermissionError(
                    f"Usage telemetry is locked by environment ({prev_policy.env_locked_reason})"
                )

            next_override = current["telemetry_enabled_override"] if enabled is None else enabled
            row = await conn.fetchrow(
                """
                UPDATE instance_telemetry_state
                SET telemetry_enabled_override = $1,
                    prompt_dismissed_at = CASE
                        WHEN $2::boolean THEN COALESCE(prompt_dismissed_at, now())
                        ELSE prompt_dismissed_at
                    END,
                    updated_at = now()
                WHERE id = 1
                RETURNING instance_id, installed_at, telemetry_enabled_override,
                          prompt_dismissed_at, milestones_sent, last_heartbeat_at
                """,
                next_override,
                dismiss_prompt or enabled is not None,
            )

        formatted = _format_state_row(row)
        return formatted, prev_policy.effective_enabled, formatted["effective_enabled"]

    async def ensure_instance_id(self) -> UUID:
        async with control_connection(self._pool, transaction=True) as conn:
            await self._fetch_state_row(conn)
            instance_id = await conn.fetchval(
                """
                UPDATE instance_telemetry_state
                SET instance_id = COALESCE(instance_id, gen_random_uuid()),
                    updated_at = CASE WHEN instance_id IS NULL THEN now() ELSE updated_at END
                WHERE id = 1
                RETURNING instance_id
                """
            )
        return instance_id

    async def _collect_aggregates(self) -> dict[str, Any]:
        route_groups = {group: 0 for group in ALLOWED_ROUTE_GROUPS}
        has_ingest_key = False
        has_live_telemetry = False
        has_report_import = False
        active_providers: set[str] = set()
        active_seats_count = 0

        async with control_connection(self._pool) as conn:
            org_rows = await conn.fetch(
                """
                SELECT id
                FROM organizations
                WHERE slug <> 'demo'
                  AND COALESCE(plan_tier, '') <> 'demo'
                  AND ($1::uuid IS NULL OR id <> $1::uuid)
                """,
                self._demo_org_id,
            )
            org_ids = [row["id"] for row in org_rows]
            if org_ids:
                has_ingest_key = bool(
                    await conn.fetchval(
                        "SELECT EXISTS(SELECT 1 FROM ingest_keys WHERE org_id = ANY($1::uuid[]))",
                        org_ids,
                    )
                )
                http_rows = await conn.fetch(
                    """
                    SELECT route_group, COALESCE(SUM(request_count), 0)::bigint AS total_requests
                    FROM platform_workspace_http_hourly
                    WHERE org_id = ANY($1::uuid[])
                      AND bucket_hour >= now() - interval '24 hours'
                    GROUP BY route_group
                    """,
                    org_ids,
                )
                for row in http_rows:
                    group = row["route_group"]
                    if group in route_groups:
                        route_groups[group] = int(row["total_requests"] or 0)

        for org_id in org_ids:
            async with tenant_connection(self._pool, org_id) as conn:
                row = await conn.fetchrow(
                    """
                    WITH recent_stats AS (
                        SELECT agent_type, user_identifier
                        FROM daily_user_stats
                        WHERE org_id = $1
                          AND day >= (now() AT TIME ZONE 'UTC')::date - 1
                    )
                    SELECT
                        COALESCE(
                            (
                                SELECT array_agg(DISTINCT agent_type)
                                FROM recent_stats
                                WHERE agent_type IS NOT NULL
                            ),
                            ARRAY[]::text[]
                        ) AS active_providers,
                        COALESCE(
                            (SELECT COUNT(DISTINCT user_identifier)::int FROM recent_stats),
                            0
                        ) AS active_seats_count,
                        EXISTS(
                            SELECT 1 FROM daily_user_stats WHERE org_id = $1
                        ) AS has_live_telemetry,
                        (
                            EXISTS(SELECT 1 FROM provider_report_values WHERE org_id = $1)
                            OR EXISTS(SELECT 1 FROM delivery_report_events WHERE org_id = $1)
                        ) AS has_report_import
                    """,
                    org_id,
                )
                if row is None:
                    continue
                for agent_type in row["active_providers"] or ():
                    if agent_type in ALLOWED_PROVIDERS:
                        active_providers.add(agent_type)
                active_seats_count += int(row["active_seats_count"] or 0)
                has_live_telemetry = has_live_telemetry or bool(row["has_live_telemetry"])
                has_report_import = has_report_import or bool(row["has_report_import"])

        return {
            "milestones": {
                "has_ingest_key": has_ingest_key,
                "has_live_telemetry": has_live_telemetry,
                "has_report_import": has_report_import,
            },
            "usage_24h": {
                "active_providers": sorted(active_providers),
                "active_seats_bucket": bucket_seat_count(active_seats_count),
                "route_groups": route_groups,
                "exports_count": self._exports_24h,
                "imports_count": self._imports_24h,
            },
        }

    async def build_heartbeat_payload(
        self,
        *,
        instance_id: UUID | str | None = None,
        now: datetime | None = None,
        redact_api_key: bool = False,
    ) -> dict[str, Any]:
        """Build the exact PostHog capture JSON payload for ``daily_heartbeat``."""
        current = (now or datetime.now(UTC)).astimezone(UTC)
        aggregates = await self._collect_aggregates()
        distinct_id = str(instance_id) if instance_id is not None else "<generated-on-send>"
        return {
            "api_key": _api_key_value(redact_api_key=redact_api_key),
            "event": "daily_heartbeat",
            "distinct_id": distinct_id,
            "timestamp": current.isoformat(),
            "properties": {
                "$process_person_profile": False,
                "$geoip_disable": True,
                "schema_version": SCHEMA_VERSION,
                "metis_version": __version__,
                "environment": build_environment_metadata(),
                "milestones": aggregates["milestones"],
                "usage_24h": aggregates["usage_24h"],
            },
        }

    async def _post_event(self, payload: dict[str, Any]) -> bool:
        endpoint = settings.metis_telemetry_endpoint.strip()
        api_key = settings.metis_telemetry_posthog_key.strip()
        if not endpoint or not api_key:
            return False
        parsed = urlsplit(endpoint)
        if parsed.scheme != "https" or not parsed.hostname:
            return False
        try:
            if self._http_client is not None:
                response = await self._http_client.post(
                    endpoint,
                    json=payload,
                    timeout=_REQUEST_TIMEOUT_SEC,
                    follow_redirects=False,
                )
            else:
                async with httpx.AsyncClient(
                    timeout=_REQUEST_TIMEOUT_SEC,
                    trust_env=False,
                    follow_redirects=False,
                ) as client:
                    response = await client.post(endpoint, json=payload)
            if 200 <= response.status_code < 300:
                return True
            logger.debug(
                "Anonymous usage telemetry endpoint returned HTTP %s for %s",
                response.status_code,
                payload.get("event"),
            )
            return False
        except Exception as exc:  # noqa: BLE001 — telemetry must never surface network errors
            logger.debug("Anonymous usage telemetry post skipped (%s): %s", payload.get("event"), exc)
            return False

    async def emit_milestone(self, milestone: str) -> bool:
        """Atomically record and emit a one-time milestone if telemetry is enabled."""
        if milestone not in ALLOWED_MILESTONES:
            raise ValueError(f"Unsupported telemetry milestone: {milestone}")
        if not resolve_telemetry_policy(True).effective_enabled:
            return False
        state = await self.get_state()
        if not state["effective_enabled"]:
            return False

        now = datetime.now(UTC)
        instance_id = await self.ensure_instance_id()
        async with control_connection(self._pool, transaction=True) as conn:
            claimed = await conn.fetchrow(
                """
                UPDATE instance_telemetry_state
                SET milestones_sent = milestones_sent || jsonb_build_object($1::text, $2::text),
                    updated_at = now()
                WHERE id = 1
                  AND NOT (milestones_sent ? $1::text)
                RETURNING instance_id, installed_at
                """,
                milestone,
                now.isoformat(),
            )
        if claimed is None:
            return False

        payload = build_milestone_payload(
            claimed["instance_id"] or instance_id,
            milestone,
            claimed["installed_at"],
            now=now,
        )
        return await self._post_event(payload)

    def notify_milestone(self, milestone: str, *, is_demo: bool = False) -> None:
        """Schedule a fire-and-forget milestone check without blocking the caller."""
        if is_demo or milestone not in ALLOWED_MILESTONES:
            return
        if not resolve_telemetry_policy(True).effective_enabled:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._safe_emit_milestone(milestone))
        self._pending_tasks.add(task)
        task.add_done_callback(self._pending_tasks.discard)

    async def _safe_emit_milestone(self, milestone: str) -> None:
        try:
            await self.emit_milestone(milestone)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Usage telemetry milestone %s skipped: %s", milestone, exc)

    async def maybe_send_heartbeat(self) -> bool:
        """Atomically claim the 24h heartbeat window and send ``daily_heartbeat`` if due."""
        if not resolve_telemetry_policy(True).effective_enabled:
            return False
        state = await self.get_state()
        if not state["effective_enabled"]:
            return False

        instance_id = await self.ensure_instance_id()
        async with control_connection(self._pool, transaction=True) as conn:
            claimed = await conn.fetchrow(
                """
                UPDATE instance_telemetry_state
                SET last_heartbeat_at = now(),
                    updated_at = now()
                WHERE id = 1
                  AND (last_heartbeat_at IS NULL OR last_heartbeat_at < now() - interval '23 hours')
                RETURNING instance_id
                """
            )
        if claimed is None:
            return False

        payload = await self.build_heartbeat_payload(instance_id=claimed["instance_id"] or instance_id)
        sent = await self._post_event(payload)
        if sent:
            self._exports_24h = 0
            self._imports_24h = 0
        return sent

    async def run_periodic_check(self) -> None:
        """Check pending milestones and send a daily heartbeat if enabled and due."""
        if not resolve_telemetry_policy(True).effective_enabled:
            return
        state = await self.get_state()
        if not state["effective_enabled"]:
            return

        sent_set = set(state["milestones_sent"])
        if "instance_installed" not in sent_set:
            await self.emit_milestone("instance_installed")

        aggregates = await self._collect_aggregates()
        milestones = aggregates["milestones"]
        if milestones["has_ingest_key"] and "first_ingest_key_created" not in sent_set:
            await self.emit_milestone("first_ingest_key_created")
        if milestones["has_live_telemetry"] and "first_live_telemetry_received" not in sent_set:
            await self.emit_milestone("first_live_telemetry_received")
        if milestones["has_report_import"] and "first_report_imported" not in sent_set:
            await self.emit_milestone("first_report_imported")

        await self.maybe_send_heartbeat()

    async def _run_loop(self) -> None:
        try:
            if self._startup_delay_seconds > 0:
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=self._startup_delay_seconds)
                    return
                except TimeoutError:
                    pass

            while not self._stop_event.is_set():
                try:
                    await self.run_periodic_check()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Usage telemetry periodic check skipped: %s", exc)

                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=self._check_interval_seconds)
                    return
                except TimeoutError:
                    pass
        except asyncio.CancelledError:
            return

    async def start(self) -> None:
        try:
            state = await self.get_state()
            if state["effective_enabled"]:
                logger.info(
                    "Anonymous usage telemetry is enabled (default opt-out). "
                    "Disable anytime via METIS_TELEMETRY_ENABLED=false, DO_NOT_TRACK=1, "
                    "or Application Settings -> Workspace. See docs/TELEMETRY.md for payload details."
                )
            else:
                reason = state["env_locked_reason"] or "disabled in settings"
                logger.info("Anonymous usage telemetry is disabled (%s).", reason)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Unable to read initial usage telemetry state: %s", exc)

        if self._loop_task is None:
            self._stop_event.clear()
            self._loop_task = asyncio.create_task(self._run_loop(), name="metis-usage-telemetry")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._loop_task is not None:
            self._loop_task.cancel()
            await asyncio.gather(self._loop_task, return_exceptions=True)
            self._loop_task = None
        if self._pending_tasks:
            tasks = list(self._pending_tasks)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self._pending_tasks.clear()
