import { useCallback, useMemo, type ReactNode } from "react";
import { DrilldownLink } from "../components/DrilldownLink";
import { ToolEventCount, useToolEventDrilldown } from "../components/ToolEventDrilldown";
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { AlertTriangle, Clock, Terminal, TrendingUp } from "lucide-react";
import { DataTable, EmptyState, InfoTooltip, InsightsPanel, KpiCard, ReportSkeleton, type Column } from "../components/ui";
import { ChartCard } from "../components/ui/ChartCard";
import { api, formatActiveTimeSource, type AdoptionInterval, type AdoptionResponse } from "../lib/api";
import { useLocalization } from "../lib/localization";
import { describeHttpErrorStatus } from "../lib/httpErrors";
import { buildPctDelta, buildPpDelta } from "../lib/periodDelta";
import { resolveReportEmptyState } from "../lib/reportStates";
import { useChartTheme } from "../lib/chartTheme";

import { AnalyticsError } from "../components/AnalyticsError";
import { InsightHeading } from "../components/InsightHeading";
import { useAnalyticsData } from "../lib/useAnalyticsData";
import { AdoptionPatterns } from "./AdoptionPatterns";

interface Props {
  days: number;
  startDate?: string;
  endDate?: string;
  team: string;
  agent: string;
  interval?: AdoptionInterval;
  canConfigure?: boolean;
  hasActiveFilters?: boolean;
  onClearFilters?: () => void;
  onOpenSetup?: () => void;
  onSelectTool: (toolName: string) => void;
  getToolHref: (toolName: string) => string;
}

type ToolRow = AdoptionResponse["top_tools"][number];

const INTERVAL_LABELS: Record<AdoptionInterval, string> = { day: "Daily", week: "Weekly", month: "Monthly" };

export function Adoption({ interval: activeInterval = "week", ...filters }: Props) {
  const { days, team, agent, startDate, endDate } = filters;
  const loadPatterns = useCallback(
    (signal: AbortSignal) => api.deepInsights("adoption", { days, team, agent, startDate, endDate }, signal),
    [days, team, agent, startDate, endDate]
  );
  const { data: patterns, failed, retry } = useAnalyticsData(loadPatterns);

  return (
    <div className="space-y-6">
      <InsightHeading
        page="adoption"
      />
      <AdoptionReport
        {...filters}
        interval={activeInterval}
        afterTrends={
          failed ? (
            <AnalyticsError retry={retry}>Could not load adoption cohorts and activity patterns.</AnalyticsError>
          ) : patterns ? (
            <AdoptionPatterns {...patterns} />
          ) : (
            <ReportSkeleton label="Loading adoption patterns…" kpiCount={0} charts={2} showTable />
          )
        }
      />
    </div>
  );
}

function AdoptionReport({
  days,
  startDate,
  endDate,
  team,
  agent,
  interval,
  canConfigure = true,
  hasActiveFilters = false,
  onClearFilters,
  onOpenSetup,
  onSelectTool,
  getToolHref,
  afterTrends,
}: Props & { interval: AdoptionInterval; afterTrends: ReactNode }) {
  const chartTheme = useChartTheme();
  const { formatChartDate } = useLocalization();
  const load = useCallback(
    (signal: AbortSignal) => api.adoption(days, team, agent, startDate, endDate, interval, signal),
    [days, team, agent, startDate, endDate, interval]
  );
  const { data, failed, retry } = useAnalyticsData(load);

  const { openToolEvents, toolEventsDialog } = useToolEventDrilldown({ days, startDate, endDate, team, agent });
  const totalToolCalls = data?.total_tool_calls ?? 0;

  const periods = useMemo(() => {
    if (data?.periods) return data.periods;
    return (data?.weekly ?? []).map(({ week_start, wau, ...row }) => ({
      ...row, period_start: week_start, active_users: wau,
    }));
  }, [data]);

  const partialPeriodStarts = useMemo(
    () => new Set(periods.filter((p) => p.is_complete === false).map((p) => p.period_start)),
    [periods]
  );

  const depthReliabilitySeries = periods.map((period) => ({
    ...period,
    hours_per_user: period.active_users > 0 ? Number((period.active_hours / period.active_users).toFixed(1)) : 0,
  }));

  const toolColumns = useMemo<Column<ToolRow>[]>(
    () => [
      {
        key: "tool_name",
        label: "Tool",
        sortValue: (t) => t.tool_name,
        cellClassName: "font-mono font-medium text-slate-900",
        render: (t) => (
          <DrilldownLink href={getToolHref(t.tool_name)} onNavigate={() => onSelectTool(t.tool_name)}>
            {t.tool_name}
          </DrilldownLink>
        ),
      },
      {
        key: "calls",
        label: "Calls",
        tooltipKey: "tool_calls_count",
        align: "right",
        sortValue: (t) => t.calls,
        cellClassName: "tabular-nums",
        render: (t) => (
          <ToolEventCount
            count={t.calls}
            label={`View ${t.calls} calls for ${t.tool_name}`}
            onOpen={() => openToolEvents({ tool_name: t.tool_name, outcome: "all" })}
          />
        ),
      },
      {
        key: "share_pct",
        label: "Share",
        tooltipKey: "tool_share_pct",
        align: "right",
        sortValue: (t) => (totalToolCalls > 0 ? (t.calls / totalToolCalls) * 100 : 0),
        cellClassName: "tabular-nums text-slate-600",
        render: (t) =>
          totalToolCalls > 0 ? `${((t.calls / totalToolCalls) * 100).toFixed(1)}%` : "—",
      },
      {
        key: "accepted",
        label: "Accepted",
        tooltipKey: "tool_accepted",
        align: "right",
        sortValue: (t) => t.accepted,
        cellClassName: "tabular-nums text-emerald-700",
        render: (t) => (
          <ToolEventCount
            count={t.accepted}
            label={`View ${t.accepted} accepted calls for ${t.tool_name}`}
            onOpen={() => openToolEvents({ tool_name: t.tool_name, outcome: "accepted" })}
          />
        ),
      },
      {
        key: "rejected",
        label: "Rejected",
        tooltipKey: "tool_rejected",
        align: "right",
        sortValue: (t) => t.rejected,
        cellClassName: "tabular-nums text-amber-700",
        render: (t) => (
          <ToolEventCount
            count={t.rejected}
            label={`View ${t.rejected} rejected calls for ${t.tool_name}`}
            onOpen={() => openToolEvents({ tool_name: t.tool_name, outcome: "rejected" })}
          />
        ),
      },
      {
        key: "accept_rate",
        label: "Accept Rate",
        tooltipKey: "tool_accept_rate",
        align: "right",
        sortValue: (t) => t.accept_rate_pct,
        searchValue: (t) => (t.accept_rate_pct !== null ? `${t.accept_rate_pct}%` : "—"),
        cellClassName: "tabular-nums",
        render: (t) => (t.accept_rate_pct !== null ? `${t.accept_rate_pct}%` : "—"),
      },
      {
        key: "friction",
        label: "Signal",
        tooltipKey: "tool_friction_signal",
        align: "right",
        sortValue: (t) => t.accept_rate_pct ?? -1,
        render: (t) => {
          if (t.accept_rate_pct === null) return <span className="text-slate-400">—</span>;
          if (t.accept_rate_pct >= 90) {
            return (
              <span className="inline-flex rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-700">
                High Trust
              </span>
            );
          }
          if (t.accept_rate_pct < 75) {
            return (
              <span className="inline-flex rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-medium text-amber-700">
                High Friction
              </span>
            );
          }
          return (
            <span className="inline-flex rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-medium text-slate-600">
              Normal
            </span>
          );
        },
      },
      {
        key: "avg_duration_ms",
        label: "Avg Duration",
        tooltipKey: "tool_avg_duration",
        align: "right",
        sortValue: (t) => t.avg_duration_ms,
        searchValue: (t) => `${t.avg_duration_ms.toLocaleString()} ms`,
        cellClassName: "tabular-nums text-slate-600",
        render: (t) => t.avg_duration_ms > 0 ? `${t.avg_duration_ms.toLocaleString()} ms` : "—",
      },
    ],
    [totalToolCalls, getToolHref, onSelectTool, openToolEvents]
  );

  if (!data) {
    return <div className="space-y-6">
      {failed ? <AnalyticsError retry={retry}>Could not load adoption metrics.</AnalyticsError>
        : <ReportSkeleton label="Loading adoption metrics…" kpiCount={4} charts={2} showTable />}
      {afterTrends}
    </div>;
  }

  const isEmptyReport =
    periods.length === 0 &&
    data.top_tools.length === 0 &&
    data.surfaces.length === 0 &&
    data.errors.length === 0 &&
    (data.errors_by_status ?? []).length === 0;
  const emptyCopy = resolveReportEmptyState("adoption activity", hasActiveFilters);

  const label = INTERVAL_LABELS[interval];
  const latest = periods.at(-1);
  const completePeriods = periods.filter((p) => p.is_complete !== false);
  const lastComplete = completePeriods.at(-1);
  const displayPeriod =
    lastComplete && (lastComplete.active_users > 0 || !latest?.active_users)
      ? lastComplete
      : latest;
  const displayIdx = displayPeriod ? periods.indexOf(displayPeriod) : -1;
  const prevPeriod = displayIdx > 0 ? periods[displayIdx - 1] : undefined;
  const canCompareBuckets = Boolean(
    displayPeriod?.is_complete !== false && prevPeriod?.is_complete !== false
  );
  const bucketContext = `vs prior ${interval}`;
  const formatPeriod = (day: unknown) =>
    interval === "month"
      ? formatChartDate(day, { monthOnly: true })
      : formatChartDate(day);
  const formatTooltipPeriod = (day: unknown) => {
    const formatted = formatPeriod(day);
    return typeof day === "string" && partialPeriodStarts.has(day)
      ? `${formatted} (partial ${interval})`
      : formatted;
  };
  const currHours =
    displayPeriod && displayPeriod.active_time_source !== "unavailable"
      ? displayPeriod.active_hours
      : null;
  const prevHours =
    canCompareBuckets && prevPeriod && prevPeriod.active_time_source !== "unavailable"
      ? prevPeriod.active_hours
      : null;
  const currHasCalls = Boolean(displayPeriod && displayPeriod.requests + displayPeriod.errors > 0);
  const prevHasCalls = Boolean(
    canCompareBuckets && prevPeriod && prevPeriod.requests + prevPeriod.errors > 0
  );

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label={`${label} Active Developers`}
          tooltipKey="latest_wau"
          value={displayPeriod ? displayPeriod.active_users.toLocaleString() : "0"}
          delta={buildPctDelta(
            displayPeriod?.active_users,
            canCompareBuckets ? prevPeriod?.active_users : null,
            { context: bucketContext, polarity: "up-good", metricLabel: `${label} active developers` }
          )}
          subtext={
            displayPeriod?.is_complete === false
              ? `Partial ${interval} · ${formatPeriod(displayPeriod.period_start)}`
              : displayPeriod ? formatPeriod(displayPeriod.period_start) : undefined
          }
          accent="indigo"
          icon={<TrendingUp className="h-4 w-4" />}
        />
        <KpiCard
          label="Sessions / Active User"
          tooltipKey="sessions_per_user"
          value={displayPeriod ? String(displayPeriod.sessions_per_user) : "0"}
          delta={buildPctDelta(
            displayPeriod?.sessions_per_user,
            canCompareBuckets ? prevPeriod?.sessions_per_user : null,
            { context: bucketContext, polarity: "up-good", metricLabel: "Sessions per active user" }
          )}
          subtext={
            displayPeriod
              ? displayPeriod.is_complete === false
                ? `Partial ${interval} · ${displayPeriod.sessions.toLocaleString()} distinct sessions`
                : `${displayPeriod.sessions.toLocaleString()} distinct sessions`
              : undefined
          }
          icon={<Terminal className="h-4 w-4" />}
        />
        <KpiCard
          label="Active Coding Hours"
          tooltipKey="active_coding_hours"
          value={currHours !== null ? `${currHours}h` : "—"}
          delta={buildPctDelta(currHours, prevHours, {
            context: bucketContext,
            polarity: "up-good",
            metricLabel: "Active coding hours",
          })}
          subtext={[displayPeriod?.is_complete === false ? `Partial ${interval}` : null,
            formatActiveTimeSource(displayPeriod?.active_time_source)].filter(Boolean).join(" · ")}
          accent="emerald"
          icon={<Clock className="h-4 w-4" />}
        />
        <KpiCard
          label="API Error Rate"
          tooltipKey="api_error_rate"
          value={currHasCalls && displayPeriod ? `${displayPeriod.error_rate_pct}%` : "—"}
          delta={buildPpDelta(
            currHasCalls ? displayPeriod?.error_rate_pct : null,
            prevHasCalls ? prevPeriod?.error_rate_pct : null,
            { context: bucketContext, polarity: "down-good", metricLabel: "API error rate" }
          )}
          subtext={
            displayPeriod
              ? displayPeriod.is_complete === false
                ? `Partial ${interval} · ${displayPeriod.errors.toLocaleString()} errors`
                : `${displayPeriod.errors.toLocaleString()} errors`
              : undefined
          }
          accent={displayPeriod && displayPeriod.error_rate_pct > 5 ? "amber" : "default"}
          icon={<AlertTriangle className="h-4 w-4" />}
        />
      </div>

      {data.insights && (
        <InsightsPanel
          storageKey="adoption"
          title="Adoption Insights"
          headline={data.insights.headline}
          highlights={data.insights.highlights}
        />
      )}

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

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <ChartCard
          title={`${label} Active Developers and Sessions`}
          isEmpty={periods.length === 0}
          emptyMessage="No activity in the selected date range."
          tooltipKey="wau_and_sessions_chart"
          exportFilename={`metis-adoption-${interval}-activity`}
          exportCsv={() => ({
            headers: ["Period Start", "Active Developers", "Sessions", "Requests", "Complete Period"],
            rows: periods.map((p) => [
              p.period_start,
              p.active_users,
              p.sessions,
              p.requests,
              p.is_complete === false ? "No" : "Yes",
            ]),
          })}
          className="lg:col-span-2"
        >
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={periods}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                <XAxis
                  dataKey="period_start"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={formatPeriod}
                />
                <YAxis
                  yAxisId="left"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                />
                <YAxis
                  yAxisId="right"
                  orientation="right"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                />
                <Tooltip
                  contentStyle={chartTheme.tooltipContentStyle}
                  labelStyle={chartTheme.tooltipLabelStyle}
                  itemStyle={chartTheme.tooltipItemStyle}
                  labelFormatter={(v) => formatTooltipPeriod(v)}
                  cursor={{ fill: chartTheme.cursorFill }}
                />
                <Bar
                  yAxisId="left"
                  dataKey="active_users"
                  name="Active developers"
                  fill={chartTheme.series.indigo}
                  radius={[4, 4, 0, 0]}
                />
                <Line
                  yAxisId="right"
                  type="monotone"
                  dataKey="sessions"
                  name="Sessions"
                  stroke={chartTheme.series.emerald}
                  strokeWidth={2}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        <div className="space-y-6">
          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <h2 className="mb-3 inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900">
              <span>Client Surfaces</span>
              <InfoTooltip tooltipKey="client_surfaces" />
            </h2>
            <div className="space-y-3">
              {data.surfaces.map((s) => (
                <div key={s.surface} className="flex items-center justify-between text-xs">
                  <span className="font-medium uppercase text-slate-700">{s.surface}</span>
                  <span className="tabular-nums text-slate-600">
                    {s.users.toLocaleString()} users · {s.requests.toLocaleString()} reqs
                  </span>
                </div>
              ))}
              {data.surfaces.length === 0 && (
                <p className="text-xs text-slate-400">No surface data yet.</p>
              )}
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <h2 className="mb-3 inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900">
              <span>API Errors by Category</span>
              <InfoTooltip tooltipKey="api_errors_by_category" />
            </h2>
            <div className="space-y-2">
              {data.errors.map((e) => (
                <div key={e.error_type} className="flex items-center justify-between text-xs">
                  <span className="font-mono text-slate-700">{e.error_type}</span>
                  <span className="rounded-full bg-rose-50 px-2 py-0.5 font-medium tabular-nums text-rose-700">
                    {e.count.toLocaleString()}
                  </span>
                </div>
              ))}
              {data.errors.length === 0 && (
                <p className="text-xs text-slate-400">No API errors recorded.</p>
              )}
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <h2 className="mb-3 inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900">
              <span>API Errors by HTTP Status</span>
              <InfoTooltip tooltipKey="api_errors_by_status" />
            </h2>
            <div className="space-y-2">
              {(data.errors_by_status ?? []).map((e) => {
                const meta = describeHttpErrorStatus(e.status_code);
                return (
                  <div key={String(e.status_code ?? "unreported")} className="flex items-center justify-between text-xs">
                    <span className="font-mono text-slate-700">{meta.label}</span>
                    <span className="rounded-full bg-rose-50 px-2 py-0.5 font-medium tabular-nums text-rose-700">
                      {e.count.toLocaleString()}
                    </span>
                  </div>
                );
              })}
              {(data.errors_by_status ?? []).length === 0 && (
                <p className="text-xs text-slate-400">No HTTP status errors recorded.</p>
              )}
            </div>
          </div>
        </div>
      </div>

      {depthReliabilitySeries.length > 0 && (
        <ChartCard
          title={`${label} Engagement and Error Rate`}
          tooltipKey="adoption_depth_reliability_chart"
          exportFilename={`metis-adoption-${interval}-engagement`}
          exportCsv={() => ({
            headers: ["Period Start", "Hours per Active Developer", "API Error Rate (%)", "Errors"],
            rows: depthReliabilitySeries.map((p) => [
              p.period_start,
              p.hours_per_user,
              p.error_rate_pct,
              p.errors,
            ]),
          })}
        >
          <div className="h-56">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={depthReliabilitySeries}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                <XAxis
                  dataKey="period_start"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={formatPeriod}
                />
                <YAxis
                  yAxisId="left"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  unit="h"
                />
                <YAxis
                  yAxisId="right"
                  orientation="right"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  unit="%"
                />
                <Tooltip
                  contentStyle={chartTheme.tooltipContentStyle}
                  labelStyle={chartTheme.tooltipLabelStyle}
                  itemStyle={chartTheme.tooltipItemStyle}
                  labelFormatter={(v) => formatTooltipPeriod(v)}
                  cursor={{ fill: chartTheme.cursorFill }}
                />
                <Bar
                  yAxisId="left"
                  dataKey="hours_per_user"
                  name="Hours per active developer"
                  fill={chartTheme.series.indigoSoft}
                  radius={[4, 4, 0, 0]}
                />
                <Line
                  yAxisId="right"
                  type="monotone"
                  dataKey="error_rate_pct"
                  name="API error rate (%)"
                  stroke={chartTheme.series.rose}
                  strokeWidth={2}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>
      )}

      {afterTrends}

      <section id="adoption-tools" className="scroll-mt-6" tabIndex={-1} aria-label="Tool usage">
        <DataTable
          title="Top Tool Calls & Accept Rates"
          titleTooltipKey="top_tool_calls"
          rows={data.top_tools}
          columns={toolColumns}
          rowKey={(t) => t.tool_name}
          defaultSortKey="calls"
          defaultSortDir="desc"
          searchPlaceholder="Search tools…"
          emptyMessage="No tool calls recorded yet."
          onRowClick={(t) => onSelectTool(t.tool_name)}
          exportFilename="metis-adoption-top-tools.csv"
          exportRows={(rows) => ({
            headers: ["Tool", "Calls", "Share (%)", "Accepted", "Rejected", "Accept Rate (%)", "Signal", "Avg Duration (ms)"],
            rows: rows.map((t) => {
              const signal = t.accept_rate_pct === null
                ? ""
                : t.accept_rate_pct >= 90
                  ? "High Trust"
                  : t.accept_rate_pct < 75
                    ? "High Friction"
                    : "Normal";
              return [
                t.tool_name,
                t.calls,
                totalToolCalls > 0 ? Number(((t.calls / totalToolCalls) * 100).toFixed(2)) : null,
                t.accepted,
                t.rejected,
                t.accept_rate_pct,
                signal,
                t.avg_duration_ms > 0 ? t.avg_duration_ms : null,
              ];
            }),
          })}
        />
      </section>
      {toolEventsDialog}
    </div>
  );
}
