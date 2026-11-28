import { useCallback, useMemo, useState } from "react";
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
import { AlertTriangle, Clock, Monitor, Terminal, TrendingUp } from "lucide-react";
import { ChartCard, DataTable, InfoTooltip, InsightsPanel, KpiCard, type Column } from "../components/ui";
import { api, type AdoptionInterval, type AdoptionResponse } from "../lib/api";
import { useLocalization } from "../lib/localization";
import { useChartTheme } from "../lib/chartTheme";

import { AnalyticsError } from "../components/AnalyticsError";
import { InsightHeading } from "../components/InsightHeading";
import { useAnalyticsData } from "../lib/useAnalyticsData";
import { InsightSection } from "../components/InsightSection";
import { AdoptionPatterns } from "./AdoptionPatterns";

interface Props {
  days: number;
  startDate?: string;
  endDate?: string;
  team: string;
  agent: string;
  interval?: AdoptionInterval;
  onIntervalChange?: (next: AdoptionInterval) => void;
}

type ToolRow = AdoptionResponse["top_tools"][number];

const INTERVAL_LABELS: Record<AdoptionInterval, string> = { day: "Daily", week: "Weekly", month: "Monthly" };

export function Adoption({ interval: controlledInterval, onIntervalChange, ...filters }: Props) {
  const [localInterval, setLocalInterval] = useState<AdoptionInterval>("week");
  const activeInterval = controlledInterval ?? localInterval;
  const handleIntervalChange = (next: AdoptionInterval) => {
    setLocalInterval(next);
    onIntervalChange?.(next);
  };

  return (
    <div className="space-y-6">
      <InsightHeading
        page="adoption"
        sections={[
          { id: "adoption-patterns", label: "Cohorts and activity" },
          { id: "adoption-tools", label: "Tool usage" },
        ]}
        actions={
          <div className="flex items-center gap-2">
            <div role="group" aria-label="Adoption interval" className="flex rounded-lg border border-slate-200 bg-white p-0.5">
              {(["day", "week", "month"] as const).map((item) => (
                <button key={item} type="button" aria-pressed={activeInterval === item}
                  onClick={() => handleIntervalChange(item)}
                  className={`rounded-md px-3 py-1.5 text-xs font-medium focus-visible:outline-2 focus-visible:outline-indigo-600 ${activeInterval === item ? "bg-indigo-600 text-white" : "text-slate-700 hover:bg-slate-100"}`}>
                  {INTERVAL_LABELS[item]}
                </button>
              ))}
            </div>
            <InfoTooltip tooltipKey="adoption_interval" />
          </div>
        }
      />
      <AdoptionReport {...filters} interval={activeInterval} />

      <section id="adoption-patterns" tabIndex={-1} aria-label="Cohorts and activity">
        <InsightSection section="adoption" label="adoption patterns" {...filters}>
          {(metrics) => <AdoptionPatterns {...metrics} />}
        </InsightSection>
      </section>
    </div>
  );
}

function AdoptionReport({ days, startDate, endDate, team, agent, interval }: Props & { interval: AdoptionInterval }) {
  const chartTheme = useChartTheme();
  const { formatChartDate } = useLocalization();
  const load = useCallback(
    () => api.adoption(days, team, agent, startDate, endDate, interval),
    [days, team, agent, startDate, endDate, interval]
  );
  const { data, failed, retry } = useAnalyticsData(load);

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
        render: (t) => t.tool_name,
      },
      {
        key: "calls",
        label: "Calls",
        tooltipKey: "tool_calls_count",
        align: "right",
        sortValue: (t) => t.calls,
        cellClassName: "tabular-nums",
        render: (t) => t.calls.toLocaleString(),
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
        render: (t) => t.accepted.toLocaleString(),
      },
      {
        key: "rejected",
        label: "Rejected",
        tooltipKey: "tool_rejected",
        align: "right",
        sortValue: (t) => t.rejected,
        cellClassName: "tabular-nums text-amber-700",
        render: (t) => t.rejected.toLocaleString(),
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
        render: (t) => `${t.avg_duration_ms.toLocaleString()} ms`,
      },
    ],
    [totalToolCalls]
  );

  if (!data) {
    return failed ? (
      <AnalyticsError retry={retry}>Could not load adoption metrics.</AnalyticsError>
    ) : (
      <p role="status" className="text-sm text-slate-500">Loading adoption metrics…</p>
    );
  }

  const label = INTERVAL_LABELS[interval];
  const latest = periods.at(-1);
  const previous = periods.at(-2);
  const change = latest?.is_complete && previous?.is_complete
    ? latest.active_users - previous.active_users
    : null;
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

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label={`${label} Active Developers`}
          tooltipKey="latest_wau"
          value={latest ? latest.active_users.toLocaleString() : "0"}
          subtext={
            latest?.is_complete === false
              ? `Partial ${interval} · ${formatPeriod(latest.period_start)}`
              : change !== null ? `${change >= 0 ? "+" : ""}${change} vs prior ${interval}` : undefined
          }
          accent="indigo"
          icon={<TrendingUp className="h-4 w-4" />}
        />
        <KpiCard
          label="Sessions / Active User"
          tooltipKey="sessions_per_user"
          value={latest ? String(latest.sessions_per_user) : "0"}
          subtext={
            latest
              ? latest.is_complete === false
                ? `Partial ${interval} · ${latest.sessions.toLocaleString()} distinct sessions`
                : `${latest.sessions.toLocaleString()} distinct sessions`
              : undefined
          }
          icon={<Terminal className="h-4 w-4" />}
        />
        <KpiCard
          label="Active Coding Hours"
          tooltipKey="active_coding_hours"
          value={latest ? `${latest.active_hours}h` : "0h"}
          subtext={latest?.is_complete === false ? `Partial ${interval}` : `Latest ${interval} total`}
          accent="emerald"
          icon={<Clock className="h-4 w-4" />}
        />
        <KpiCard
          label="API Error Rate"
          tooltipKey="api_error_rate"
          value={latest && latest.requests + latest.errors > 0 ? `${latest.error_rate_pct}%` : "—"}
          subtext={
            latest
              ? latest.is_complete === false
                ? `Partial ${interval} · ${latest.errors.toLocaleString()} errors`
                : `${latest.errors.toLocaleString()} errors`
              : undefined
          }
          accent={latest && latest.error_rate_pct > 5 ? "amber" : "default"}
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

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <ChartCard
          title={`${label} Active Developers and Sessions`}
          isEmpty={periods.length === 0}
          emptyMessage="No activity in the selected date range."
          tooltipKey="wau_and_sessions_chart"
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
            <h2 className="mb-3 flex items-center gap-2 text-sm font-semibold text-slate-900">
              <Monitor className="h-4 w-4 text-slate-400" />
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
        </div>
      </div>

      {depthReliabilitySeries.length > 0 && (
        <ChartCard
          title={`${label} Engagement and Error Rate`}
          tooltipKey="adoption_depth_reliability_chart"
          headerRight={
            <div className="flex items-center gap-3 text-[11px] text-slate-500">
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-full bg-indigo-500" /> Hours / Active Dev
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-full bg-rose-500" /> API Error Rate %
              </span>
            </div>
          }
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
                  name="Hours / Active Dev"
                  fill={chartTheme.series.indigoSoft}
                  radius={[4, 4, 0, 0]}
                />
                <Line
                  yAxisId="right"
                  type="monotone"
                  dataKey="error_rate_pct"
                  name="API Error Rate %"
                  stroke={chartTheme.series.rose}
                  strokeWidth={2}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>
      )}

      <section id="adoption-tools" tabIndex={-1} aria-label="Tool usage">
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
        />
      </section>
    </div>
  );
}
