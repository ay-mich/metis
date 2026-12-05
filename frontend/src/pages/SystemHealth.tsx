import { useCallback, useMemo, useState } from "react";
import {
  Area,
  Bar,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  Activity,
  AlertTriangle,
  ArrowDownUp,
  CheckCircle2,
  Cpu,
  Database,
  LogIn,
  MailWarning,
  RefreshCw,
  Server,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";
import { AnalyticsError } from "../components/AnalyticsError";
import {
  DataTable,
  InfoTooltip,
  InsightsPanel,
  KpiCard,
  PageHeading,
  type Column,
} from "../components/ui";
import { ChartCard } from "../components/ui/ChartCard";
import {
  api,
  formatBytes,
  formatNumber,
  formatRelativeTime,
  type DlqEventStatus,
  type PlatformAuthEvent,
  type PlatformDlqEvent,
  type PlatformRouteRow,
  type PlatformTableStorage,
} from "../lib/api";
import { useChartTheme } from "../lib/chartTheme";
import { formatDateTime, useAppSettings, useLocalization } from "../lib/localization";
import { useAnalyticsData } from "../lib/useAnalyticsData";

interface SystemHealthProps {
  days: number;
  startDate?: string;
  endDate?: string;
}

const ROUTE_GROUP_LABELS: Record<string, string> = {
  otlp_logs: "OTLP Logs (/v1/logs)",
  otlp_metrics: "OTLP Metrics (/v1/metrics)",
  otlp_traces: "OTLP Traces (/v1/traces)",
  analytics_api: "Dashboard API (/api/v1/*)",
  auth_api: "Auth API (/api/v1/auth/*)",
  system_api: "System Health API",
  health: "Health Probes (/healthz, /readyz)",
  installer: "Installer (/install)",
  static_ui: "Web UI Assets",
  other: "Other",
};

const DLQ_STATUS_STYLES: Record<DlqEventStatus, string> = {
  quarantined: "bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-200",
  acknowledged: "bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-200",
  resolved: "bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-200",
};

function formatUptime(totalSec: number): string {
  const sec = Math.max(0, Math.floor(totalSec));
  const d = Math.floor(sec / 86400);
  const h = Math.floor((sec % 86400) / 3600);
  const m = Math.floor((sec % 3600) / 60);
  if (d > 0) return `${d}d ${h}h ${m}m`;
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m ${sec % 60}s`;
}

function formatBytesAxis(value: number): string {
  if (value >= 1_073_741_824) return `${(value / 1_073_741_824).toFixed(1)}G`;
  if (value >= 1_048_576) return `${(value / 1_048_576).toFixed(0)}M`;
  if (value >= 1_024) return `${(value / 1_024).toFixed(0)}K`;
  return `${value}B`;
}

export function SystemHealth({ days, startDate, endDate }: SystemHealthProps) {
  const chartTheme = useChartTheme();
  const appSettings = useAppSettings();
  const { formatChartDate } = useLocalization();
  const [updatingDlqId, setUpdatingDlqId] = useState<number | null>(null);
  const [dlqError, setDlqError] = useState<string | null>(null);

  const load = useCallback(
    (signal: AbortSignal) => api.systemHealth(days, startDate, endDate, signal),
    [days, startDate, endDate]
  );
  const { data, failed, refreshing, retry } = useAnalyticsData(load);

  const handleUpdateDlqStatus = useCallback(
    async (eventId: number, nextStatus: DlqEventStatus) => {
      setUpdatingDlqId(eventId);
      setDlqError(null);
      try {
        await api.updateDlqStatus(eventId, nextStatus);
        retry();
      } catch {
        setDlqError(`Could not update DLQ event #${eventId}. Please try again.`);
      } finally {
        setUpdatingDlqId(null);
      }
    },
    [retry]
  );

  const routeColumns = useMemo<Column<PlatformRouteRow>[]>(
    () => [
      {
        key: "route_group",
        label: "Endpoint Group",
        tooltipKey: "sys_route_group",
        sortValue: (r) => ROUTE_GROUP_LABELS[r.route_group] ?? r.route_group,
        searchValue: (r) => `${ROUTE_GROUP_LABELS[r.route_group] ?? ""} ${r.route_group}`,
        cellClassName: "font-medium text-slate-900",
        render: (r) => ROUTE_GROUP_LABELS[r.route_group] ?? r.route_group,
      },
      {
        key: "requests",
        label: "Requests",
        tooltipKey: "sys_route_requests",
        align: "right",
        sortValue: (r) => r.requests,
        cellClassName: "tabular-nums text-slate-800",
        render: (r) => r.requests.toLocaleString(),
      },
      {
        key: "errors",
        label: "4xx / 5xx",
        tooltipKey: "sys_route_errors",
        align: "right",
        sortValue: (r) => r.status_4xx + r.status_5xx,
        cellClassName: "tabular-nums",
        render: (r) => (
          <span className={r.status_5xx > 0 ? "font-medium text-rose-600" : "text-slate-600"}>
            {r.status_4xx.toLocaleString()} / {r.status_5xx.toLocaleString()}
          </span>
        ),
      },
      {
        key: "error_rate_pct",
        label: "Error Rate",
        tooltipKey: "sys_route_error_rate",
        align: "right",
        sortValue: (r) => r.error_rate_pct,
        cellClassName: "tabular-nums",
        render: (r) => (
          <span className={r.error_rate_pct >= 2 ? "font-medium text-rose-600" : "text-slate-700"}>
            {r.error_rate_pct}%
          </span>
        ),
      },
      {
        key: "bytes_in",
        label: "Data In",
        tooltipKey: "sys_route_bytes_in",
        align: "right",
        sortValue: (r) => r.bytes_in,
        cellClassName: "tabular-nums text-slate-700",
        render: (r) => formatBytes(r.bytes_in),
      },
      {
        key: "bytes_out",
        label: "Data Out",
        tooltipKey: "sys_route_bytes_out",
        align: "right",
        sortValue: (r) => r.bytes_out,
        cellClassName: "tabular-nums text-slate-700",
        render: (r) => formatBytes(r.bytes_out),
      },
      {
        key: "latency",
        label: "Avg / Max",
        tooltipKey: "sys_route_latency",
        align: "right",
        sortValue: (r) => r.avg_latency_ms,
        cellClassName: "tabular-nums text-slate-600",
        render: (r) => `${r.avg_latency_ms} ms / ${r.max_latency_ms} ms`,
      },
    ],
    []
  );

  const dlqColumns = useMemo<Column<PlatformDlqEvent>[]>(
    () => [
      {
        key: "occurred_at",
        label: "Occurred",
        tooltipKey: "sys_dlq_time",
        sortValue: (r) => r.occurred_at,
        cellClassName: "whitespace-nowrap text-xs tabular-nums text-slate-600",
        render: (r) => (
          <span title={formatDateTime(r.occurred_at, appSettings)}>
            {formatRelativeTime(r.occurred_at)}
          </span>
        ),
      },
      {
        key: "error_type",
        label: "Error Type",
        tooltipKey: "sys_dlq_error",
        sortValue: (r) => r.error_type,
        cellClassName: "font-mono text-xs font-medium text-slate-900",
        render: (r) => r.error_type,
      },
      {
        key: "source",
        label: "Source & Offset",
        tooltipKey: "sys_dlq_source",
        sortValue: (r) =>
          r.source_topic
            ? `${r.source_topic}:${r.source_partition ?? -1}:${r.source_offset ?? -1}`
            : "",
        searchValue: (r) => `${r.signal} ${r.source_topic ?? ""} ${r.error_type}`,
        cellClassName: "text-xs text-slate-600",
        render: (r) => {
          const isEdge = r.source_topic?.startsWith("otlp.") ?? false;
          const hasPartitionOffset = r.source_partition != null && r.source_offset != null;
          return (
            <div className="flex flex-wrap items-center gap-1.5">
              {r.source_topic && (
                <span
                  className={`rounded px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide ${
                    isEdge
                      ? "bg-indigo-50 text-indigo-700"
                      : "bg-amber-50 text-amber-800"
                  }`}
                >
                  {isEdge ? "Edge" : "Stream"}
                </span>
              )}
              <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-700">
                {r.signal}
              </span>
              <span className="font-mono text-[11px] text-slate-500">
                {r.source_topic ?? "Redacted"}
                {hasPartitionOffset
                  ? r.source_offset! > 0
                    ? ` [p${r.source_partition}@${r.source_offset}]`
                    : ""
                  : r.source_topic
                    ? " —"
                    : ""}
              </span>
            </div>
          );
        },
      },
      {
        key: "payload_bytes",
        label: "Size",
        tooltipKey: "sys_dlq_bytes",
        align: "right",
        sortValue: (r) => r.payload_bytes,
        cellClassName: "tabular-nums text-xs text-slate-600",
        render: (r) => formatBytes(r.payload_bytes),
      },
      {
        key: "status",
        label: "Status",
        tooltipKey: "sys_dlq_status",
        sortValue: (r) => r.status,
        render: (r) => (
          <span
            className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium capitalize ${
              DLQ_STATUS_STYLES[r.status] ?? "bg-slate-100 text-slate-700"
            }`}
          >
            {r.status}
          </span>
        ),
      },
      {
        key: "actions",
        label: "Triage",
        align: "right",
        render: (r) => (
          <div className="inline-flex items-center gap-1.5">
            {r.status === "quarantined" && (
              <button
                type="button"
                disabled={updatingDlqId === r.id}
                onClick={() => handleUpdateDlqStatus(r.id, "acknowledged")}
                className="rounded-md border border-slate-200 px-2 py-0.5 text-[11px] font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
              >
                Ack
              </button>
            )}
            {r.status !== "resolved" && (
              <button
                type="button"
                disabled={updatingDlqId === r.id}
                onClick={() => handleUpdateDlqStatus(r.id, "resolved")}
                className="rounded-md bg-indigo-50 px-2 py-0.5 text-[11px] font-medium text-indigo-700 hover:bg-indigo-100 disabled:opacity-50"
              >
                Resolve
              </button>
            )}
            {r.status === "resolved" && (
              <span className="text-[11px] text-slate-400">Done</span>
            )}
          </div>
        ),
      },
    ],
    [appSettings, handleUpdateDlqStatus, updatingDlqId]
  );

  const authColumns = useMemo<Column<PlatformAuthEvent>[]>(
    () => [
      {
        key: "occurred_at",
        label: "Time",
        tooltipKey: "sys_auth_time",
        sortValue: (r) => r.occurred_at,
        cellClassName: "whitespace-nowrap text-xs tabular-nums text-slate-600",
        render: (r) => (
          <span title={formatDateTime(r.occurred_at, appSettings)}>
            {formatDateTime(r.occurred_at, appSettings)}
          </span>
        ),
      },
      {
        key: "event_type",
        label: "Event",
        tooltipKey: "sys_auth_event",
        sortValue: (r) => r.event_type,
        render: (r) => {
          if (r.event_type === "login_failure") {
            return (
              <span className="inline-flex items-center gap-1 rounded-full bg-rose-50 px-2 py-0.5 text-[11px] font-medium text-rose-700 ring-1 ring-inset ring-rose-200">
                <ShieldAlert className="h-3 w-3" aria-hidden="true" />
                Failed Login
              </span>
            );
          }
          if (r.event_type === "logout") {
            return (
              <span className="inline-flex rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700">
                Logout
              </span>
            );
          }
          return (
            <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 ring-1 ring-inset ring-emerald-200">
              <ShieldCheck className="h-3 w-3" aria-hidden="true" />
              Admin Login
            </span>
          );
        },
      },
      {
        key: "actor",
        label: "Actor",
        tooltipKey: "sys_auth_actor",
        sortValue: (r) => r.actor,
        cellClassName: "text-xs font-medium text-slate-900",
        render: (r) => r.actor,
      },
      {
        key: "client_ip",
        label: "Client network",
        tooltipKey: "sys_auth_ip",
        sortValue: (r) => r.client_ip,
        cellClassName: "font-mono text-xs text-slate-700",
        render: (r) => r.client_ip,
      },
      {
        key: "details",
        label: "Details",
        tooltipKey: "sys_auth_details",
        searchValue: (r) => `${r.auth_mode} ${r.failure_reason ?? ""} ${r.user_agent ?? ""}`,
        cellClassName: "max-w-xs truncate text-xs text-slate-500",
        render: (r) => (
          <span title={r.user_agent ?? undefined}>
            {r.failure_reason ? (
              <span className="font-medium text-rose-600">{r.failure_reason} · </span>
            ) : null}
            {r.user_agent || `auth_mode=${r.auth_mode}`}
          </span>
        ),
      },
    ],
    [appSettings]
  );

  const storageColumns = useMemo<Column<PlatformTableStorage>[]>(
    () => [
      {
        key: "table_name",
        label: "Table",
        tooltipKey: "sys_storage_table_name",
        sortValue: (r) => r.table_name,
        cellClassName: "font-mono text-xs font-medium text-slate-900",
        render: (r) => r.table_name,
      },
      {
        key: "approx_rows",
        label: "Approx Rows",
        tooltipKey: "sys_storage_rows",
        align: "right",
        sortValue: (r) => r.approx_rows,
        cellClassName: "tabular-nums text-xs text-slate-700",
        render: (r) => r.approx_rows.toLocaleString(),
      },
      {
        key: "total_bytes",
        label: "Disk Size",
        tooltipKey: "sys_storage_bytes",
        align: "right",
        sortValue: (r) => r.total_bytes,
        cellClassName: "tabular-nums text-xs font-medium text-slate-900",
        render: (r) => formatBytes(r.total_bytes),
      },
    ],
    []
  );

  if (failed) {
    return <AnalyticsError retry={retry}>Could not load Metis instance health telemetry.</AnalyticsError>;
  }
  if (!data) {
    return <p role="status" className="py-4 text-sm text-slate-500">Loading instance health…</p>;
  }

  const { runtime, summary, daily, by_route, dlq_summary, dlq_events, auth_events, snapshots, insights } = data;
  const isHealthy = runtime.status === "healthy";
  const isInstanceScope = runtime.scope !== "workspace";
  const snapshotChartData = isInstanceScope
    ? snapshots.map((s) => ({
        ...s,
        label: formatDateTime(s.captured_at, appSettings),
      }))
    : [];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <PageHeading
          title="Instance Health"
          description={
            isInstanceScope
              ? "Monitor Metis server performance, inbound/outbound bandwidth, message pipeline, DLQ, and admin logins."
              : "Monitor workspace ingest bandwidth, message pipeline, DLQ, and auth activity."
          }
        />
        <div className="flex flex-wrap items-center gap-2">
          <span
            className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium ${
              isHealthy
                ? "bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-200"
                : "bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-200"
            }`}
          >
            {isHealthy ? (
              <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            {isHealthy ? "Healthy" : "Degraded"}
            {isInstanceScope && runtime.ingest_backend ? ` · ${runtime.ingest_backend}` : ""}
            {isInstanceScope && runtime.process_uptime_sec != null
              ? ` · up ${formatUptime(runtime.process_uptime_sec)}`
              : ""}
          </span>
          <button
            type="button"
            onClick={retry}
            disabled={refreshing}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 shadow-xs hover:bg-slate-50 disabled:opacity-60"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} aria-hidden="true" />
            {refreshing ? "Refreshing…" : "Refresh"}
          </button>
        </div>
      </div>

      <InsightsPanel
        storageKey="system_health"
        title="Instance Health Insights"
        headline={insights.headline}
        highlights={insights.highlights}
      />

      {/* Primary KPI Grid */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <KpiCard
          label="HTTP Requests"
          value={formatNumber(summary.total_requests)}
          subtext={`Avg ${summary.avg_latency_ms} ms · ${summary.error_rate_pct}% errors (${summary.error_5xx} 5xx)`}
          accent={summary.error_5xx > 0 || summary.rate_limited_count > 0 ? "amber" : "default"}
          tooltipKey="sys_http_requests"
          icon={<Activity className="h-4 w-4" />}
        />
        <KpiCard
          label="Bandwidth (In / Out)"
          value={formatBytes(summary.total_bandwidth_bytes)}
          subtext={`In: ${formatBytes(summary.bytes_in)} · Out: ${formatBytes(summary.bytes_out)}`}
          tooltipKey="sys_bandwidth"
          icon={<ArrowDownUp className="h-4 w-4" />}
        />
        <KpiCard
          label="Messages Processed"
          value={formatNumber(summary.messages_consumed)}
          subtext={`${formatNumber(summary.messages_deduplicated)} deduplicated · ${formatNumber(summary.captures_policy_discarded ?? 0)} captures discarded by policy · Avg flush ${summary.avg_flush_ms} ms`}
          accent={summary.flush_errors > 0 ? "amber" : "emerald"}
          tooltipKey="sys_messages_processed"
          icon={<Server className="h-4 w-4" />}
        />
        <KpiCard
          label="Dead-Letter Queue"
          value={dlq_summary.quarantined.toLocaleString()}
          subtext={`${summary.dlq_count.toLocaleString()} total in window · ${dlq_summary.resolved.toLocaleString()} resolved`}
          accent={dlq_summary.quarantined > 0 ? "amber" : "emerald"}
          tooltipKey="sys_dlq_events"
          icon={<MailWarning className="h-4 w-4" />}
        />
        <KpiCard
          label="Admin Logins"
          value={summary.login_success_count.toLocaleString()}
          subtext={`${summary.login_failure_count.toLocaleString()} failed · ${summary.unique_login_ips} client network${summary.unique_login_ips === 1 ? "" : "s"}`}
          accent={summary.login_failure_count >= 5 ? "amber" : "default"}
          tooltipKey="sys_admin_logins"
          icon={<LogIn className="h-4 w-4" />}
        />
        {isInstanceScope && (
          <KpiCard
            label="Instance Runtime"
            value={runtime.memory_rss_mb != null ? `${runtime.memory_rss_mb.toFixed(0)} MB RSS` : "—"}
            subtext={`DB Pool ${runtime.db_pool_in_use ?? "—"}/${runtime.db_pool_max ?? "—"} · Ping ${runtime.db_ping_ms ?? "—"} ms · DB ${
              runtime.db_size_bytes != null ? formatBytes(runtime.db_size_bytes) : "—"
            }`}
            accent={!runtime.db_ok ? "amber" : "indigo"}
            tooltipKey="sys_instance_runtime"
            icon={<Cpu className="h-4 w-4" />}
          />
        )}
      </div>

      {/* Charts Row 1: Bandwidth & Message Pipeline */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <ChartCard
          title="Daily Bandwidth (Data In vs. Out)"
          tooltipKey="sys_bandwidth_chart"
          subtitle="Inbound OTLP payloads and outbound API/UI responses"
          isEmpty={daily.every((d) => d.bytes_in === 0 && d.bytes_out === 0)}
        >
          <div className="h-64 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={daily} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                <XAxis
                  dataKey="day"
                  tickFormatter={(v: string) => formatChartDate(v)}
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                />
                <YAxis
                  tickFormatter={formatBytesAxis}
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  width={52}
                />
                <Tooltip
                  contentStyle={chartTheme.tooltipContentStyle}
                  labelStyle={chartTheme.tooltipLabelStyle}
                  itemStyle={chartTheme.tooltipItemStyle}
                  labelFormatter={(v) => formatChartDate(v)}
                  formatter={(value) => typeof value === "number" ? formatBytes(value) : value}
                />
                <Area
                  type="monotone"
                  dataKey="bytes_in"
                  name="Data in"
                  stroke={chartTheme.series.indigo}
                  fill={chartTheme.areaFill.indigo}
                  strokeWidth={2}
                />
                <Area
                  type="monotone"
                  dataKey="bytes_out"
                  name="Data out"
                  stroke={chartTheme.series.emerald}
                  fill={chartTheme.areaFill.emerald}
                  strokeWidth={2}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        <ChartCard
          title="Message Pipeline & DLQ Throughput"
          tooltipKey="sys_pipeline_chart"
          subtitle="Messages ingested, duplicates skipped, and DLQ quarantines"
          isEmpty={daily.every((d) => d.messages_consumed === 0 && d.dlq_count === 0)}
        >
          <div className="h-64 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={daily} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                <XAxis
                  dataKey="day"
                  tickFormatter={(v: string) => formatChartDate(v)}
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                />
                <YAxis
                  yAxisId="left"
                  tickFormatter={formatNumber}
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  width={48}
                />
                <YAxis
                  yAxisId="right"
                  orientation="right"
                  allowDecimals={false}
                  tick={{ fontSize: 11, fill: chartTheme.series.rose }}
                  width={36}
                />
                <Tooltip
                  contentStyle={chartTheme.tooltipContentStyle}
                  labelStyle={chartTheme.tooltipLabelStyle}
                  itemStyle={chartTheme.tooltipItemStyle}
                  labelFormatter={(v) => formatChartDate(v)}
                  formatter={(value) => typeof value === "number" ? value.toLocaleString() : value}
                />
                <Bar yAxisId="left" dataKey="messages_consumed" name="Consumed messages" stackId="msgs" fill={chartTheme.series.indigo} radius={[2, 2, 0, 0]} />
                <Bar yAxisId="left" dataKey="messages_deduplicated" name="Deduplicated messages" stackId="msgs" fill={chartTheme.series.slate} radius={[2, 2, 0, 0]} />
                <Bar yAxisId="left" dataKey="captures_policy_discarded" name="Captures discarded by policy" stackId="msgs" fill={chartTheme.series.amber} radius={[2, 2, 0, 0]} />
                <Line
                  yAxisId="right"
                  type="monotone"
                  dataKey="dlq_count"
                  name="DLQ events"
                  stroke={chartTheme.series.rose}
                  strokeWidth={2}
                  dot={{ r: 3 }}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>
      </div>

      {/* Charts Row 2: HTTP Traffic & Instance Resources */}
      <div className={`grid grid-cols-1 gap-6 ${isInstanceScope ? "lg:grid-cols-2" : ""}`}>
        <ChartCard
          title="HTTP Traffic & Average Latency"
          tooltipKey="sys_http_latency_chart"
          subtitle="Daily requests, HTTP errors, and average response latency (ms)"
          isEmpty={daily.every((d) => d.requests === 0)}
        >
          <div className="h-64 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={daily} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                <XAxis
                  dataKey="day"
                  tickFormatter={(v: string) => formatChartDate(v)}
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                />
                <YAxis
                  yAxisId="left"
                  tickFormatter={formatNumber}
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  width={48}
                />
                <YAxis
                  yAxisId="right"
                  orientation="right"
                  tickFormatter={(v: number) => `${v}ms`}
                  tick={{ fontSize: 11, fill: chartTheme.series.amber }}
                  width={48}
                />
                <Tooltip
                  contentStyle={chartTheme.tooltipContentStyle}
                  labelStyle={chartTheme.tooltipLabelStyle}
                  itemStyle={chartTheme.tooltipItemStyle}
                  labelFormatter={(v) => formatChartDate(v)}
                  formatter={(value, _name, item) => {
                    if (typeof value !== "number") return value;
                    return item.dataKey === "avg_latency_ms" ? `${value} ms` : value.toLocaleString();
                  }}
                />
                <Bar yAxisId="left" dataKey="requests" name="HTTP requests" fill={chartTheme.series.sky} radius={[2, 2, 0, 0]} />
                <Bar yAxisId="left" dataKey="errors" name="HTTP errors" fill={chartTheme.series.rose} radius={[2, 2, 0, 0]} />
                <Line
                  yAxisId="right"
                  type="monotone"
                  dataKey="avg_latency_ms"
                  name="Average latency (ms)"
                  stroke={chartTheme.series.amber}
                  strokeWidth={2}
                  dot={false}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        {isInstanceScope && (
          <ChartCard
            title="Instance Memory & DB Ping Latency"
            tooltipKey="sys_resources_chart"
            subtitle="Process RSS memory (MB) and PostgreSQL ping latency (ms) across recent snapshots"
            isEmpty={snapshotChartData.length === 0}
          >
            <div className="h-64 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <ComposedChart data={snapshotChartData} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                  <XAxis
                    dataKey="label"
                    tick={false}
                    height={16}
                  />
                  <YAxis
                    yAxisId="left"
                    tickFormatter={(v: number) => `${v}MB`}
                    tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                    width={52}
                  />
                  <YAxis
                    yAxisId="right"
                    orientation="right"
                    tickFormatter={(v: number) => `${v}ms`}
                    tick={{ fontSize: 11, fill: chartTheme.series.emerald }}
                    width={48}
                  />
                  <Tooltip
                    contentStyle={chartTheme.tooltipContentStyle}
                    labelStyle={chartTheme.tooltipLabelStyle}
                    itemStyle={chartTheme.tooltipItemStyle}
                    formatter={(value, _name, item) => typeof value === "number"
                      ? `${value} ${item.dataKey === "memory_rss_mb" ? "MB" : "ms"}` : value}
                  />
                  <Area
                    yAxisId="left"
                    type="monotone"
                    dataKey="memory_rss_mb"
                    name="Process memory (MB)"
                    stroke={chartTheme.series.indigoSoft}
                    fill={chartTheme.areaFill.indigo}
                    strokeWidth={2}
                  />
                  <Line
                    yAxisId="right"
                    type="monotone"
                    dataKey="db_ping_ms"
                    name="DB ping latency (ms)"
                    stroke={chartTheme.series.emerald}
                    strokeWidth={2}
                    dot={false}
                  />
                </ComposedChart>
              </ResponsiveContainer>
            </div>
          </ChartCard>
        )}
      </div>

      {/* Endpoint Group Breakdown Table */}
      <DataTable
        title="Traffic & Bandwidth by Endpoint Group"
        titleTooltipKey="sys_routes_table"
        rows={by_route}
        columns={routeColumns}
        rowKey={(r) => r.route_group}
        defaultSortKey="requests"
        defaultSortDir="desc"
        emptyMessage="No HTTP traffic recorded in this period."
      />

      {/* DLQ Events Table */}
      {dlqError && (
        <p role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
          {dlqError}
        </p>
      )}
      <DataTable
        title="Workspace Dead-Letter Queue (DLQ) Events"
        titleTooltipKey="sys_dlq_table"
        rows={dlq_events}
        columns={dlqColumns}
        rowKey={(r) => String(r.id)}
        defaultSortKey="occurred_at"
        defaultSortDir="desc"
        searchPlaceholder="Filter by error type, signal, or topic…"
        emptyMessage="No Dead-Letter Queue events in this period."
      />

      {/* Admin Login Activity (Full Width) */}
      <DataTable
        title="Workspace Admin Login & Auth Activity"
        titleTooltipKey="sys_auth_table"
        rows={auth_events}
        columns={authColumns}
        rowKey={(r) => String(r.id)}
        defaultSortKey="occurred_at"
        defaultSortDir="desc"
        searchPlaceholder="Filter by IP, actor, or event…"
        emptyMessage="No admin authentication events recorded in this period."
      />

      {/* Bottom Row: Database Storage (2/3) & Runtime Configuration (1/3) */}
      {isInstanceScope && (
        <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-3">
          <div className="min-w-0 lg:col-span-2">
            <DataTable
              title="Database Storage"
              titleTooltipKey="sys_storage_table"
              rows={runtime.table_storage}
              columns={storageColumns}
              rowKey={(r) => r.table_name}
              defaultSortKey="total_bytes"
              defaultSortDir="desc"
              emptyMessage="Table storage metrics unavailable."
            />
          </div>
          <div className="min-w-0 rounded-xl border border-slate-200 bg-white p-5 text-xs text-slate-600 shadow-xs">
            <div className="flex items-center gap-1.5 text-sm font-semibold text-slate-900">
              <Database className="h-4 w-4 text-indigo-600" aria-hidden="true" />
              <span>Runtime Configuration</span>
              <InfoTooltip tooltipKey="sys_runtime_config" />
            </div>
            <dl className="mt-3 divide-y divide-slate-100">
              <div className="flex items-center justify-between gap-3 py-2">
                <dt className="text-slate-500">Version</dt>
                <dd className="font-mono text-slate-800">
                  v{runtime.version}
                  {runtime.python_version ? ` (Py ${runtime.python_version})` : ""}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-3 py-2">
                <dt className="text-slate-500">Ingest Backend</dt>
                <dd className="font-mono text-slate-800">
                  {runtime.ingest_backend ?? "—"}
                  {runtime.run_mode ? ` (${runtime.run_mode})` : ""}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-3 py-2">
                <dt className="text-slate-500">Auth Mode</dt>
                <dd className="font-mono text-slate-800">{runtime.auth_mode}</dd>
              </div>
              <div className="flex items-center justify-between gap-3 py-2">
                <dt className="text-slate-500">Queue / Lag</dt>
                <dd className="font-mono tabular-nums text-slate-800">
                  {runtime.queue_depth != null && runtime.queue_capacity != null
                    ? `${runtime.queue_depth}/${runtime.queue_capacity}`
                    : "—"}
                  {runtime.oldest_unprocessed_event_age_sec !== null
                    ? ` · ${runtime.oldest_unprocessed_event_age_sec}s lag`
                    : ""}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-3 py-2">
                <dt className="text-slate-500">Retention</dt>
                <dd className="font-mono tabular-nums text-slate-800">{runtime.retention_days} days</dd>
              </div>
              {Boolean(runtime.uses_stream) && (
                <div className="py-2">
                  <dt className="flex items-center gap-1 text-slate-500">
                    <span>Stream Topics</span>
                    <InfoTooltip tooltipKey="sys_stream_topics" />
                  </dt>
                  <dd className="mt-1.5 space-y-1 font-mono text-[11px] text-slate-700">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-slate-400">usage</span>
                      <span>{runtime.usage_topic ?? runtime.events_topic ?? "metis.usage.events"}</span>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-slate-400">metrics</span>
                      <span>{runtime.metrics_topic ?? "metis.metrics.points"}</span>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-slate-400">content</span>
                      <span>{runtime.content_topic ?? "metis.content.captures"}</span>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-slate-400">dlq</span>
                      <span>{runtime.dlq_topic ?? "metis.ingest.dlq"}</span>
                    </div>
                  </dd>
                </div>
              )}
            </dl>
          </div>
        </div>
      )}
    </div>
  );
}
