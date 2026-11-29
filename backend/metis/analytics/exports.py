"""Build CSV bundles from the same scoped aggregates used by Insights."""

from __future__ import annotations

import asyncio
import csv
import io
import json
from datetime import date
from typing import Any, Literal
from unicodedata import normalize
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile

from pydantic import BaseModel, Field

from metis.analytics.repository import AdoptionInterval, AnalyticsRepository

ReportSection = Literal[
    "seats", "spend", "cache", "adoption", "productivity", "mcp", "reliability",
    "changes", "developer",
]


class ReportExportRequest(BaseModel):
    sections: list[ReportSection] = Field(min_length=1, max_length=9)
    days: int = Field(default=30, ge=1, le=365)
    start_date: date | None = None
    end_date: date | None = None
    team: str | None = Field(default=None, max_length=5000)
    agent: str | None = Field(default=None, max_length=1500)
    adoption_interval: AdoptionInterval = "week"
    developer_id: str | None = Field(default=None, min_length=1, max_length=512)


MAX_REPORT_ROWS = 50_000
_MAX_REPORT_BYTES = 32 * 1024 * 1024


_COVERAGE = "reported_requests estimated_requests historical_requests unavailable_requests"
_SPEND = f"cost_usd {_COVERAGE}"
_PROMPT_TOKENS = "input_tokens output_tokens cache_creation_tokens cache_read_tokens"
_DEVELOPER = "user_identifier display_name team_name"
_PERIOD = "requests sessions active_hours errors"
_FILE_COLUMNS = {
    "seat-roster": (
        f"{_DEVELOPER} is_licensed monthly_seat_cost_usd first_seen_at last_seen_at "
        f"status requests sessions active_hours total_tokens {_SPEND}"
    ),
    "seat-summary": (
        "licensed_seats active_7d active_30d dormant_seats dormant_threshold_days "
        "utilization_pct reclaimable_monthly_usd"
    ),
    "spend-summary": f"total_cost_usd total_requests total_tokens {_PROMPT_TOKENS} {_COVERAGE}",
    "spend-daily": f"day {_SPEND} {_PROMPT_TOKENS}",
    "spend-models": f"model requests total_tokens {_SPEND}",
    "spend-teams": f"team_name active_users total_tokens {_SPEND}",
    "spend-developers": f"{_DEVELOPER} requests {_SPEND} {_PROMPT_TOKENS}",
    "spend-reasoning": "model agent_type reasoning_tokens output_tokens reasoning_share_pct requests",
    "spend-right-sizing": (
        "model agent_type total_sessions short_sessions priced_short_sessions short_cost_usd estimated_monthly_savings_usd"
    ),
    "cache-summary": (
        "cache_hit_ratio_pct estimated_savings_usd cache_read_tokens priced_cache_reads "
        "cache_creation_tokens uncached_input_tokens"
    ),
    "cache-daily": "day cache_hit_ratio_pct cache_read_tokens",
    "cache-developers": (
        f"{_DEVELOPER} cache_hit_ratio_pct estimated_savings_usd "
        "cache_read_tokens priced_cache_reads total_prompt_tokens"
    ),
    "adoption-activity": f"period_start active_users is_complete {_PERIOD} sessions_per_user error_rate_pct",
    "adoption-surfaces": "surface users requests",
    "adoption-errors": "error_type count",
    "adoption-tools": "tool_name calls accepted rejected accept_rate_pct avg_duration_ms",
    "adoption-cohorts": "tier label users pct total_requests",
    "adoption-cohorts-by-team": "team_name power regular casual dormant total",
    "adoption-heatmap": "dow hour requests active_users timezone",
    "productivity-summary": "loc_added loc_removed net_loc commits prs loc_per_commit",
    "productivity-daily": "day loc_added loc_removed commits prs",
    "productivity-teams": "team_name loc_added loc_removed net_loc commits prs",
    "session-depth": "bucket sessions avg_cost_usd",
    "mcp-summary": "total_mcp_calls total_tool_calls mcp_share_pct unique_servers",
    "mcp-servers": (
        "server_name calls unique_users accepted rejected accept_rate_pct success_rate_pct avg_duration_ms"
    ),
    "tool-hotspots": (
        "tool_name calls failure_count failure_rate_pct reject_count reject_rate_pct avg_duration_ms p95_duration_ms"
    ),
    "reliability-summary": "total_requests total_errors rate_limit_errors error_rate_pct p50_ms p95_ms p99_ms",
    "reliability-models": "agent_type model requests errors rate_limit_errors error_rate_pct p50_ms p95_ms p99_ms",
    "client-versions": "agent_type client_surface client_version active_users requests last_seen_at",
    "changes": "occurred_at actor category action entity_type entity_id summary changes",
    "developer-daily": f"day {_PERIOD} {_PROMPT_TOKENS} cache_hit_ratio_pct {_SPEND}",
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


def _encode_csv(name: str, rows: list[dict], budget: int) -> bytes:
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


async def _write_csv(archive: ZipFile, name: str, rows: list[dict]) -> None:
    budget = _MAX_REPORT_BYTES - sum(member.file_size for member in archive.filelist)
    content = await asyncio.to_thread(_encode_csv, name, rows, budget)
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
    repo: AnalyticsRepository, org_id: UUID, request: ReportExportRequest
) -> bytes:
    dates = {"days": request.days, "start_date": request.start_date, "end_date": request.end_date}
    filters = {**dates, "team": request.team, "agent": request.agent}
    sections = list(dict.fromkeys(request.sections))
    settings = (await repo.get_app_settings(org_id))["settings"] if (
        "seats" in sections or "adoption" in sections
    ) else {}
    archive_bytes = io.BytesIO()
    with ZipFile(archive_bytes, "w", compression=ZIP_DEFLATED) as archive:
        for section in sections:
            match section:
                case "seats":
                    report = await repo.get_seat_utilization(
                        org_id,
                        dormant_days=settings["default_dormant_days"],
                        user_limit=MAX_REPORT_ROWS + 1,
                        **filters,
                    )
                    await _write_csv(archive, "seat-summary", [report["summary"]])
                    await _write_csv(archive, "seat-roster", report["seats"])
                case "spend":
                    report = await repo.get_spend_and_tokens(org_id, user_limit=MAX_REPORT_ROWS + 1, **filters)
                    await _write_csv(archive, "spend-summary", [report["summary"]])
                    for path, filename in (
                        ("daily", "spend-daily"), ("by_model", "spend-models"),
                        ("by_team", "spend-teams"), ("top_users", "spend-developers"),
                    ):
                        await _write_csv(archive, filename, report[path])
                    breakdown = await repo.get_deep_insights(org_id, section="spend", **filters)
                    await _write_csv(archive, "spend-reasoning", breakdown["reasoning"]["by_model"])
                    await _write_csv(
                        archive,
                        "spend-right-sizing",
                        [_blank_unpriced_right_sizing(r) for r in breakdown["right_sizing"]["candidates"]],
                    )
                case "cache":
                    report = await repo.get_cache_efficiency(org_id, user_limit=MAX_REPORT_ROWS + 1, **filters)
                    await _write_csv(
                        archive,
                        "cache-summary",
                        [_blank_unpriced_cache_savings(report["summary"])],
                    )
                    await _write_csv(archive, "cache-daily", report["daily"])
                    await _write_csv(
                        archive,
                        "cache-developers",
                        [_blank_unpriced_cache_savings(r) for r in report["by_user"]],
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
                    await _write_csv(archive, "adoption-activity", periods)
                    await _write_csv(archive, "adoption-surfaces", report["surfaces"])
                    await _write_csv(archive, "adoption-errors", report["errors"])
                    await _write_csv(archive, "adoption-tools", report["top_tools"])
                    breakdown = await repo.get_deep_insights(
                        org_id, section="adoption", timezone=settings["timezone"], **filters
                    )
                    await _write_csv(archive, "adoption-cohorts", breakdown["cohorts"]["summary"])
                    await _write_csv(archive, "adoption-cohorts-by-team", breakdown["cohorts"]["by_team"])
                    heatmap = breakdown["heatmap"]
                    await _write_csv(archive, "adoption-heatmap", [
                        {**row, "timezone": heatmap["timezone"]} for row in heatmap["cells"]
                    ])
                case "productivity":
                    report = await repo.get_deep_insights(org_id, section="productivity", **filters)
                    await _write_csv(archive, "productivity-summary", [report["productivity"]["summary"]])
                    await _write_csv(archive, "productivity-daily", report["productivity"]["daily"])
                    await _write_csv(archive, "productivity-teams", report["productivity"]["by_team"])
                    await _write_csv(
                        archive,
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
                    await _write_csv(archive, "mcp-summary", [report["mcp"]["summary"]])
                    await _write_csv(archive, "mcp-servers", report["mcp"]["servers"])
                    await _write_csv(archive, "tool-hotspots", report["tool_hotspots"])
                case "reliability":
                    report = await repo.get_deep_insights(org_id, section="reliability", **filters)
                    await _write_csv(archive, "reliability-summary", [report["latency_reliability"]["summary"]])
                    await _write_csv(archive, "reliability-models", report["latency_reliability"]["by_model"])
                    await _write_csv(archive, "client-versions", report["client_versions"])
                case "changes":
                    report = await repo.get_audit_logs(org_id, limit=500, **dates)
                    await _write_csv(archive, "changes", report["changes"])
                case "developer":
                    if not request.developer_id:
                        raise DeveloperReportNotFound
                    report = await repo.get_user_detail(
                        org_id, request.developer_id, agent=request.agent, **dates
                    )
                    if report is None:
                        raise DeveloperReportNotFound
                    await _write_csv(archive, "developer-daily", report["daily"])
    return archive_bytes.getvalue()
