from __future__ import annotations

import argparse
import gzip
import io
import logging
import random
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

import httpx
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
)
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import (
    ExportMetricsServiceRequest,
)
from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue
from opentelemetry.proto.logs.v1.logs_pb2 import LogRecord, ResourceLogs, ScopeLogs
from opentelemetry.proto.metrics.v1.metrics_pb2 import (
    AggregationTemporality,
    Metric,
    NumberDataPoint,
    ResourceMetrics,
    ScopeMetrics,
    Sum,
)
from opentelemetry.proto.resource.v1.resource_pb2 import Resource

from metis.models import ActivityMetric, ApiEvent, IngestItem, ToolEvent

if TYPE_CHECKING:
    from uuid import UUID

    import asyncpg

    from metis.analytics.repository import AnalyticsRepository
    from metis.ingest.worker import IngestWorker

logger = logging.getLogger("metis.sim")

TEAMS = ["Platform", "Core Product", "Data & ML", "Mobile", "Infrastructure", "Security"]
MODELS = [
    ("claude-sonnet-4-20250514", 0.65, 3.0, 15.0, 3.75, 0.30),
    ("claude-opus-4-20250514", 0.20, 15.0, 75.0, 18.75, 1.50),
    ("claude-haiku-4-5-20251001", 0.15, 0.8, 4.0, 1.00, 0.08),
]
TOOLS = ["Read", "Edit", "Bash", "Grep", "Glob", "Write", "MCP:github", "MCP:linear"]


def _kv(key: str, value: str | float | bool) -> KeyValue:
    av = AnyValue()
    if isinstance(value, bool):
        av.bool_value = value
    elif isinstance(value, int):
        av.int_value = value
    elif isinstance(value, float):
        av.double_value = value
    else:
        av.string_value = str(value)
    return KeyValue(key=key, value=av)


def simulate(
    endpoint: str,
    api_key: str,
    num_seats: int = 120,
    days: int = 30,
    dormant_ratio: float = 0.18,
    seat_cost: float = 30.0,
) -> None:
    rng = random.Random(42)
    base_url = endpoint.rstrip("/")
    headers_pb = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/x-protobuf",
        "Content-Encoding": "gzip",
    }

    # 1. Build 120-person roster & upload via CSV import endpoint
    seats = []
    csv_buf = io.StringIO()
    csv_buf.write("email,display_name,team_name,monthly_seat_cost\n")
    for i in range(1, num_seats + 1):
        team = TEAMS[(i - 1) % len(TEAMS)]
        email = f"dev{i:03d}@acme.dev"
        name = f"Engineer {i:03d}"
        is_dormant = i > int(num_seats * (1.0 - dormant_ratio))
        surface = "desktop" if rng.random() < 0.32 else "cli"
        seats.append((email, name, team, is_dormant, surface, str(uuid.uuid5(uuid.NAMESPACE_DNS, email))))
        csv_buf.write(f"{email},{name},{team},{seat_cost:.2f}\n")

    with httpx.Client(timeout=30.0) as client:
        resp = client.post(
            f"{base_url}/api/v1/seats/import",
            files={"file": ("roster.csv", csv_buf.getvalue().encode("utf-8"), "text/csv")},
        )
        resp.raise_for_status()
        print(f"Imported {resp.json().get('imported')} licensed seats.")

        now = datetime.now(UTC)
        total_logs = 0
        total_metrics = 0

        for day_offset in range(days - 1, -1, -1):
            day_dt = now - timedelta(days=day_offset)
            is_weekend = day_dt.weekday() >= 5
            log_records: list[LogRecord] = []
            session_dps: list[NumberDataPoint] = []
            active_time_dps: list[NumberDataPoint] = []

            for email, _name, team, is_dormant, surface, acct_uuid in seats:
                if is_dormant:
                    continue
                active_prob = 0.15 if is_weekend else 0.72
                if rng.random() > active_prob:
                    continue

                sessions_today = rng.randint(1, 3)
                for _ in range(sessions_today):
                    session_id = str(uuid.uuid4())
                    ts_dt = day_dt.replace(
                        hour=rng.randint(8, 19),
                        minute=rng.randint(0, 59),
                        second=rng.randint(0, 59),
                    )
                    ts_ns = int(ts_dt.timestamp() * 1_000_000_000)

                    # Emit session.count + active_time.total metric points
                    common_metric_attrs = [
                        _kv("user.email", email),
                        _kv("user.account_uuid", acct_uuid),
                        _kv("team.name", team),
                        _kv("session.id", session_id),
                        _kv("client.surface", surface),
                    ]
                    session_dps.append(
                        NumberDataPoint(
                            attributes=common_metric_attrs,
                            time_unix_nano=ts_ns,
                            as_int=1,
                        )
                    )
                    active_time_dps.append(
                        NumberDataPoint(
                            attributes=common_metric_attrs,
                            time_unix_nano=ts_ns,
                            as_double=float(rng.randint(180, 1800)),
                        )
                    )

                    # Emit API requests + tool calls for this session
                    n_reqs = rng.randint(3, 12)
                    for req_idx in range(n_reqs):
                        req_ns = ts_ns + req_idx * 15_000_000_000
                        r_pick = rng.random()
                        cum = 0.0
                        chosen = MODELS[0]
                        for m in MODELS:
                            cum += m[1]
                            if r_pick <= cum:
                                chosen = m
                                break
                        model_name, _, inp_p, out_p, cw_p, cr_p = chosen

                        inp = rng.randint(400, 4500)
                        out = rng.randint(150, 2200)
                        cache_create = rng.randint(1000, 18000) if req_idx == 0 else rng.randint(0, 2000)
                        # Vary cache hit efficiency across users
                        cache_read = rng.randint(8000, 65000) if (hash(email) % 5 != 0) else rng.randint(500, 4000)
                        cost = (
                            inp * inp_p + out * out_p + cache_create * cw_p + cache_read * cr_p
                        ) / 1_000_000.0

                        log_records.append(
                            LogRecord(
                                time_unix_nano=req_ns,
                                attributes=[
                                    _kv("event.name", "claude_code.api_request"),
                                    _kv("user.email", email),
                                    _kv("user.account_uuid", acct_uuid),
                                    _kv("team.name", team),
                                    _kv("session.id", session_id),
                                    _kv("client.surface", surface),
                                    _kv("model", model_name),
                                    _kv("input_tokens", inp),
                                    _kv("output_tokens", out),
                                    _kv("cache_creation_tokens", cache_create),
                                    _kv("cache_read_tokens", cache_read),
                                    _kv("cost_usd", round(cost, 6)),
                                    _kv("duration_ms", rng.randint(600, 4500)),
                                ],
                            )
                        )

                        # Occasional API error (~2%)
                        if rng.random() < 0.02:
                            status_code = rng.choice([429, 529, 500])
                            log_records.append(
                                LogRecord(
                                    time_unix_nano=req_ns + 500_000_000,
                                    attributes=[
                                        _kv("event.name", "claude_code.api_error"),
                                        _kv("user.email", email),
                                        _kv("user.account_uuid", acct_uuid),
                                        _kv("team.name", team),
                                        _kv("session.id", session_id),
                                        _kv("client.surface", surface),
                                        _kv("model", model_name),
                                        _kv("status_code", status_code),
                                        _kv("error", f"HTTP {status_code} rate limit"),
                                        _kv("duration_ms", rng.randint(200, 1200)),
                                    ],
                                )
                            )

                        # Tool calls (~65% of requests)
                        if rng.random() < 0.65:
                            tool = rng.choice(TOOLS)
                            accepted = rng.random() < 0.88
                            log_records.append(
                                LogRecord(
                                    time_unix_nano=req_ns + 1_000_000_000,
                                    attributes=[
                                        _kv("event.name", "claude_code.tool_result"),
                                        _kv("user.email", email),
                                        _kv("user.account_uuid", acct_uuid),
                                        _kv("team.name", team),
                                        _kv("session.id", session_id),
                                        _kv("client.surface", surface),
                                        _kv("tool_name", tool),
                                        _kv("decision", "accept" if accepted else "reject"),
                                        _kv("success", accepted and rng.random() < 0.94),
                                        _kv("duration_ms", rng.randint(25, 2500)),
                                    ],
                                )
                            )

            # Send logs batch for this day
            if log_records:
                log_req = ExportLogsServiceRequest(
                    resource_logs=[
                        ResourceLogs(
                            resource=Resource(
                                attributes=[
                                    _kv("service.name", "claude-code"),
                                    _kv("service.version", "1.0.50"),
                                ]
                            ),
                            scope_logs=[ScopeLogs(log_records=log_records)],
                        )
                    ]
                )
                r = client.post(
                    f"{base_url}/v1/logs",
                    content=gzip.compress(log_req.SerializeToString()),
                    headers=headers_pb,
                )
                r.raise_for_status()
                total_logs += len(log_records)

            # Send metrics batch for this day
            if session_dps:
                met_req = ExportMetricsServiceRequest(
                    resource_metrics=[
                        ResourceMetrics(
                            resource=Resource(
                                attributes=[_kv("service.name", "claude-code")]
                            ),
                            scope_metrics=[
                                ScopeMetrics(
                                    metrics=[
                                        Metric(
                                            name="claude_code.session.count",
                                            sum=Sum(
                                                data_points=session_dps,
                                                aggregation_temporality=AggregationTemporality.AGGREGATION_TEMPORALITY_DELTA,
                                                is_monotonic=True,
                                            ),
                                        ),
                                        Metric(
                                            name="claude_code.active_time.total",
                                            sum=Sum(
                                                data_points=active_time_dps,
                                                aggregation_temporality=AggregationTemporality.AGGREGATION_TEMPORALITY_DELTA,
                                                is_monotonic=True,
                                            ),
                                        ),
                                    ]
                                )
                            ],
                        )
                    ]
                )
                r = client.post(
                    f"{base_url}/v1/metrics",
                    content=gzip.compress(met_req.SerializeToString()),
                    headers=headers_pb,
                )
                r.raise_for_status()
                total_metrics += len(session_dps) + len(active_time_dps)

        print(
            f"Simulation complete: sent {total_logs:,} OTLP log events and "
            f"{total_metrics:,} OTLP metric points across {days} days for {num_seats} seats."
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
    async with pool.acquire() as conn:
        has_data = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM api_events WHERE org_id = $1 LIMIT 1)",
            org_id,
        )
    if has_data:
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

    await repo.import_roster(org_id, roster_rows)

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

                for req_idx in range(rng.randint(3, 12)):
                    req_dt = ts_dt + timedelta(seconds=req_idx * 15)
                    r_pick = rng.random()
                    cum = 0.0
                    chosen = MODELS[0]
                    for m in MODELS:
                        cum += m[1]
                        if r_pick <= cum:
                            chosen = m
                            break
                    model_name, _, inp_p, out_p, cw_p, cr_p = chosen

                    inp = rng.randint(400, 4500)
                    out = rng.randint(150, 2200)
                    cache_create = (
                        rng.randint(1000, 18000) if req_idx == 0 else rng.randint(0, 2000)
                    )
                    cache_read = (
                        rng.randint(8000, 65000)
                        if (hash(email) % 5 != 0)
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

                    day_items.append(
                        ApiEvent(
                            org_id=org_id,
                            occurred_at=req_dt,
                            session_id=session_id,
                            user_identifier=email,
                            account_uuid=acct_uuid,
                            team_name=team,
                            agent_type="claude_code",
                            client_surface=surface,
                            client_version="1.0.50",
                            model=model_name,
                            event_type="api_request",
                            input_tokens=inp,
                            output_tokens=out,
                            cache_read_tokens=cache_read,
                            cache_creation_tokens=cache_create,
                            cost_usd=cost,
                            duration_ms=rng.randint(600, 4500),
                        )
                    )

                    if rng.random() < 0.02:
                        status_code = rng.choice([429, 529, 500])
                        err_type = {429: "rate_limit", 529: "overloaded", 500: "server_error"}[
                            status_code
                        ]
                        day_items.append(
                            ApiEvent(
                                org_id=org_id,
                                occurred_at=req_dt + timedelta(milliseconds=500),
                                session_id=session_id,
                                user_identifier=email,
                                account_uuid=acct_uuid,
                                team_name=team,
                                agent_type="claude_code",
                                client_surface=surface,
                                client_version="1.0.50",
                                model=model_name,
                                event_type="api_error",
                                input_tokens=0,
                                output_tokens=0,
                                cache_read_tokens=0,
                                cache_creation_tokens=0,
                                cost_usd=Decimal(0),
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
                                occurred_at=req_dt + timedelta(seconds=1),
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


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Simulate a 120-person Claude Code team sending OTLP/HTTP telemetry to Metis."
    )
    parser.add_argument("--endpoint", default="http://localhost:8000", help="Metis base URL")
    parser.add_argument("--key", required=True, help="Metis ingest API key (mt_live_...)")
    parser.add_argument("--seats", type=int, default=120, help="Total licensed seats")
    parser.add_argument("--days", type=int, default=30, help="Days of history to generate")
    parser.add_argument("--dormant-ratio", type=float, default=0.18, help="Fraction of dormant seats")
    args = parser.parse_args()
    simulate(
        endpoint=args.endpoint,
        api_key=args.key,
        num_seats=args.seats,
        days=args.days,
        dormant_ratio=args.dormant_ratio,
    )


if __name__ == "__main__":
    main()
