"""Seed synthetic data in the dedicated demo workspace."""

from __future__ import annotations

import hashlib
import json
import logging
import random
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from metis import __version__
from metis.analytics.report_imports import parse_report_import, store_report_import
from metis.db import bootstrap_demo_org, hash_api_key
from metis.models import (
    ActivityMetric,
    ApiEvent,
    GenAiMetricPoint,
    IngestItem,
    SchemaObservation,
    ToolEvent,
)
from metis.sample_data import MODELS, TEAMS, TOOLS, email_bucket
from metis.tenant import tenant_connection

if TYPE_CHECKING:
    from uuid import UUID

    import asyncpg

    from metis.analytics.repository import AnalyticsRepository
    from metis.ingest.worker import IngestWorker

logger = logging.getLogger("metis.demo")


async def provision_demo_workspace(pool: asyncpg.Pool, worker: IngestWorker, repo: AnalyticsRepository) -> UUID:
    org_id = await bootstrap_demo_org(pool)
    await seed_demo_data(pool, worker, repo, org_id)
    return org_id


async def _seed_demo_ingest_keys(pool: asyncpg.Pool, org_id: UUID, days: int = 30) -> None:
    """Seed realistic synthetic ingest keys and daily key performance stats for Demo Workspace."""
    async with tenant_connection(pool, org_id) as conn:
        has_keys = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM ingest_keys WHERE org_id = $1 LIMIT 1)",
            org_id,
        )
        if has_keys:
            return

        rng = random.Random(108)
        now = datetime.now(UTC)
        specs = [
            # (name, team, prefix, active_start_offset, active_end_offset, revoked_offset, base_req, base_lat_ms, err_rate)
            ("MDM Fleet Rollout", None, "mt_live_demo01", days - 1, 0, None, 420, 14, 0.004),
            ("Platform CI & Dev Containers", "Platform", "mt_live_demo02", days - 1, 0, None, 165, 22, 0.012),
            ("Data & ML Workstations", "Data & ML", "mt_live_demo03", 18, 0, None, 95, 19, 0.006),
            ("Mobile Pilot Key", "Mobile", "mt_live_demo04", None, None, None, 0, 0, 0.0),
            ("Legacy Staging Collector", "Infrastructure", "mt_live_demo05", days - 1, 16, 15, 70, 38, 0.035),
        ]

        for name, team, prefix, start_off, end_off, rev_off, base_req, base_lat, err_rate in specs:
            created_at = now - timedelta(days=days + 3)
            revoked_at = (now - timedelta(days=rev_off)) if rev_off is not None else None
            key_hash = hash_api_key(f"{prefix}_synthetic_demo_token_{org_id}")

            row = await conn.fetchrow(
                """
                INSERT INTO ingest_keys (org_id, name, key_prefix, key_hash, default_team, created_at, revoked_at)
                VALUES ($1, $2, $3, $4, $5, $6, $7)
                ON CONFLICT (key_hash) DO NOTHING
                RETURNING id
                """,
                org_id,
                name,
                prefix,
                key_hash,
                team,
                created_at,
                revoked_at,
            )
            if row is None or start_off is None or end_off is None:
                continue

            key_id = row["id"]
            daily_records = []
            tot_req = 0
            tot_err = 0
            tot_ev = 0
            tot_bytes = 0
            tot_lat = 0
            tot_logs = 0
            tot_metrics = 0
            tot_traces = 0
            first_ts: datetime | None = None
            last_ts: datetime | None = None

            for day_off in range(start_off, end_off - 1, -1):
                day_dt = now - timedelta(days=day_off)
                is_weekend = day_dt.weekday() >= 5
                scale = 0.25 if is_weekend else rng.uniform(0.8, 1.25)
                reqs = max(1, int(base_req * scale))
                errs = round(reqs * err_rate * rng.uniform(0.4, 1.8))
                logs_r = int(reqs * 0.56)
                metrics_r = int(reqs * 0.34)
                traces_r = max(0, reqs - logs_r - metrics_r)
                events = reqs * rng.randint(4, 11)
                nbytes = reqs * rng.randint(1800, 6200)
                avg_l = max(4, int(base_lat * rng.uniform(0.75, 1.35)))
                lat_sum = reqs * avg_l
                max_l = int(avg_l * rng.uniform(2.5, 5.5))

                ts = min(day_dt.replace(hour=rng.randint(9, 18), minute=rng.randint(0, 59)), now)
                if first_ts is None:
                    first_ts = ts
                last_ts = ts

                tot_req += reqs
                tot_err += errs
                tot_ev += events
                tot_bytes += nbytes
                tot_lat += lat_sum
                tot_logs += logs_r
                tot_metrics += metrics_r
                tot_traces += traces_r

                daily_records.append(
                    (
                        key_id,
                        org_id,
                        day_dt.date(),
                        reqs,
                        errs,
                        events,
                        nbytes,
                        lat_sum,
                        max_l,
                        logs_r,
                        metrics_r,
                        traces_r,
                    )
                )

            await conn.executemany(
                """
                INSERT INTO ingest_key_daily_stats (
                    key_id, org_id, day,
                    request_count, error_count, events_ingested, bytes_ingested,
                    total_latency_ms, max_latency_ms,
                    logs_requests, metrics_requests, traces_requests
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
                ON CONFLICT (key_id, day) DO NOTHING
                """,
                daily_records,
            )

            await conn.execute(
                """
                UPDATE ingest_keys
                SET
                    first_used_at    = $2,
                    last_used_at     = $3,
                    request_count    = $4,
                    error_count      = $5,
                    events_ingested  = $6,
                    bytes_ingested   = $7,
                    total_latency_ms = $8,
                    logs_requests    = $9,
                    metrics_requests = $10,
                    traces_requests  = $11,
                    last_status_code = $12,
                    last_signal      = 'logs'
                WHERE id = $1
                """,
                key_id,
                first_ts,
                last_ts,
                tot_req,
                tot_err,
                tot_ev,
                tot_bytes,
                tot_lat,
                tot_logs,
                tot_metrics,
                tot_traces,
                200 if rev_off is None else 400,
            )


async def _seed_demo_audit_logs(pool: asyncpg.Pool, org_id: UUID) -> None:
    """Seed realistic in-app change history for the Demo Workspace."""
    async with tenant_connection(pool, org_id) as conn:
        has_logs = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM audit_logs WHERE org_id = $1 LIMIT 1)",
            org_id,
        )
        if has_logs:
            return

        now = datetime.now(UTC)
        entries = [
            (
                now - timedelta(hours=1),
                "admin",
                "budget",
                "pricing.created",
                "model_pricing",
                "codex/example-metered",
                "Added a metered pricing rule for codex/example-metered",
                {"billing_mode": {"from": None, "to": "per_token"},
                 "input_per_1m": {"from": None, "to": 2.5}},
            ),
            (
                now - timedelta(hours=1, minutes=30),
                "admin",
                "budget",
                "report.imported",
                "report",
                "billing",
                "Imported 1 billing report records",
                {"source": {"from": None, "to": "openrouter"}},
            ),
            (
                now - timedelta(hours=3),
                "system (collector)",
                "collector",
                "collector.registered",
                "collector",
                "col-macbook-dev001",
                'Collector "col-macbook-dev001" registered (dev001-mbp.local, local)',
                {
                    "hostname": {"from": None, "to": "dev001-mbp.local"},
                    "deployment_mode": {"from": None, "to": "local"},
                    "key_prefix": {"from": None, "to": "mt_live_demo01"},
                },
            ),
            (
                now - timedelta(hours=2),
                "admin",
                "account",
                "account.updated",
                "seat",
                "dev004@acme.dev",
                'Updated dev004@acme.dev: team "Mobile" → "Platform"',
                {"team_name": {"from": "Mobile", "to": "Platform"}},
            ),
            (
                now - timedelta(hours=5),
                "admin",
                "account",
                "account.bulk_updated",
                "seat_group",
                "developer_seats",
                "Updated 3 developer seats in bulk",
                {
                    "team_name": {"from": ["Core Product", "Mobile"], "to": "Platform"},
                    "monthly_seat_cost": {"from": 30.0, "to": 40.0},
                    "affected_developers": {
                        "from": None,
                        "to": ["dev002@acme.dev", "dev005@acme.dev", "dev008@acme.dev"],
                    },
                },
            ),
            (
                now - timedelta(hours=7),
                "admin",
                "budget",
                "account.updated",
                "seat",
                "dev001@acme.dev",
                "Updated dev001@acme.dev: seat cost $30.00 → $50.00/mo",
                {"monthly_seat_cost": {"from": 30.0, "to": 50.0}},
            ),
            (
                now - timedelta(hours=14),
                "admin",
                "system",
                "settings.updated",
                "organization",
                str(org_id),
                "Updated application settings (timezone, display_currency)",
                {
                    "timezone": {"from": "UTC", "to": "Australia/Sydney"},
                    "display_currency": {"from": "auto", "to": "AUD"},
                },
            ),
            (
                now - timedelta(days=1, hours=4),
                "admin",
                "provider",
                "provider.removed",
                "provider",
                "cursor",
                'Removed provider "Cursor"',
                {"provider": {"from": "Cursor", "to": None}},
            ),
            (
                now - timedelta(days=2, hours=3),
                "system (telemetry)",
                "account",
                "account.discovered",
                "seat",
                "dev098@acme.dev",
                "New account discovered from telemetry: dev098@acme.dev (Core Product)",
                {"team_name": {"from": None, "to": "Core Product"}},
            ),
            (
                now - timedelta(days=3, hours=6),
                "admin",
                "api_key",
                "api_key.updated",
                "ingest_key",
                "mt_live_demo02",
                'Updated API key "Platform CI & Dev Containers": team label "None" → "Platform"',
                {"default_team": {"from": None, "to": "Platform"}},
            ),
            (
                now - timedelta(days=5, hours=2),
                "admin",
                "provider",
                "provider.added",
                "provider",
                "codex",
                'Added provider "OpenAI Codex"',
                {"provider": {"from": None, "to": "OpenAI Codex"}},
            ),
            (
                now - timedelta(days=2, hours=3),
                "admin",
                "system",
                "dlq.updated",
                "dlq_event",
                "dlq-104",
                'Updated DLQ event #104 (InvalidOtlpPayload): status "quarantined" → "resolved"',
                {"status": {"from": "quarantined", "to": "resolved"}},
            ),
            (
                now - timedelta(days=2), "admin", "system", "report.imported", "report", "delivery",
                "Imported 2 delivery report records", {},
            ),
            (
                now - timedelta(days=8, hours=5),
                "admin",
                "provider",
                "provider.added",
                "provider",
                "gemini_cli",
                'Added provider "Gemini CLI"',
                {"provider": {"from": None, "to": "Gemini CLI"}},
            ),
            (
                now - timedelta(days=15, hours=1),
                "admin",
                "api_key",
                "api_key.revoked",
                "ingest_key",
                "mt_live_demo05",
                'Revoked API key "Legacy Staging Collector" (mt_live_demo05)',
                {"status": {"from": "active", "to": "revoked"}},
            ),
            (
                now - timedelta(days=22, hours=4),
                "admin",
                "api_key",
                "api_key.created",
                "ingest_key",
                "mt_live_demo01",
                'Created API key "MDM Fleet Rollout" (mt_live_demo01)',
                {"name": {"from": None, "to": "MDM Fleet Rollout"}, "default_team": {"from": None, "to": None}},
            ),
            (
                now - timedelta(days=28, hours=2),
                "admin",
                "account",
                "account.imported",
                "roster",
                "acme_roster_2026.csv",
                "Imported 120 seats from acme_roster_2026.csv",
                {"imported_count": 120, "teams": TEAMS},
            ),
        ]

        await conn.executemany(
            """
            INSERT INTO audit_logs (
                org_id, occurred_at, actor, category, action,
                entity_type, entity_id, summary, changes
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb)
            """,
            [
                (org_id, ts, actor, cat, act, etype, eid, summary, json.dumps(ch))
                for ts, actor, cat, act, etype, eid, summary, ch in entries
            ],
        )


async def _seed_demo_platform_telemetry(
    pool: asyncpg.Pool,
    org_id: UUID,
    days: int = 30,
) -> None:
    """Seed realistic 30-day Metis instance self-observability data into the Demo Workspace."""
    async with tenant_connection(pool, org_id) as conn:
        exists = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM platform_http_hourly WHERE org_id = $1 LIMIT 1)",
            org_id,
        )
        if exists:
            return

        rng = random.Random(2026)
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)

        http_rows: list[tuple] = []
        pipeline_rows: list[tuple] = []
        dlq_rows: list[tuple] = []
        auth_rows: list[tuple] = []
        snapshot_rows: list[tuple] = []

        route_profiles = [
            # (route_group, base_reqs_per_day, avg_in_bytes, avg_out_bytes, avg_ms, err4_rate, err5_rate)
            ("otlp_logs", 4200, 18500, 240, 14, 0.004, 0.0005),
            ("otlp_metrics", 2900, 9200, 220, 11, 0.002, 0.0003),
            ("otlp_traces", 1450, 22400, 240, 18, 0.005, 0.0004),
            ("analytics_api", 680, 620, 46500, 42, 0.008, 0.001),
            ("auth_api", 45, 320, 480, 19, 0.06, 0.0),
            ("health", 1440, 120, 340, 3, 0.0, 0.0),
            ("static_ui", 310, 180, 84000, 8, 0.002, 0.0),
        ]

        dlq_error_types = [
            ("InvalidEventTimestampError", "metrics", "otlp.metrics"),
            ("InvalidGzipPayloadError", "logs", "otlp.logs"),
            ("DeserializationError", "stream", "metis.usage.events"),
            ("NumericValueOutOfRangeError", "stream", "metis.metrics.points"),
            ("PayloadTooLargeError", "traces", "otlp.traces"),
        ]

        admin_ips = ["10.24.18.42", "10.24.18.91", "10.24.19.15", "198.51.100.77"]
        user_agents = [
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_7) Chrome/134.0",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_7) Safari/605.1",
            "Mozilla/5.0 (X11; Linux x86_64) Firefox/135.0",
        ]

        for day_offset in range(days - 1, -1, -1):
            day_base = now - timedelta(days=day_offset)
            is_weekend = day_base.weekday() >= 5
            load_factor = 0.28 if is_weekend else rng.uniform(0.88, 1.18)
            # Inject one clear bandwidth spike 5 days ago for anomaly insight demo
            if day_offset == 5:
                load_factor = 2.15

            for hour in (9, 13, 17, 21):
                bucket = day_base.replace(hour=hour)
                if bucket > now:
                    continue
                for rg, base_reqs, avg_in, avg_out, avg_ms, e4_rate, e5_rate in route_profiles:
                    reqs = max(1, int((base_reqs / 4.0) * load_factor * rng.uniform(0.85, 1.15)))
                    s4 = int(reqs * e4_rate * rng.uniform(0.5, 1.6))
                    s5 = int(reqs * e5_rate * rng.uniform(0.0, 2.0))
                    s2 = max(0, reqs - s4 - s5)
                    rl = int(s4 * 0.25) if rg.startswith("otlp_") and day_offset == 5 else 0
                    b_in = int(reqs * avg_in * rng.uniform(0.85, 1.2))
                    b_out = int(reqs * avg_out * rng.uniform(0.85, 1.2))
                    dur_total = int(reqs * avg_ms * rng.uniform(0.8, 1.3))
                    max_dur = int(avg_ms * rng.uniform(3.5, 9.0))
                    http_rows.append(
                        (org_id, bucket, rg, reqs, s2, s4, s5, b_in, b_out, dur_total, max_dur, rl)
                    )

                msgs_recv = int(3800 * load_factor * rng.uniform(0.88, 1.15))
                deduped = int(msgs_recv * rng.uniform(0.012, 0.032))
                dlq_c = 1 if (not is_weekend and rng.random() < 0.09) else 0
                msgs_cons = max(0, msgs_recv - deduped - dlq_c)
                batches = max(1, msgs_cons // 250)
                flush_ms_total = batches * rng.randint(14, 38)
                pipeline_rows.append(
                    (
                        org_id,
                        bucket,
                        "redpanda",
                        msgs_recv,
                        msgs_recv,
                        msgs_cons,
                        deduped,
                        dlq_c,
                        1 if (day_offset == 5 and hour == 13) else 0,
                        0,
                        batches,
                        0,
                        flush_ms_total,
                        rng.randint(45, 140),
                        rng.randint(18, 220),
                        round(rng.uniform(0.15, 2.4), 2),
                    )
                )

                if dlq_c > 0:
                    err_type, sig, topic = rng.choice(dlq_error_types)
                    dlq_status = (
                        "quarantined"
                        if day_offset <= 3
                        else ("acknowledged" if day_offset <= 8 else "resolved")
                    )
                    dlq_rows.append(
                        (
                            org_id,
                            bucket + timedelta(minutes=rng.randint(2, 55)),
                            topic,
                            rng.randint(0, 5),
                            rng.randint(10_000, 450_000),
                            err_type,
                            sig,
                            rng.randint(420, 48_000),
                            True,
                            dlq_status,
                        )
                    )

            # Admin logins: 1-3 per weekday, occasional failed login from external IP
            if not is_weekend or rng.random() < 0.3:
                for _ in range(rng.randint(1, 3)):
                    ts = day_base.replace(hour=rng.randint(8, 18), minute=rng.randint(0, 59))
                    if ts <= now:
                        auth_rows.append(
                            (
                                org_id,
                                ts,
                                "login_success",
                                "admin",
                                rng.choice(admin_ips[:3]),
                                rng.choice(user_agents),
                                "password",
                                None,
                            )
                        )
            if day_offset in (2, 6, 14):
                for attempt in range(2):
                    ts = day_base.replace(hour=3, minute=10 + attempt * 2)
                    if ts <= now:
                        auth_rows.append(
                            (
                                org_id,
                                ts,
                                "login_failure",
                                "admin",
                                admin_ips[3],
                                "curl/8.7.1",
                                "password",
                                "invalid_password",
                            )
                        )

        # Instance snapshots over last 48 hours (every 1 hour)
        base_db_bytes = 410_000_000
        for h_offset in range(47, -1, -1):
            snap_ts = now - timedelta(hours=h_offset)
            rss = round(162.0 + (48 - h_offset) * 0.45 + rng.uniform(-6.0, 8.0), 1)
            pool_used = rng.randint(2, 6)
            pool_size = max(pool_used + 2, 8)
            snapshot_rows.append(
                (
                    org_id,
                    snap_ts,
                    (12 * 86400) + ((48 - h_offset) * 3600),
                    rss,
                    round(3800.0 + (48 - h_offset) * 8.5, 2),
                    round(460.0 + (48 - h_offset) * 1.1, 2),
                    pool_size,
                    pool_size - pool_used,
                    15,
                    round(rng.uniform(1.4, 5.8), 2),
                    rng.randint(0, 48),
                    10000,
                    True,
                    "idle",
                    base_db_bytes + (48 - h_offset) * 1_600_000,
                )
            )

        async with conn.transaction():
            await conn.executemany(
                """
                INSERT INTO platform_http_hourly (
                    org_id, bucket_hour, route_group,
                    request_count, status_2xx, status_4xx, status_5xx,
                    bytes_in, bytes_out, total_duration_ms, max_duration_ms, rate_limited_count
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
                ON CONFLICT DO NOTHING
                """,
                http_rows,
            )
            await conn.executemany(
                """
                INSERT INTO platform_pipeline_hourly (
                    org_id, bucket_hour, ingest_backend,
                    messages_received, messages_published, messages_consumed,
                    messages_deduplicated, dlq_count, publish_timeouts,
                    offset_commit_failures, flush_batches, flush_errors,
                    total_flush_ms, max_flush_ms, max_queue_depth, max_lag_sec
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16)
                ON CONFLICT DO NOTHING
                """,
                pipeline_rows,
            )
            if dlq_rows:
                await conn.executemany(
                    """
                    INSERT INTO platform_dlq_events (
                        org_id, occurred_at, source_topic, source_partition, source_offset,
                        error_type, signal, payload_bytes, payload_omitted, status
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
                    """,
                    dlq_rows,
                )
            if auth_rows:
                await conn.executemany(
                    """
                    INSERT INTO platform_auth_events (
                        org_id, occurred_at, event_type, actor, client_ip,
                        user_agent, auth_mode, failure_reason
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                    """,
                    auth_rows,
                )
            if snapshot_rows:
                await conn.executemany(
                    """
                    INSERT INTO platform_instance_snapshots (
                        org_id, captured_at, process_uptime_sec, memory_rss_mb,
                        cpu_user_sec, cpu_sys_sec, db_pool_size, db_pool_free,
                        db_pool_max, db_ping_ms, queue_depth, queue_capacity,
                        stream_connected, worker_state, db_size_bytes
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15)
                    """,
                    snapshot_rows,
                )


async def _seed_demo_collectors(pool: asyncpg.Pool, org_id: UUID) -> None:
    """Seed 12 realistic local and gateway collectors into the Demo Workspace."""
    async with tenant_connection(pool, org_id) as conn:
        has_collectors = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM collectors WHERE org_id = $1 LIMIT 1)",
            org_id,
        )
        if has_collectors:
            return

        now = datetime.now(UTC)
        max_buf = 536_870_912
        rows = [
            (
                org_id,
                "col-gw-prod-us-east-01",
                "otel-gw-01.internal.acme.dev",
                None,
                __version__,
                "linux/amd64",
                "gateway",
                "healthy",
                0,
                0,
                max_buf,
                0,
                0,
                None,
                now - timedelta(seconds=18),
                now - timedelta(seconds=18),
                now - timedelta(days=21),
                "mt_live_demo02",
            ),
        ]
        platforms = ("darwin/arm64", "linux/amd64", "darwin/arm64", "windows/amd64")
        # 8 healthy local workstation collectors
        for idx in range(1, 9):
            dev = f"dev{idx:03d}@acme.dev"
            hb = now - timedelta(seconds=15 + idx * 7)
            rows.append(
                (
                    org_id,
                    f"col-macbook-dev{idx:03d}",
                    f"dev{idx:03d}-workstation.local",
                    dev,
                    __version__,
                    platforms[(idx - 1) % len(platforms)],
                    "local",
                    "healthy",
                    0,
                    0,
                    max_buf,
                    0,
                    0,
                    None,
                    hb,
                    hb,
                    now - timedelta(days=18 - (idx % 7)),
                    "mt_live_demo01" if idx <= 5 else "mt_live_demo03",
                )
            )
        # 1 recovering local collector (draining buffered events)
        rows.append(
            (
                org_id,
                "col-macbook-dev009",
                "dev009-workstation.local",
                "dev009@acme.dev",
                __version__,
                "darwin/arm64",
                "local",
                "recovering",
                42,
                184_320,
                max_buf,
                0,
                0,
                now - timedelta(minutes=7),
                now - timedelta(minutes=1),
                now - timedelta(seconds=45),
                now - timedelta(days=14),
                "mt_live_demo01",
            )
        )
        # 1 degraded local collector (upstream transient failures, spooling safely)
        rows.append(
            (
                org_id,
                "col-linux-dev010",
                "dev010-linux.local",
                "dev010@acme.dev",
                __version__,
                "linux/amd64",
                "local",
                "degraded",
                118,
                524_288,
                max_buf,
                0,
                0,
                now - timedelta(minutes=19),
                now - timedelta(minutes=12),
                now - timedelta(minutes=1),
                now - timedelta(days=11),
                "mt_live_demo02",
            )
        )
        # 1 stale-heartbeat collector (transitions to effective_status="offline")
        rows.append(
            (
                org_id,
                "col-macbook-dev011",
                "dev011-workstation.local",
                "dev011@acme.dev",
                __version__,
                "darwin/arm64",
                "local",
                "healthy",
                0,
                0,
                max_buf,
                0,
                0,
                None,
                now - timedelta(minutes=45),
                now - timedelta(minutes=45),
                now - timedelta(days=10),
                "mt_live_demo01",
            )
        )

        await conn.executemany(
            """
            INSERT INTO collectors (
                org_id, collector_id, hostname, developer_identifier,
                collector_version, os_platform, deployment_mode, status,
                pending_events, pending_bytes, max_buffer_bytes,
                dropped_events, rejected_events,
                oldest_pending_event_at, last_successful_delivery_at,
                last_heartbeat_at, first_seen_at, key_prefix
            )
            VALUES (
                $1, $2, $3, $4, $5, $6, $7, $8,
                $9, $10, $11, $12, $13, $14, $15, $16, $17, $18
            )
            ON CONFLICT (org_id, collector_id) DO NOTHING
            """,
            rows,
        )


async def seed_demo_data(
    pool: asyncpg.Pool,
    worker: IngestWorker,
    repo: AnalyticsRepository,
    org_id: UUID,
    num_seats: int = 120,
    days: int = 30,
    dormant_ratio: float = 0.18,
    seat_cost: float = 30.0,
) -> bool:
    """Seed 30 days of synthetic 120-seat telemetry directly when DB is empty (METIS_DEMO_MODE=true)."""
    async with tenant_connection(pool, org_id) as conn:
        is_demo = await conn.fetchval("SELECT slug = 'demo' AND plan_tier = 'demo' FROM organizations WHERE id = $1", org_id)
    if not is_demo:
        raise ValueError("Sample data can only be seeded into the reserved demo workspace")
    await _seed_demo_ingest_keys(pool, org_id, days=days)
    await _seed_demo_audit_logs(pool, org_id)
    await _seed_demo_platform_telemetry(pool, org_id, days=days)
    await _seed_demo_collectors(pool, org_id)

    async with tenant_connection(pool, org_id) as conn:
        seeded = await conn.fetchrow(
            """
            SELECT EXISTS (SELECT 1 FROM api_events WHERE org_id = $1) AS requests,
                   EXISTS (SELECT 1 FROM genai_metric_points WHERE org_id = $1
                            AND metric_name = 'latency_turn') AS exporter_activity,
                   EXISTS (SELECT 1 FROM genai_metric_points WHERE org_id = $1
                            AND metric_name = 'gauge_tool_queue') AS exporter_coverage,
                   EXISTS (SELECT 1 FROM provider_report_values WHERE org_id = $1) AS imported_reports
            """,
            org_id,
        )
    if not seeded["imported_reports"]:
        at = (datetime.now(UTC) - timedelta(days=2)).replace(hour=9, minute=0, second=0, microsecond=0)
        day = at.date().isoformat()
        billing = [{"day": day, "source": "openrouter", "amount": "18.26", "unit": "USD"}]
        adoption = [{"day": day, "source": "copilot_usage", "amount": 16, "measure": "active_users"}]
        delivery = [
            {"kind": "pull_request", "reference": "demo/pr/1", "agent_type": "github_copilot",
             "occurred_at": at.isoformat(), "reviewed_at": (at + timedelta(hours=2)).isoformat(),
             "merged_at": (at + timedelta(hours=3)).isoformat(), "first_ci_passed": True},
            {"kind": "deployment", "reference": "demo/deploy/1", "occurred_at": (at + timedelta(hours=6)).isoformat(),
             "commit_at": at.isoformat(), "failed": False, "rework": False},
        ]
        async with tenant_connection(pool, org_id, transaction=True) as conn:
            await store_report_import(conn, org_id, "billing", parse_report_import("billing", json.dumps(billing).encode(), org_id))
            await store_report_import(conn, org_id, "adoption", parse_report_import("adoption", json.dumps(adoption).encode(), org_id))
            await store_report_import(conn, org_id, "delivery", parse_report_import("delivery", json.dumps(delivery).encode(), org_id))
    if not seeded["exporter_activity"] or not seeded["exporter_coverage"]:
        now = datetime.now(UTC)
        samples = (
            ("codex", "gpt-5", "latency_turn", "codex.turn.e2e_duration_ms", 36000, (1000, 5000, 15000), (2, 4, 2, 0)),
            ("codex", "gpt-5", "latency_first_token", "codex.turn.ttft.duration_ms", 3900, (250, 600), (2, 5, 1)),
            ("codex", "gpt-5", "estimated_turn_cost_usd", "codex.turn.cost_microusd", 0.12, (), ()),
            ("github_copilot", "unknown", "agent_tool_calls", "gen_ai.invoke_agent.tool_calls", 15, (2, 6), (2, 3, 0)),
            ("github_copilot", "unknown", "accepted_lines_added", "copilot_chat.lines_of_code.count", 28, (), ()),
            ("github_copilot", "unknown", "mcp_connections", "github.copilot.mcp.server.connection.count", 4, (), ()),
            ("gemini_cli", "unknown", "files_updated", "gemini_cli.file.operation.count", 8, (), ()),
            ("opencode", "unknown", "commit_commands", "opencode.commit.count", 2, (), ()),
        ) if not seeded["exporter_activity"] else ()
        if not seeded["exporter_coverage"]:
            samples += (
                ("gemini_cli", "unknown", "gauge_tool_queue", "gemini_cli.tool.queue.depth", 0, (), (1,)),
                ("github_copilot", "unknown", "copilot_actions_apply", "copilot_chat.user.action.count", 6, (), ()),
                ("codex", "gpt-5", "mcp_calls", "codex.mcp.call", 8, (), ()),
                ("codex", "gpt-5", "latency_mcp_call", "codex.mcp.call.duration_ms", 3500, (250, 600), (2, 5, 1)),
            )
        points = []
        for offset in range(days):
            at = (now - timedelta(days=offset)).replace(hour=0, minute=0, second=0, microsecond=0)
            for agent, model, metric, source, total, bounds, counts in samples:
                series = hashlib.sha256(f"demo-exporter:{metric}".encode()).digest()
                event_id = hashlib.sha256(series + at.isoformat().encode()).digest()
                points.append(GenAiMetricPoint(
                    org_id, at, at - timedelta(hours=1), series, agent, TEAMS[0], model,
                    metric, source, False, total, bounds, counts, event_id,
                ))
        await worker.flush_batch(points)
        await worker.flush_schema_observations([
            SchemaObservation(org_id, "metrics", source, status="captured", agent_type=agent)
            for agent, _, _, source, _, _, _ in samples
        ])
    if seeded["requests"]:
        logger.info("Demo mode enabled, but database already contains data; skipping seed.")
        return False

    rng = random.Random(42)
    roster_rows = []
    seats = []
    for i in range(1, num_seats + 1):
        team = TEAMS[(i - 1) % len(TEAMS)]
        email = f"dev{i:03d}@acme.dev"
        name = f"Engineer {i:03d}"
        is_dormant = i > int(num_seats * (1.0 - dormant_ratio))
        surface = "desktop" if rng.random() < 0.32 else "cli"
        acct_uuid = str(uuid.uuid5(uuid.NAMESPACE_DNS, email))
        seats.append((email, name, team, is_dormant, surface, acct_uuid))
        roster_rows.append(
            {
                "email": email,
                "display_name": name,
                "team_name": team,
                "monthly_seat_cost": seat_cost,
            }
        )

    await repo.import_roster(org_id, roster_rows, enforce_seat_limit=False)

    now = datetime.now(UTC)
    total_items = 0
    for day_offset in range(days - 1, -1, -1):
        day_dt = now - timedelta(days=day_offset)
        is_weekend = day_dt.weekday() >= 5
        day_items: list[IngestItem] = []

        for email, _name, team, is_dormant, surface, acct_uuid in seats:
            if is_dormant:
                continue
            if rng.random() > (0.15 if is_weekend else 0.72):
                continue

            for _ in range(rng.randint(1, 3)):
                session_id = str(uuid.uuid4())
                ts_dt = day_dt.replace(
                    hour=rng.randint(8, 19),
                    minute=rng.randint(0, 59),
                    second=rng.randint(0, 59),
                )
                if day_offset == 0:
                    ts_dt = min(ts_dt, now)
                day_items.append(
                    ActivityMetric(
                        org_id=org_id,
                        occurred_at=ts_dt,
                        session_id=session_id,
                        user_identifier=email,
                        account_uuid=acct_uuid,
                        team_name=team,
                        client_surface=surface,
                        metric_name="sessions",
                        value=1.0,
                    )
                )
                day_items.append(
                    ActivityMetric(
                        org_id=org_id,
                        occurred_at=ts_dt,
                        session_id=session_id,
                        user_identifier=email,
                        account_uuid=acct_uuid,
                        team_name=team,
                        client_surface=surface,
                        metric_name="active_time_sec",
                        value=float(rng.randint(180, 1800)),
                    )
                )
                day_items.append(
                    ActivityMetric(
                        org_id=org_id,
                        occurred_at=ts_dt,
                        session_id=session_id,
                        user_identifier=email,
                        account_uuid=acct_uuid,
                        team_name=team,
                        client_surface=surface,
                        metric_name="loc_added",
                        value=float(rng.randint(15, 190)),
                    )
                )
                day_items.append(
                    ActivityMetric(
                        org_id=org_id,
                        occurred_at=ts_dt,
                        session_id=session_id,
                        user_identifier=email,
                        account_uuid=acct_uuid,
                        team_name=team,
                        client_surface=surface,
                        metric_name="loc_removed",
                        value=float(rng.randint(4, 75)),
                    )
                )
                if rng.random() < 0.45:
                    day_items.append(
                        ActivityMetric(
                            org_id=org_id,
                            occurred_at=ts_dt,
                            session_id=session_id,
                            user_identifier=email,
                            account_uuid=acct_uuid,
                            team_name=team,
                            client_surface=surface,
                            metric_name="commits",
                            value=float(rng.randint(1, 3)),
                        )
                    )
                if rng.random() < 0.16:
                    day_items.append(
                        ActivityMetric(
                            org_id=org_id,
                            occurred_at=ts_dt,
                            session_id=session_id,
                            user_identifier=email,
                            account_uuid=acct_uuid,
                            team_name=team,
                            client_surface=surface,
                            metric_name="prs",
                            value=1.0,
                        )
                    )

                for req_idx in range(rng.randint(3, 12)):
                    req_dt = min(ts_dt + timedelta(seconds=req_idx * 15), now)
                    provider_pick = rng.random()
                    if provider_pick < 0.65:
                        agent_type = "claude_code"
                        r_pick = rng.random()
                        cum = 0.0
                        chosen = MODELS[0]
                        for m in MODELS:
                            cum += m[1]
                            if r_pick <= cum:
                                chosen = m
                                break
                        model_name, _, inp_p, out_p, cw_p, cr_p = chosen
                        client_ver = (
                            "1.0.50"
                            if (email_bucket(email) % 10 < 6)
                            else ("1.0.48" if email_bucket(email) % 10 < 9 else "1.0.44")
                        )
                    elif provider_pick < 0.80:
                        agent_type = "codex"
                        model_name, inp_p, out_p, cw_p, cr_p = ("gpt-5", 1.25, 10.0, 1.25, 0.125)
                        client_ver = "0.24.0" if (email_bucket(email) % 3 != 0) else "0.23.1"
                    elif provider_pick < 0.92:
                        agent_type = "gemini_cli"
                        if rng.random() < 0.7:
                            model_name, inp_p, out_p, cw_p, cr_p = ("gemini-2.5-pro", 1.25, 10.0, 1.25, 0.3125)
                        else:
                            model_name, inp_p, out_p, cw_p, cr_p = ("gemini-2.5-flash", 0.15, 0.60, 0.15, 0.0375)
                        client_ver = "0.8.2"
                    else:
                        agent_type = "cursor"
                        model_name, _, inp_p, out_p, cw_p, cr_p = MODELS[0]
                        client_ver = "1.2.0"

                    inp = rng.randint(400, 4500)
                    out = rng.randint(150, 2200)
                    reasoning_tok = (
                        int(out * rng.uniform(0.35, 0.65))
                        if (
                            "opus" in model_name
                            or "gpt-5" in model_name
                            or "gemini-2.5-pro" in model_name
                            or ("sonnet" in model_name and rng.random() < 0.35)
                        )
                        else 0
                    )
                    cache_create = (
                        (rng.randint(1000, 18000) if req_idx == 0 else rng.randint(0, 2000))
                        if agent_type in ("claude_code", "cursor")
                        else 0
                    )
                    cache_read = (
                        rng.randint(8000, 65000)
                        if (email_bucket(email) % 5 != 0)
                        else rng.randint(500, 4000)
                    )
                    cost = Decimal(
                        str(
                            round(
                                (inp * inp_p + out * out_p + cache_create * cw_p + cache_read * cr_p)
                                / 1_000_000.0,
                                6,
                            )
                        )
                    )

                    cost_val: Decimal | None = None if rng.random() < 0.10 else cost
                    day_items.append(
                        ApiEvent(
                            org_id=org_id,
                            occurred_at=req_dt,
                            session_id=session_id,
                            user_identifier=email,
                            account_uuid=acct_uuid,
                            team_name=team,
                            agent_type=agent_type,
                            client_surface=surface,
                            client_version=client_ver,
                            model=model_name,
                            event_type="api_request",
                            input_tokens=inp,
                            output_tokens=out,
                            cache_read_tokens=cache_read,
                            cache_creation_tokens=cache_create,
                            cost_usd=cost_val,
                            duration_ms=rng.randint(600, 4500),
                            reasoning_tokens=reasoning_tok,
                        )
                    )

                    if rng.random() < 0.02:
                        status_code, err_type = rng.choice([
                            (429, "rate_limit"),
                            (429, "rate_limit"),
                            (529, "overloaded"),
                            (500, "server_error"),
                            (503, "server_error"),
                            (400, "bad_request"),
                            (401, "auth_error"),
                            (403, "auth_error"),
                        ])
                        day_items.append(
                            ApiEvent(
                                org_id=org_id,
                                occurred_at=min(req_dt + timedelta(milliseconds=500), now),
                                session_id=session_id,
                                user_identifier=email,
                                account_uuid=acct_uuid,
                                team_name=team,
                                agent_type=agent_type,
                                client_surface=surface,
                                client_version=client_ver,
                                model=model_name,
                                event_type="api_error",
                                input_tokens=0,
                                output_tokens=0,
                                cache_read_tokens=0,
                                cache_creation_tokens=0,
                                cost_usd=None,
                                duration_ms=rng.randint(200, 1200),
                                status_code=status_code,
                                error_type=err_type,
                            )
                        )

                    if rng.random() < 0.65:
                        accepted = rng.random() < 0.88
                        day_items.append(
                            ToolEvent(
                                org_id=org_id,
                                occurred_at=min(req_dt + timedelta(seconds=1), now),
                                session_id=session_id,
                                user_identifier=email,
                                account_uuid=acct_uuid,
                                team_name=team,
                                client_surface=surface,
                                tool_name=rng.choice(TOOLS),
                                decision="accept" if accepted else "reject",
                                success=accepted and rng.random() < 0.94,
                                duration_ms=rng.randint(25, 2500),
                            )
                        )

        day_items.extend([
            GenAiMetricPoint(
                org_id, day_dt, day_dt - timedelta(hours=1), b"demo-codex-latency".ljust(32, b"\0"),
                "codex", TEAMS[0], "gpt-5", "latency_websocket_request",
                "codex.websocket.request.duration_ms", False, 9500.0, (100.0, 500.0, 2000.0), (6, 12, 3, 1),
            ),
            GenAiMetricPoint(
                org_id, day_dt, day_dt - timedelta(hours=1), b"demo-gemini-tokens".ljust(32, b"\0"),
                "gemini_cli", TEAMS[0], "gemini-2.5-pro", "input_tokens",
                "gen_ai.client.inference.usage.input_tokens", False, 152_000.0, (), (),
            ),
        ])
        if day_items:
            await worker.flush_batch(day_items)
            total_items += len(day_items)

    logger.info(
        "Demo mode seeded %d synthetic telemetry events across %d days for %d seats.",
        total_items,
        days,
        num_seats,
    )
    return True


def demo_runtime_snapshot() -> dict:
    return {
        "status": "healthy",
        "version": __version__,
        "python_version": "3.12",
        "started_at": datetime.now(UTC).isoformat(),
        "process_uptime_sec": 14 * 86400 + 6 * 3600 + 42 * 60,
        "memory_rss_mb": 184.6,
        "cpu_user_sec": 4218.4,
        "cpu_sys_sec": 512.8,
        "ingest_backend": "redpanda",
        "run_mode": "all",
        "auth_mode": "password",
        "retention_days": 90,
        "db_ok": True,
        "db_ping_ms": 2.4,
        "db_size_bytes": 486_539_264,
        "db_pool_size": 8,
        "db_pool_in_use": 3,
        "db_pool_free": 5,
        "db_pool_max": 15,
        "queue_depth": 12,
        "queue_capacity": 10000,
        "uses_stream": True,
        "stream_connected": True,
        "worker_state": "idle",
        "oldest_unprocessed_event_age_sec": 0.4,
        "events_topic": "metis.usage.events",
        "usage_topic": "metis.usage.events",
        "metrics_topic": "metis.metrics.points",
        "content_topic": "metis.content.captures",
        "dlq_topic": "metis.ingest.dlq",
        "table_storage": [
            {"table_name": "api_events", "total_bytes": 248_512_000, "approx_rows": 412_800},
            {"table_name": "tool_events", "total_bytes": 114_294_784, "approx_rows": 286_400},
            {"table_name": "activity_metrics", "total_bytes": 62_914_560, "approx_rows": 198_200},
            {"table_name": "daily_user_stats", "total_bytes": 28_311_552, "approx_rows": 34_100},
            {"table_name": "ingest_event_identities", "total_bytes": 19_922_944, "approx_rows": 524_000},
            {"table_name": "platform_http_hourly", "total_bytes": 4_194_304, "approx_rows": 4_320},
        ],
    }
