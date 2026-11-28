import { useMemo } from "react";
import { Activity, Clock } from "lucide-react";
import { DataTable, InsightsPanel, KpiCard, type Column } from "../components/ui";
import { getAgentLabel } from "../lib/agents";
import { formatDate, useAppSettings } from "../lib/localization";
import { type ClientVersionRow, type DeepInsightSections, type InsightCard, type LatencyReliabilityRow } from "../lib/api";

export function Reliability({ latency_reliability: latencyRel, client_versions: clientVersions }: DeepInsightSections["reliability"]) {
  const appSettings = useAppSettings();
  const latencyColumns = useMemo<Column<LatencyReliabilityRow>[]>(
    () => [
      {
        key: "model",
        label: "Model",
        tooltipKey: "rel_model",
        sortValue: (r) => r.model,
        cellClassName: "font-mono text-xs font-medium text-slate-900",
        render: (r) => r.model,
      },
      {
        key: "agent_type",
        label: "Provider",
        tooltipKey: "rel_agent",
        sortValue: (r) => r.agent_type,
        searchValue: (r) => `${getAgentLabel(r.agent_type)} ${r.agent_type}`,
        cellClassName: "text-xs text-slate-600",
        render: (r) => getAgentLabel(r.agent_type),
      },
      {
        key: "requests",
        label: "Requests",
        tooltipKey: "rel_requests",
        align: "right",
        sortValue: (r) => r.requests,
        cellClassName: "tabular-nums text-slate-800",
        render: (r) => r.requests.toLocaleString(),
      },
      {
        key: "p50_ms",
        label: "P50",
        tooltipKey: "rel_p50_ms",
        align: "right",
        sortValue: (r) => r.p50_ms,
        cellClassName: "tabular-nums text-slate-700",
        render: (r) => (r.p50_ms > 0 ? `${Math.round(r.p50_ms).toLocaleString()} ms` : "—"),
      },
      {
        key: "p95_ms",
        label: "P95",
        tooltipKey: "rel_p95_ms",
        align: "right",
        sortValue: (r) => r.p95_ms,
        cellClassName: "tabular-nums font-medium text-slate-900",
        render: (r) => (r.p95_ms > 0 ? `${Math.round(r.p95_ms).toLocaleString()} ms` : "—"),
      },
      {
        key: "p99_ms",
        label: "P99",
        tooltipKey: "rel_p99_ms",
        align: "right",
        sortValue: (r) => r.p99_ms,
        cellClassName: "tabular-nums text-slate-600",
        render: (r) => (r.p99_ms > 0 ? `${Math.round(r.p99_ms).toLocaleString()} ms` : "—"),
      },
      {
        key: "rate_limit_errors",
        label: "429 / 529",
        tooltipKey: "rel_rate_limits",
        align: "right",
        sortValue: (r) => r.rate_limit_errors,
        cellClassName: "tabular-nums",
        render: (r) => (
          <span className={r.rate_limit_errors > 0 ? "font-medium text-amber-700" : "text-slate-400"}>
            {r.rate_limit_errors.toLocaleString()}
          </span>
        ),
      },
      {
        key: "error_rate_pct",
        label: "Error Rate",
        tooltipKey: "rel_error_rate",
        align: "right",
        sortValue: (r) => r.error_rate_pct,
        cellClassName: "tabular-nums",
        render: (r) => (
          <span className={r.error_rate_pct >= 2 ? "font-medium text-rose-600" : "text-slate-700"}>
            {r.error_rate_pct}%
          </span>
        ),
      },
    ],
    []
  );

  const clientVersionColumns = useMemo<Column<ClientVersionRow>[]>(
    () => [
      {
        key: "agent_type",
        label: "Provider",
        tooltipKey: "client_agent",
        sortValue: (r) => r.agent_type,
        searchValue: (r) => `${getAgentLabel(r.agent_type)} ${r.agent_type}`,
        cellClassName: "font-medium text-slate-900",
        render: (r) => getAgentLabel(r.agent_type),
      },
      {
        key: "client_version",
        label: "Client Version",
        tooltipKey: "client_version",
        sortValue: (r) => r.client_version,
        cellClassName: "font-mono text-xs text-slate-800",
        render: (r) => r.client_version,
      },
      {
        key: "client_surface",
        label: "Surface",
        tooltipKey: "client_surface",
        sortValue: (r) => r.client_surface,
        cellClassName: "text-xs uppercase tracking-wide text-slate-500",
        render: (r) => r.client_surface,
      },
      {
        key: "active_users",
        label: "Active Users",
        tooltipKey: "client_active_users",
        align: "right",
        sortValue: (r) => r.active_users,
        cellClassName: "tabular-nums font-medium text-slate-900",
        render: (r) => r.active_users.toLocaleString(),
      },
      {
        key: "requests",
        label: "Requests",
        tooltipKey: "client_requests",
        align: "right",
        sortValue: (r) => r.requests,
        cellClassName: "tabular-nums text-slate-700",
        render: (r) => r.requests.toLocaleString(),
      },
      {
        key: "last_seen_at",
        label: "Last Seen",
        tooltipKey: "client_last_seen",
        align: "right",
        sortValue: (r) => r.last_seen_at ?? "",
        cellClassName: "text-xs tabular-nums text-slate-500",
        render: (r) => (r.last_seen_at ? formatDate(r.last_seen_at, appSettings) : "—"),
      },
    ],
    [appSettings]
  );

  const highlights: InsightCard[] = [];
  if (latencyRel.summary.rate_limit_errors > 0) {
    highlights.push({
      id: "rate_limits",
      kind: "outlier",
      severity: "warning",
      title: "Rate limits and overload",
      metric: `${latencyRel.summary.rate_limit_errors.toLocaleString()} errors`,
      detail: "Use the model breakdown to see which models received rate-limit or overload responses in the selected period.",
    });
  }
  if (latencyRel.summary.p95_ms > 0) {
    highlights.push({
      id: "p95_latency",
      kind: "benchmark",
      severity: "info",
      title: "Response time at the 95th percentile",
      metric: `${Math.round(latencyRel.summary.p95_ms).toLocaleString()} ms`,
      detail: "95% of requests with recorded duration finished within this time. Compare P95 and P50 in the model breakdown to see how far slower responses deviate from the median.",
    });
  }

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <KpiCard
          label="Model P95 Latency"
          value={
            latencyRel.summary.p95_ms > 0
              ? `${Math.round(latencyRel.summary.p95_ms).toLocaleString()} ms`
              : "—"
          }
          subtext={
            latencyRel.summary.p50_ms > 0
              ? `P50: ${Math.round(latencyRel.summary.p50_ms).toLocaleString()} ms · P99: ${Math.round(latencyRel.summary.p99_ms).toLocaleString()} ms`
              : "No latency telemetry recorded"
          }
          tooltipKey="latency_p95"
          icon={<Activity className="h-4 w-4" />}
        />
        <KpiCard
          label="Rate-Limit Errors (429/529)"
          value={latencyRel.summary.rate_limit_errors.toLocaleString()}
          subtext={`${latencyRel.summary.total_errors.toLocaleString()} total errors (${latencyRel.summary.error_rate_pct}% error rate)`}
          accent={latencyRel.summary.rate_limit_errors > 0 ? "amber" : "default"}
          tooltipKey="rate_limit_errors"
          icon={<Clock className="h-4 w-4" />}
        />
        <KpiCard
          label="API Error Rate"
          value={latencyRel.summary.total_requests + latencyRel.summary.total_errors > 0 ? `${latencyRel.summary.error_rate_pct}%` : "—"}
          subtext={`${latencyRel.summary.total_errors.toLocaleString()} recorded API errors`}
          tooltipKey="reliability_error_rate"
        />
      </div>

      <InsightsPanel
        storageKey="reliability"
        title="Reliability Insights"
        headline={latencyRel.summary.total_requests + latencyRel.summary.total_errors > 0 ? `API error rate of ${latencyRel.summary.error_rate_pct}% for this date range.` : "No API request or error telemetry in this date range."}
        highlights={highlights}
      />

      <DataTable
        title="Model Latency and API Errors"
        titleTooltipKey="latency_reliability_table"
        rows={latencyRel.by_model}
        columns={latencyColumns}
        rowKey={(r) => `${r.agent_type}:${r.model}`}
        defaultSortKey="requests"
        defaultSortDir="desc"
        searchPlaceholder="Search models or providers…"
        emptyMessage="No model request or error telemetry recorded in this window."
      />

      <DataTable
        title="Client Versions"
        titleTooltipKey="client_versions_table"
        rows={clientVersions}
        columns={clientVersionColumns}
        rowKey={(r) => `${r.agent_type}:${r.client_surface}:${r.client_version}`}
        defaultSortKey="active_users"
        defaultSortDir="desc"
        searchPlaceholder="Search provider or version…"
        emptyMessage="No client version metadata recorded in this window."
      />
    </div>
  );
}
