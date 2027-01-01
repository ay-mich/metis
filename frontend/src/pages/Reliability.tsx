import { reliabilityFindings, reliabilityHeadline } from "../lib/reportFindings";
import { useMemo } from "react";
import { Bar, CartesianGrid, ComposedChart, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { DrilldownLink } from "../components/DrilldownLink";
import { ExporterMetricsTable } from "../components/ExporterMetricsTable";
import { ExporterTimingChart } from "../components/ExporterTimingChart";
import { InsightSection } from "../components/InsightSection";
import { InsightBars } from "../components/InsightBars";
import { Activity, Clock } from "lucide-react";
import { DataTable, EmptyState, InsightsPanel, KpiCard, type Column } from "../components/ui";
import { ChartCard } from "../components/ui/ChartCard";
import { getAgentLabel } from "../lib/agents";
import { describeHttpErrorStatus } from "../lib/httpErrors";
import { useChartTheme } from "../lib/chartTheme";
import { formatDate, formatDateTime, useAppSettings, useLocalization } from "../lib/localization";
import { buildPctDelta, buildPpDelta, windowDeltaContext } from "../lib/periodDelta";
import { resolveReportEmptyState } from "../lib/reportStates";
import type { AnalyticsFilters, ClientVersionRow, DeepInsightSections, LatencyReliabilityRow, TelemetryCoverageRow } from "../lib/api";

const coverageFields = [
  ["with_usage", "Token usage", "coverage_usage", "requests"],
  ["with_duration", "Request timing", "coverage_request_timing", "requests"],
  ["with_version", "Client version", "coverage_version", "requests"],
  ["with_cost", "Cost", "coverage_cost", "requests"],
  ["with_outcome", "Tool outcome", "coverage_tool_outcome", "tool_events"],
  ["with_tool_duration", "Tool timing", "coverage_tool_timing", "tool_events"],
] as const;

function ReliabilityTrends({ daily }: { daily: DeepInsightSections["reliability_overview"]["latency_reliability"]["daily"] }) {
  const theme = useChartTheme();
  const { formatChartDate } = useLocalization();
  const byDay = new Map(daily.map((row) => [row.day, row]));
  const firstDay = Date.parse(daily[0]?.day);
  const lastDay = Date.parse(daily.at(-1)?.day ?? "");
  const dayMs = 86_400_000;
  const data = Array.from({ length: (lastDay - firstDay) / dayMs + 1 }, (_, index) => {
    const day = new Date(firstDay + index * dayMs).toISOString().slice(0, 10);
    const row = byDay.get(day);
    const totalCalls = row ? row.requests + row.errors : 0;
    return row
      ? { ...row, errorRate: totalCalls > 0 ? (100 * row.errors) / totalCalls : null }
      : { day, requests: 0, errors: 0, timed_requests: 0, errorRate: null, p50_ms: null, p95_ms: null };
  });
  const tick = { fontSize: 11, fill: theme.tickFill };
  const tooltip = { contentStyle: theme.tooltipContentStyle, labelStyle: theme.tooltipLabelStyle,
    itemStyle: theme.tooltipItemStyle, labelFormatter: (day: unknown) => formatChartDate(day) };
  const formatNumber = (value: number) => value.toLocaleString(undefined, { maximumFractionDigits: 2 });

  return <div id="reliability-trends" className="grid scroll-mt-6 grid-cols-1 gap-6 xl:grid-cols-2">
    <ChartCard title="Daily API Activity" tooltipKey="reliability_daily_activity" isEmpty={!data.length}
      exportFilename="metis-reliability-daily-activity"
      exportCsv={() => ({
        headers: ["Day", "Requests", "API Errors", "API Error Rate (%)"],
        rows: data.map((row) => [
          row.day,
          row.requests,
          row.errors,
          row.errorRate === null ? null : Number(row.errorRate.toFixed(2)),
        ]),
      })}
      emptyMessage="No API requests or errors in this date range." plotClassName="h-64" className="min-w-0">
      <ResponsiveContainer width="100%" height="100%">
        <ComposedChart data={data}>
          <CartesianGrid stroke={theme.gridStroke} strokeDasharray="3 3" vertical={false} />
          <XAxis dataKey="day" tick={tick} stroke={theme.axisStroke} minTickGap={20}
            tickFormatter={(day: string) => formatChartDate(day)} />
          <YAxis yAxisId="calls" width={47} allowDecimals={false} tick={tick} stroke={theme.axisStroke} />
          <YAxis yAxisId="rate" orientation="right" width={46} tick={tick} stroke={theme.axisStroke}
            tickFormatter={(value: number) => `${value}%`} />
          <Tooltip {...tooltip} formatter={(value, name) => typeof value === "number"
            ? `${formatNumber(value)}${name === "API error rate" ? "%" : ""}` : value} />
          <Bar yAxisId="calls" dataKey="requests" name="Requests" fill={theme.series.indigo} maxBarSize={26} radius={[4, 4, 0, 0]} />
          <Bar yAxisId="calls" dataKey="errors" name="API errors" fill={theme.series.rose} maxBarSize={20} radius={[4, 4, 0, 0]} />
          <Line yAxisId="rate" dataKey="errorRate" name="API error rate" stroke={theme.series.amber}
            dot={{ r: 2 }} strokeWidth={2} />
        </ComposedChart>
      </ResponsiveContainer>
    </ChartCard>
    <ChartCard title="Daily Request Latency" tooltipKey="reliability_daily_latency"
      exportFilename="metis-reliability-daily-latency"
      exportCsv={() => ({
        headers: ["Day", "Timed Requests", "P50 (ms)", "P95 (ms)"],
        rows: data.map((row) => [row.day, row.timed_requests, row.p50_ms, row.p95_ms]),
      })}
      isEmpty={!data.some((day) => day.timed_requests > 0)} emptyMessage="No request-level timings in this date range."
      plotClassName="h-64" className="min-w-0">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={data}>
          <CartesianGrid stroke={theme.gridStroke} strokeDasharray="3 3" vertical={false} />
          <XAxis dataKey="day" tick={tick} stroke={theme.axisStroke} minTickGap={20}
            tickFormatter={(day: string) => formatChartDate(day)} />
          <YAxis width={64} tick={tick} stroke={theme.axisStroke} tickFormatter={(value: number) => `${formatNumber(value)} ms`} />
          <Tooltip {...tooltip} formatter={(value) => typeof value === "number" ? `${formatNumber(value)} ms` : value}
            labelFormatter={(day) => typeof day === "string"
              ? `${formatChartDate(day)} · ${byDay.get(day)?.timed_requests.toLocaleString() ?? "0"} timed requests`
              : formatChartDate(day)} />
          <Line dataKey="p50_ms" name="P50" stroke={theme.series.sky} dot={{ r: 2 }} strokeWidth={2} />
          <Line dataKey="p95_ms" name="P95" stroke={theme.series.indigo} dot={{ r: 2 }} strokeWidth={2} />
        </LineChart>
      </ResponsiveContainer>
    </ChartCard>
  </div>;
}

export function Reliability({
  days,
  latency_reliability: latencyRel,
  client_versions: clientVersions,
  analyticsFilters,
  telemetry_coverage: coverage = [],
  reliability_insights: reliabilityInsights,
  canConfigure = true,
  hasActiveFilters = false,
  onClearFilters,
  onOpenSetup,
  onSelectModel,
  getModelHref,
  onSelectClient,
  getClientHref,
}: DeepInsightSections["reliability_overview"] & {
  analyticsFilters: AnalyticsFilters;
  canConfigure?: boolean;
  hasActiveFilters?: boolean;
  onClearFilters?: () => void;
  onOpenSetup?: () => void;
  onSelectModel: (modelName: string) => void;
  getModelHref: (modelName: string) => string;
  onSelectClient: (agentType: string, clientVersion: string) => void;
  getClientHref: (agentType: string, clientVersion: string) => string;
}) {
  const appSettings = useAppSettings();
  const latencyColumns = useMemo<Column<LatencyReliabilityRow>[]>(
    () => [
      {
        key: "model",
        label: "Model",
        tooltipKey: "rel_model",
        sortValue: (r) => r.model,
        cellClassName: "font-mono text-xs font-medium text-slate-900",
        render: (r) => (
          <DrilldownLink href={getModelHref(r.model)} onNavigate={() => onSelectModel(r.model)}>
            {r.model}
          </DrilldownLink>
        ),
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
        key: "timed_requests",
        label: "Timed Requests",
        tooltipKey: "rel_timed_requests",
        align: "right",
        sortValue: (r) => r.timed_requests,
        render: (r) => (r.timed_requests ?? 0).toLocaleString(),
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
    [getModelHref, onSelectModel]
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
        render: (r) => (
          <DrilldownLink
            href={getClientHref(r.agent_type, r.client_version)}
            onNavigate={() => onSelectClient(r.agent_type, r.client_version)}
            label={`View ${getAgentLabel(r.agent_type)} client version ${r.client_version}`}
          >
            {r.client_version}
          </DrilldownLink>
        ),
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
        key: "version_p95",
        label: "P95 Latency",
        tooltipKey: "client_version_p95",
        align: "right",
        sortValue: (r) => r.p95_ms,
        render: (r) => r.p95_ms == null ? "—" : (
          <span className="tabular-nums">{r.p95_ms.toLocaleString()} ms <span className="text-slate-500">({r.timed_requests})</span></span>
        ),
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
    [appSettings, getClientHref, onSelectClient]
  );

  const errorsByStatus = useMemo(() => latencyRel.errors_by_status ?? [], [latencyRel.errors_by_status]);
  const totalStatusErrors = useMemo(
    () => errorsByStatus.reduce((sum, row) => sum + row.count, 0),
    [errorsByStatus]
  );

  type ErrorStatusRow = NonNullable<DeepInsightSections["reliability_overview"]["latency_reliability"]["errors_by_status"]>[number];
  const statusErrorColumns = useMemo<Column<ErrorStatusRow>[]>(
    () => [
      {
        key: "status_code",
        label: "HTTP Status",
        tooltipKey: "reliability_status_code",
        sortValue: (r) => r.status_code ?? 9999,
        searchValue: (r) => describeHttpErrorStatus(r.status_code).label,
        cellClassName: "font-mono text-xs font-medium text-slate-900",
        render: (r) => {
          const meta = describeHttpErrorStatus(r.status_code);
          const toneClass =
            meta.tone === "amber"
              ? "bg-amber-50 text-amber-800"
              : meta.tone === "rose"
                ? "bg-rose-50 text-rose-800"
                : "bg-slate-100 text-slate-700";
          return (
            <span className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium tabular-nums ${toneClass}`}>
              {meta.code}
            </span>
          );
        },
      },
      {
        key: "category",
        label: "Category",
        tooltipKey: "reliability_status_category",
        sortValue: (r) => describeHttpErrorStatus(r.status_code).category,
        cellClassName: "text-xs text-slate-700",
        render: (r) => describeHttpErrorStatus(r.status_code).category,
      },
      {
        key: "count",
        label: "Errors",
        tooltipKey: "api_errors_by_status",
        align: "right",
        sortValue: (r) => r.count,
        cellClassName: "tabular-nums font-medium text-slate-900",
        render: (r) => r.count.toLocaleString(),
      },
      {
        key: "share",
        label: "Share",
        tooltipKey: "reliability_status_share",
        align: "right",
        sortValue: (r) => (totalStatusErrors > 0 ? r.count / totalStatusErrors : 0),
        cellClassName: "tabular-nums text-slate-600",
        render: (r) =>
          totalStatusErrors > 0 ? `${((100 * r.count) / totalStatusErrors).toFixed(1)}%` : "—",
      },
    ],
    [totalStatusErrors]
  );

  const coverageColumns: Column<TelemetryCoverageRow>[] = [
    { key: "agent_type", label: "Provider", tooltipKey: "exporter_metric_provider",
      sortValue: (r) => getAgentLabel(r.agent_type), render: (r) => getAgentLabel(r.agent_type) },
    ...coverageFields.map(([key, label, tooltipKey, denominator]): Column<TelemetryCoverageRow> => ({
      key, label, tooltipKey, align: "right", cellClassName: "tabular-nums whitespace-nowrap",
      sortValue: (r) => r[denominator] > 0 ? r[key] / r[denominator] : null,
      render: (r) => r[denominator] > 0 ? <>
        {r[key].toLocaleString()} / {r[denominator].toLocaleString()}
        {key === "with_cost" && r.subscription_requests > 0 && (
          <div className="text-xs text-slate-500">{r.subscription_requests.toLocaleString()} included</div>
        )}
      </> : "—",
    })),
    { key: "exporter_metrics", label: "Exporter metrics", tooltipKey: "coverage_exporter_metrics", align: "right",
      sortValue: (r) => r.exporter_metrics, render: (r) => r.exporter_metrics.toLocaleString() },
    { key: "last_seen_at", label: "Last seen", tooltipKey: "coverage_last_seen",
      sortValue: (r) => r.last_seen_at, render: (r) => r.last_seen_at ? formatDateTime(r.last_seen_at, appSettings) : "—" },
  ];

  const highlights = reliabilityFindings({
    latency_reliability: latencyRel,
    reliability_insights: reliabilityInsights,
  });
  const headline = reliabilityHeadline({
    latency_reliability: latencyRel,
    reliability_insights: reliabilityInsights,
  });
  const isEmptyReport =
    latencyRel.summary.total_requests === 0 &&
    latencyRel.summary.total_errors === 0 &&
    errorsByStatus.length === 0 &&
    clientVersions.length === 0 &&
    coverage.length === 0;
  const emptyCopy = resolveReportEmptyState("reliability telemetry", hasActiveFilters);
  const deltaContext = windowDeltaContext(days ?? analyticsFilters.days);
  const prevSummary = latencyRel.previous_summary;
  const currHasCalls = latencyRel.summary.total_requests + latencyRel.summary.total_errors > 0;
  const prevHasCalls = Boolean(prevSummary && prevSummary.total_requests + prevSummary.total_errors > 0);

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
          delta={buildPctDelta(
            latencyRel.summary.p95_ms > 0 ? latencyRel.summary.p95_ms : null,
            prevSummary && prevSummary.p95_ms > 0 ? prevSummary.p95_ms : null,
            { context: deltaContext, polarity: "down-good", metricLabel: "Model P95 latency" }
          )}
          subtext={
            latencyRel.summary.p50_ms > 0
              ? `${(latencyRel.summary.timed_requests ?? 0).toLocaleString()} of ${latencyRel.summary.total_requests.toLocaleString()} requests timed`
              : "No latency telemetry recorded"
          }
          tooltipKey="latency_p95"
          icon={<Activity className="h-4 w-4" />}
        />
        <KpiCard
          label="Rate-Limit Errors (429/529)"
          value={latencyRel.summary.rate_limit_errors.toLocaleString()}
          delta={buildPctDelta(latencyRel.summary.rate_limit_errors, prevSummary?.rate_limit_errors, {
            context: deltaContext,
            polarity: "down-good",
            metricLabel: "Rate-limit errors",
          })}
          subtext={`${latencyRel.summary.total_errors.toLocaleString()} total errors (${latencyRel.summary.error_rate_pct}% error rate)`}
          accent={latencyRel.summary.rate_limit_errors > 0 ? "amber" : "default"}
          tooltipKey="rate_limit_errors"
          icon={<Clock className="h-4 w-4" />}
        />
        <KpiCard
          label="API Error Rate"
          value={currHasCalls ? `${latencyRel.summary.error_rate_pct}%` : "—"}
          delta={buildPpDelta(
            currHasCalls ? latencyRel.summary.error_rate_pct : null,
            prevHasCalls ? prevSummary?.error_rate_pct : null,
            { context: deltaContext, polarity: "down-good", metricLabel: "API error rate" }
          )}
          subtext={`${latencyRel.summary.total_errors.toLocaleString()} recorded API errors`}
          tooltipKey="reliability_error_rate"
        />
      </div>

      <InsightsPanel
        storageKey="reliability"
        title="Reliability Insights"
        headline={headline}
        highlights={highlights}
      />

      {isEmptyReport && (
        <EmptyState
          title={emptyCopy.title}
          description={emptyCopy.description}
          hasActiveFilters={hasActiveFilters}
          onClearFilters={onClearFilters}
          onOpenSetup={onOpenSetup}
          canConfigure={canConfigure}
        />
      )}

      <ReliabilityTrends daily={latencyRel.daily ?? []} />
      <div id="reliability-status-errors" className="scroll-mt-6 grid grid-cols-1 gap-6 xl:grid-cols-2">
        <InsightBars
          title="API Errors by HTTP Status"
          tooltipKey="reliability_status_errors"
          allowDecimals={false}
          minHeight={200}
          exportFilename="metis-reliability-errors-by-status-chart"
          exportCsv={() => ({
            headers: ["HTTP Status", "Category", "Errors"],
            rows: errorsByStatus.map((r) => {
              const meta = describeHttpErrorStatus(r.status_code);
              return [meta.code, meta.category, r.count];
            }),
          })}
          emptyMessage="No API errors recorded in this date range."
          rows={errorsByStatus.map((r) => {
            const meta = describeHttpErrorStatus(r.status_code);
            return {
              label: meta.label,
              detail: totalStatusErrors > 0 ? `${((100 * r.count) / totalStatusErrors).toFixed(1)}% of errors` : undefined,
              count: r.count,
            };
          })}
          series={[{ key: "count", label: "Errors", color: "rose" }]}
        />
        <DataTable
          title="HTTP Status Error Breakdown"
          titleTooltipKey="reliability_status_errors"
          rows={errorsByStatus}
          columns={statusErrorColumns}
          rowKey={(r) => String(r.status_code ?? "unreported")}
          defaultSortKey="count"
          defaultSortDir="desc"
          searchPlaceholder="Search HTTP statuses…"
          emptyMessage="No API error status codes recorded in this window."
          exportFilename="metis-reliability-errors-by-status.csv"
          exportRows={(rows) => ({
            headers: ["HTTP Status", "Category", "Errors", "Share (%)"],
            rows: rows.map((r) => {
              const meta = describeHttpErrorStatus(r.status_code);
              return [
                meta.code,
                meta.category,
                r.count,
                totalStatusErrors > 0 ? Number(((100 * r.count) / totalStatusErrors).toFixed(1)) : null,
              ];
            }),
          })}
        />
      </div>
      <InsightBars id="reliability-coverage" className="scroll-mt-6"
        title="Request Telemetry Coverage" tooltipKey="request_coverage_chart" unit="%"
        exportFilename="metis-reliability-telemetry-coverage-chart"
        exportCsv={() => ({
          headers: ["Provider", "Token Usage (%)", "Request Timing (%)", "Client Version (%)", "Known Cost (%)"],
          rows: coverage
            .filter((row) => row.requests > 0)
            .map((row) => [
              getAgentLabel(row.agent_type),
              Number(((100 * row.with_usage) / row.requests).toFixed(1)),
              Number(((100 * row.with_duration) / row.requests).toFixed(1)),
              Number(((100 * row.with_version) / row.requests).toFixed(1)),
              Number(((100 * row.with_cost) / row.requests).toFixed(1)),
            ]),
        })}
        emptyMessage="No API requests to measure coverage in this date range."
        rows={coverage.filter((row) => row.requests > 0).map((row) => ({
          label: getAgentLabel(row.agent_type),
          ...Object.fromEntries(coverageFields.slice(0, 4).map(([key]) => [key, 100 * row[key] / row.requests])),
        }))}
        series={[
          { key: "with_usage", label: "Token usage", color: "indigo" },
          { key: "with_duration", label: "Request timing", color: "sky" },
          { key: "with_version", label: "Client version", color: "emerald" },
          { key: "with_cost", label: "Known cost", color: "amber" },
        ]} />

      <div id="reliability-models" className="scroll-mt-6"><DataTable
        title="Model Latency and API Errors"
        titleTooltipKey="latency_reliability_table"
        rows={latencyRel.by_model}
        columns={latencyColumns}
        rowKey={(r) => `${r.agent_type}:${r.model}`}
        defaultSortKey="requests"
        defaultSortDir="desc"
        searchPlaceholder="Search models or providers…"
        emptyMessage="No model request or error telemetry recorded in this window."
        onRowClick={(r) => onSelectModel(r.model)}
        exportFilename="metis-reliability-models.csv"
        exportRows={(rows) => ({
          headers: [
            "Model",
            "Provider",
            "Requests",
            "Timed Requests",
            "P50 (ms)",
            "P95 (ms)",
            "P99 (ms)",
            "429 / 529 Errors",
            "Error Rate (%)",
          ],
          rows: rows.map((r) => [
            r.model,
            getAgentLabel(r.agent_type),
            r.requests,
            r.timed_requests ?? 0,
            r.p50_ms > 0 ? Math.round(r.p50_ms) : null,
            r.p95_ms > 0 ? Math.round(r.p95_ms) : null,
            r.p99_ms > 0 ? Math.round(r.p99_ms) : null,
            r.rate_limit_errors,
            r.error_rate_pct,
          ]),
        })}
      /></div>

      <div id="reliability-clients" className="scroll-mt-6"><DataTable
        title="Client Versions"
        titleTooltipKey="client_versions_table"
        rows={clientVersions}
        columns={clientVersionColumns}
        rowKey={(r) => `${r.agent_type}:${r.client_surface}:${r.client_version}`}
        defaultSortKey="active_users"
        defaultSortDir="desc"
        searchPlaceholder="Search provider or version…"
        emptyMessage="No client version metadata recorded in this window."
        onRowClick={(r) => onSelectClient(r.agent_type, r.client_version)}
        exportFilename="metis-reliability-client-versions.csv"
        exportRows={(rows) => ({
          headers: ["Provider", "Client Version", "Surface", "Active Users", "Requests", "Timed Requests", "P95 Latency (ms)", "Last Seen"],
          rows: rows.map((r) => [
            getAgentLabel(r.agent_type),
            r.client_version,
            r.client_surface,
            r.active_users,
            r.requests,
            r.timed_requests,
            r.p95_ms,
            r.last_seen_at ?? "",
          ]),
        })}
      /></div>

      <DataTable title="Telemetry Coverage & Freshness" titleTooltipKey="coverage_table" rows={coverage}
        columns={coverageColumns} rowKey={(r) => r.agent_type} defaultSortKey="agent_type"
        searchPlaceholder="Search providers…" emptyMessage="No request, tool, or exporter data in this date range."
        exportFilename="metis-reliability-coverage.csv"
        exportRows={(rows) => ({
          headers: [
            "Provider",
            "Requests",
            "With Token Usage",
            "With Request Timing",
            "With Client Version",
            "With Cost",
            "Tool Events",
            "With Tool Outcome",
            "With Tool Timing",
            "Exporter Metrics",
            "Last Seen",
          ],
          rows: rows.map((r) => [
            getAgentLabel(r.agent_type),
            r.requests,
            r.with_usage,
            r.with_duration,
            r.with_version,
            r.with_cost,
            r.tool_events,
            r.with_outcome,
            r.with_tool_duration,
            r.exporter_metrics,
            r.last_seen_at ?? "",
          ]),
        })} />

      <InsightSection section="reliability_exporter" label="exporter timing and activity" {...analyticsFilters}>
        {({ exporter_latency = [], exporter_reliability_activity = [] }) => (
          <div id="reliability-exporters" className="scroll-mt-6 space-y-6">
            <ExporterTimingChart id="reliability-exporter-timing" rows={exporter_latency} title="Exporter Timing by Model" />
            <ExporterMetricsTable rows={exporter_latency} kind="latency" />
            <ExporterMetricsTable rows={exporter_reliability_activity} kind="reliability" />
          </div>
        )}
      </InsightSection>
    </div>
  );
}
