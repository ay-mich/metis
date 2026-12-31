"""Build CSV bundles from the same scoped aggregates used by Insights."""

from __future__ import annotations

import asyncio
import csv
import io
import json
from datetime import date, datetime
from functools import partial
from typing import Any, Literal, assert_never, get_args
from unicodedata import normalize
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from metis.analytics.report_calendar import report_zone
from metis.analytics.repository import AdoptionInterval, AnalyticsRepository

ReportSection = Literal[
    "adoption", "seats", "spend", "cache", "productivity", "reliability", "mcp",
    "captures", "changes", "developer",
]
_REPORT_SECTION_IDS: tuple[ReportSection, ...] = get_args(ReportSection)
_REPORT_LABELS: dict[ReportSection, str] = {
    "seats": "Seat Utilization",
    "cache": "Cache Efficiency",
    "mcp": "MCP",
    "captures": "Prompt Captures",
    "developer": "Selected developer",
}
ADMIN_ONLY_REPORT_SECTIONS = frozenset({"captures"})


class ReportCatalogEntry(BaseModel):
    id: ReportSection
    label: str
    requires_developer: bool = False
    description: str | None = None


class ReportExportCatalog(BaseModel):
    reports: list[ReportCatalogEntry]


def report_export_catalog(*, is_admin: bool) -> ReportExportCatalog:
    return ReportExportCatalog(reports=[
        ReportCatalogEntry(
            id=section,
            label=_REPORT_LABELS.get(section, section.title()),
            requires_developer=section == "developer",
            description=(
                "Capture metadata only. Prompt text, responses, and tool arguments are excluded."
                if section == "captures" else None
            ),
        )
        for section in _REPORT_SECTION_IDS
        if is_admin or section not in ADMIN_ONLY_REPORT_SECTIONS
    ])


class ReportExportRequest(BaseModel):
    sections: list[ReportSection] = Field(min_length=1, max_length=len(_REPORT_SECTION_IDS))
    days: int = Field(default=30, ge=1, le=365)
    start_date: date | None = None
    end_date: date | None = None
    team: str | None = Field(default=None, max_length=5000)
    agent: str | None = Field(default=None, max_length=1500)
    adoption_interval: AdoptionInterval = "week"
    developer_id: str | None = Field(default=None, min_length=1, max_length=512)


MAX_REPORT_ROWS = 50_000
_MAX_REPORT_BYTES = 32 * 1024 * 1024
_TIMESTAMP_COLUMNS = {"first_seen_at", "last_seen_at", "occurred_at"}


_COVERAGE = "reported_requests estimated_requests historical_requests unavailable_requests subscription_requests"
_SPEND = f"cost_usd {_COVERAGE}"
_PROMPT_TOKENS = "input_tokens output_tokens cache_creation_tokens cache_read_tokens"
_DEVELOPER = "user_identifier display_name team_name"
_PERIOD = "requests sessions active_hours errors"
_EXPORTER_FILES = {
    "exporter_tokens": "spend-exporter-tokens",
    "exporter_cost": "spend-exporter-cost",
    "exporter_latency": "reliability-exporter-latency",
    "exporter_reliability_activity": "reliability-exporter-activity",
    "exporter_mcp": "mcp-exporter-counts",
    "exporter_mcp_latency": "mcp-exporter-timing",
    "exporter_productivity": "productivity-exporter-metrics",
}
_EXPORTER_COLUMNS = "agent_type model metric_name source_metric total samples p50_upper_ms p95_upper_ms within_one_second"
_FILE_COLUMNS = {
    **dict.fromkeys(_EXPORTER_FILES.values(), _EXPORTER_COLUMNS),
    "reliability-exporter-latency": "agent_type model metric_name source_metric samples p50_upper_ms p95_upper_ms within_one_second total",
    "seat-roster": (
        f"{_DEVELOPER} is_licensed monthly_seat_cost_usd first_seen_at last_seen_at "
        f"status requests sessions active_hours total_tokens {_SPEND}"
    ),
    "seat-summary": (
        "licensed_seats active_7d active_30d dormant_seats dormant_threshold_days "
        "utilization_pct reclaimable_monthly_usd total_monthly_seat_spend_usd"
    ),
    "spend-summary": f"total_cost_usd total_requests total_tokens {_PROMPT_TOKENS} {_COVERAGE}",
    "spend-daily": f"day {_SPEND} {_PROMPT_TOKENS}",
    "spend-providers": f"agent_type active_users requests total_tokens {_SPEND}",
    "spend-models": f"model requests total_tokens {_SPEND}",
    "spend-teams": f"team_name active_users total_tokens {_SPEND}",
    "spend-developers": f"{_DEVELOPER} requests {_SPEND} {_PROMPT_TOKENS}",
    "spend-reasoning": "model agent_type reasoning_tokens output_tokens reasoning_share_pct requests",
    "spend-right-sizing": (
        "model agent_type total_sessions short_sessions priced_short_sessions short_cost_usd "
        "estimated_monthly_savings_usd comparable_short_sessions replacement_model"
    ),
    "cache-summary": (
        "cache_hit_ratio_pct estimated_savings_usd cache_read_tokens priced_cache_reads "
        "cache_creation_tokens uncached_input_tokens net_cache_savings_usd"
    ),
    "cache-daily": "day cache_hit_ratio_pct cache_read_tokens",
    "cache-session-phase": "phase requests cache_reads prompt_tokens",
    "cache-developers": (
        f"{_DEVELOPER} cache_hit_ratio_pct estimated_savings_usd "
        "cache_read_tokens priced_cache_reads total_prompt_tokens cache_upside_usd"
    ),
    "cache-teams": (
        "team_name active_users cache_hit_ratio_pct estimated_savings_usd "
        "cache_read_tokens priced_cache_reads cache_creation_tokens uncached_input_tokens "
        "total_prompt_tokens cache_upside_usd"
    ),
    "cache-models": (
        "model active_users cache_hit_ratio_pct estimated_savings_usd "
        "cache_read_tokens priced_cache_reads cache_creation_tokens uncached_input_tokens "
        "total_prompt_tokens cache_upside_usd"
    ),
    "adoption-activity": f"period_start active_users is_complete {_PERIOD} sessions_per_user error_rate_pct active_time_source",
    "adoption-surfaces": "surface users requests",
    "adoption-errors": "error_type count",
    "adoption-error-statuses": "status_code count",
    "adoption-tools": "tool_name calls accepted rejected accept_rate_pct avg_duration_ms",
    "adoption-cohorts": "tier label users pct total_requests",
    "adoption-cohorts-by-team": "team_name power regular casual dormant total",
    "adoption-retention": "cohort_week new_developers eligible_week_two retained_week_two eligible_week_four retained_week_four",
    "adoption-provider-mix": "active_developers multi_provider_developers returning_developers",
    "adoption-heatmap": "dow hour requests active_users timezone",
    "productivity-summary": "loc_added loc_removed net_loc commits prs loc_per_commit tool_events successful_tools",
    "productivity-daily": "day loc_added loc_removed commits prs",
    "productivity-teams": "team_name loc_added loc_removed net_loc commits prs",
    "productivity-tool-activity": "day tool_events successful_tools",
    "session-depth": "bucket sessions avg_cost_usd",
    "session-model-mix": "total_sessions model_observed_sessions multi_model_sessions",
    "mcp-summary": "total_mcp_calls total_tool_calls mcp_share_pct unique_servers",
    "mcp-servers": (
        "server_name calls unique_users accepted rejected accept_rate_pct success_rate_pct avg_duration_ms"
    ),
    "tool-hotspots": (
        "tool_name calls failure_count failure_rate_pct reject_count reject_rate_pct avg_duration_ms p95_duration_ms "
        "eligible_failures followups followed_by_success median_recovery_seconds"
    ),
    "reliability-summary": "total_requests total_errors rate_limit_errors error_rate_pct p50_ms p95_ms p99_ms timed_requests",
    "reliability-models": "agent_type model requests errors rate_limit_errors error_rate_pct p50_ms p95_ms p99_ms timed_requests",
    "reliability-daily": "day requests errors rate_limit_errors timed_requests p50_ms p95_ms",
    "reliability-status-errors": "status_code count",
    "client-versions": "agent_type client_surface client_version active_users requests timed_requests p95_ms last_seen_at",
    "telemetry-coverage": (
        "agent_type requests with_usage with_duration with_version with_cost subscription_requests "
        "tool_events with_outcome with_tool_duration exporter_metrics last_seen_at"
    ),
    "imported-billing": "source agent_type team_name measure unit amount covered_days latest_day",
    "imported-adoption": "source agent_type team_name measure day amount",
    "delivery-outcomes": (
        "agent_type pull_requests settled merged median_review_seconds ci_known ci_passed deployments "
        "failure_known failed rework_known rework median_lead_seconds median_recovery_seconds"
    ),
    "changes": "occurred_at actor category action entity_type entity_id summary changes",
    "prompt-captures": f"occurred_at session_id {_DEVELOPER} agent_type model tool_name capture_type content_bytes",
    "developer-summary": (
        f"{_DEVELOPER} status is_licensed monthly_seat_cost_usd first_seen_at last_seen_at "
        f"total_cost_usd {_COVERAGE} total_requests sessions active_hours active_time_source "
        f"errors error_rate_pct avg_latency_ms tool_calls total_tokens {_PROMPT_TOKENS} "
        "cache_hit_ratio_pct estimated_savings_usd priced_cache_reads"
    ),
    "developer-daily": f"day {_PERIOD} {_PROMPT_TOKENS} cache_hit_ratio_pct {_SPEND} active_time_source",
    "developer-models": f"model requests total_tokens {_SPEND}",
    "developer-surfaces": f"surface requests {_SPEND}",
    "developer-tools": "tool_name calls accepted rejected failed accept_rate_pct avg_duration_ms",
}


class DeveloperReportNotFound(Exception):
    """The requested developer is absent from this workspace."""


class ReportExportTooLarge(Exception):
    """An export exceeds its row or byte budget."""


def _csv_value(value: Any) -> Any:
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, str) and (
        value.startswith(("\t", "\r", "\n"))
        or normalize("NFKC", value).lstrip().startswith(("=", "+", "-", "@"))
    ):
        return "'" + value
    return value


def _encode_csv(name: str, rows: list[dict], budget: int, timezone: ZoneInfo | None = None) -> bytes:
    if len(rows) > MAX_REPORT_ROWS:
        raise ReportExportTooLarge
    columns = _FILE_COLUMNS[name].split()
    output = io.BytesIO()
    with io.TextIOWrapper(output, encoding="utf-8-sig", newline="", write_through=True) as text:
        writer = csv.writer(text)
        writer.writerow(columns)
        if output.tell() > budget:
            raise ReportExportTooLarge
        for row in rows:
            values = {**row, "monthly_seat_cost_usd": row.get("monthly_seat_cost")}
            if timezone is not None:
                for column in _TIMESTAMP_COLUMNS.intersection(values):
                    timestamp = values[column]
                    if isinstance(timestamp, str) and timestamp:
                        timestamp = datetime.fromisoformat(timestamp)
                    if isinstance(timestamp, datetime) and timestamp.tzinfo is not None:
                        values[column] = timestamp.astimezone(timezone).isoformat()
            coverage = row.get("cost_coverage")
            if coverage is not None:
                values.update({f"{kind}_requests": count for kind, count in coverage.items()})
                if coverage["unavailable"] and not any(
                    coverage[key] for key in ("reported", "estimated", "historical")
                ):
                    for key in ("cost_usd", "total_cost_usd"):
                        if not values.get(key):
                            values[key] = None
            writer.writerow([_csv_value(values.get(key)) for key in columns])
            if output.tell() > budget:
                raise ReportExportTooLarge
        return output.getvalue()


async def _write_csv(archive: ZipFile, name: str, rows: list[dict], *, timezone: ZoneInfo) -> None:
    budget = _MAX_REPORT_BYTES - sum(member.file_size for member in archive.filelist)
    content = await asyncio.to_thread(_encode_csv, name, rows, budget, timezone)
    archive.writestr(f"{name}.csv", content)


def _blank_unpriced_right_sizing(row: dict[str, Any]) -> dict[str, Any]:
    if row.get("priced_short_sessions", 0) == 0:
        return {**row, "short_cost_usd": None, "estimated_monthly_savings_usd": None}
    return row


def _blank_unpriced_cache_savings(row: dict[str, Any]) -> dict[str, Any]:
    if row.get("priced_cache_reads", 0) == 0 and (row.get("cache_read_tokens") or 0) > 0:
        return {**row, "estimated_savings_usd": None}
    return row


async def build_report_archive(
    repo: AnalyticsRepository, org_id: UUID, request: ReportExportRequest, preferences: dict[str, Any],
) -> bytes:
    dates = {"days": request.days, "start_date": request.start_date, "end_date": request.end_date,
             "timezone": preferences["timezone"]}
    filters = {**dates, "team": request.team, "agent": request.agent}
    sections = list(dict.fromkeys(request.sections))
    archive_bytes = io.BytesIO()
    with ZipFile(archive_bytes, "w", compression=ZIP_DEFLATED) as archive:
        write = partial(_write_csv, archive, timezone=report_zone(preferences["timezone"]))

        async def write_exporter_metrics(report: dict[str, Any]) -> None:
            for key, filename in _EXPORTER_FILES.items():
                if rows := report.get(key):
                    await write(filename, rows)

        for section in sections:
            match section:
                case "seats":
                    report = await repo.get_seat_utilization(
                        org_id,
                        dormant_days=preferences["default_dormant_days"],
                        user_limit=MAX_REPORT_ROWS + 1,
                        **filters,
                    )
                    await write("seat-summary", [report["summary"]])
                    await write("seat-roster", report["seats"])
                case "spend":
                    report = await repo.get_spend_and_tokens(org_id, user_limit=MAX_REPORT_ROWS + 1, **filters)
                    await write("spend-summary", [report["summary"]])
                    for path, filename in (
                        ("daily", "spend-daily"), ("by_model", "spend-models"),
                        ("by_team", "spend-teams"), ("top_users", "spend-developers"),
                    ):
                        await write(filename, report[path])
                    if report.get("by_provider"):
                        await write("spend-providers", report["by_provider"])
                    breakdown = await repo.get_deep_insights(org_id, section="spend", **filters)
                    await write("spend-reasoning", breakdown["reasoning"]["by_model"])
                    await write_exporter_metrics(breakdown)
                    if breakdown.get("imported_billing"):
                        await write("imported-billing", breakdown["imported_billing"])
                    await write(
                        "spend-right-sizing",
                        [_blank_unpriced_right_sizing(r) for r in breakdown["right_sizing"]["candidates"]],
                    )
                case "cache":
                    report = await repo.get_cache_efficiency(org_id, user_limit=MAX_REPORT_ROWS + 1, **filters)
                    await write(
                        "cache-summary",
                        [_blank_unpriced_cache_savings(report["summary"])],
                    )
                    await write("cache-daily", report["daily"])
                    if report.get("session_phases"):
                        await write("cache-session-phase", report["session_phases"])
                    await write(
                        "cache-developers",
                        [_blank_unpriced_cache_savings(r) for r in report["by_user"]],
                    )
                    if report.get("by_team"):
                        await write(
                            "cache-teams",
                            [_blank_unpriced_cache_savings(r) for r in report["by_team"]],
                        )
                    if report.get("by_model"):
                        await write(
                            "cache-models",
                            [_blank_unpriced_cache_savings(r) for r in report["by_model"]],
                        )
                case "adoption":
                    report = await repo.get_weekly_adoption(
                        org_id, interval=request.adoption_interval, **filters
                    )
                    periods = report.get("periods")
                    if periods is None:
                        periods = [
                            {**row, "period_start": row["week_start"], "active_users": row["wau"]}
                            for row in report["weekly"]
                        ]
                    await write("adoption-activity", periods)
                    await write("adoption-surfaces", report["surfaces"])
                    await write("adoption-errors", report["errors"])
                    if report.get("errors_by_status"):
                        await write("adoption-error-statuses", report["errors_by_status"])
                    await write("adoption-tools", report["top_tools"])
                    breakdown = await repo.get_deep_insights(
                        org_id, section="adoption", **filters
                    )
                    await write("adoption-cohorts", breakdown["cohorts"]["summary"])
                    await write("adoption-cohorts-by-team", breakdown["cohorts"]["by_team"])
                    if breakdown.get("adoption_retention"):
                        await write("adoption-retention", breakdown["adoption_retention"])
                    if breakdown.get("adoption_mix"):
                        await write("adoption-provider-mix", [breakdown["adoption_mix"]])
                    if breakdown.get("imported_adoption"):
                        await write("imported-adoption", breakdown["imported_adoption"])
                    heatmap = breakdown["heatmap"]
                    await write("adoption-heatmap", [
                        {**row, "timezone": heatmap["timezone"]} for row in heatmap["cells"]
                    ])
                case "productivity":
                    report = await repo.get_deep_insights(org_id, section="productivity", **filters)
                    await write_exporter_metrics(report)
                    await write("productivity-summary", [report["productivity"]["summary"]])
                    await write("productivity-daily", report["productivity"]["daily"])
                    await write("productivity-teams", report["productivity"]["by_team"])
                    if report["productivity"].get("tool_activity"):
                        await write("productivity-tool-activity", report["productivity"]["tool_activity"])
                    if "model_observed_sessions" in report["session_depth"].get("summary", {}):
                        await write("session-model-mix", [report["session_depth"]["summary"]])
                    if report.get("delivery_outcomes"):
                        await write("delivery-outcomes", report["delivery_outcomes"])
                    await write(
                        "session-depth",
                        [
                            {
                                **row,
                                "avg_cost_usd": (
                                    row["avg_cost_usd"]
                                    if row.get("priced_sessions", row.get("sessions", 0))
                                    else None
                                ),
                            }
                            for row in report["session_depth"]["buckets"]
                        ],
                    )
                case "mcp":
                    report = await repo.get_deep_insights(org_id, section="mcp", **filters)
                    await write_exporter_metrics(report)
                    await write("mcp-summary", [report["mcp"]["summary"]])
                    await write("mcp-servers", report["mcp"]["servers"])
                    await write("tool-hotspots", report["tool_hotspots"])
                case "reliability":
                    report = await repo.get_deep_insights(org_id, section="reliability", **filters)
                    await write("reliability-summary", [report["latency_reliability"]["summary"]])
                    await write("reliability-models", report["latency_reliability"]["by_model"])
                    await write("reliability-daily", report["latency_reliability"]["daily"])
                    if report["latency_reliability"].get("errors_by_status"):
                        await write("reliability-status-errors", report["latency_reliability"]["errors_by_status"])
                    await write("client-versions", report["client_versions"])
                    if report.get("telemetry_coverage"):
                        await write("telemetry-coverage", report["telemetry_coverage"])
                    await write_exporter_metrics(report)
                case "changes":
                    report = await repo.get_audit_logs(org_id, limit=MAX_REPORT_ROWS + 1, **dates)
                    await write("changes", report["changes"])
                case "captures":
                    captures = await repo.get_capture_export_rows(org_id, limit=MAX_REPORT_ROWS + 1, **filters)
                    await write("prompt-captures", captures)
                case "developer":
                    if not request.developer_id:
                        raise DeveloperReportNotFound
                    report = await repo.get_user_detail(
                        org_id,
                        request.developer_id,
                        dormant_days=preferences.get("default_dormant_days", 14),
                        agent=request.agent,
                        **dates,
                    )
                    if report is None:
                        raise DeveloperReportNotFound
                    summary_row = _blank_unpriced_cache_savings({
                        **(report.get("profile") or {"user_identifier": request.developer_id}),
                        **(report.get("summary") or {}),
                    })
                    await write("developer-summary", [summary_row])
                    await write("developer-daily", report.get("daily", []))
                    await write("developer-models", report.get("by_model", []))
                    await write("developer-surfaces", report.get("surfaces", []))
                    await write("developer-tools", report.get("top_tools", []))
                case _:
                    assert_never(section)
    return archive_bytes.getvalue()
