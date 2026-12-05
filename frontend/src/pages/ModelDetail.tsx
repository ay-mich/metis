import { useCallback, useMemo } from "react";
import {
  Area,
  AreaChart,
  Bar,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { AlertTriangle, ArrowLeft, Brain, DollarSign, Gauge } from "lucide-react";
import { AnalyticsError } from "../components/AnalyticsError";
import { DeveloperLink, type DeveloperNavigation } from "../components/DeveloperLink";
import { DataTable, KpiCard, type Column } from "../components/ui";
import { ChartCard } from "../components/ui/ChartCard";
import { getAgentLabel } from "../lib/agents";
import {
  api,
  formatCostCoverage,
  formatKnownCost,
  formatMoney,
  formatNumber,
  type ModelDetailErrorRow,
  type ModelDetailUserRow,
} from "../lib/api";
import { useChartTheme } from "../lib/chartTheme";
import { useLocalization } from "../lib/localization";
import { useAnalyticsData } from "../lib/useAnalyticsData";

interface Props extends DeveloperNavigation {
  modelName: string;
  days: number;
  startDate?: string;
  endDate?: string;
  team: string;
  agent: string;
  backLabel: string;
  onBack: () => void;
}

export function ModelDetail({
  modelName,
  days,
  startDate,
  endDate,
  team,
  agent,
  backLabel,
  onBack,
  onSelectUser,
  getUserHref,
}: Props) {
  const chartTheme = useChartTheme();
  const { formatChartDate } = useLocalization();
  const load = useCallback(
    (signal: AbortSignal) => api.modelDetail(modelName, days, team, agent, startDate, endDate, signal),
    [modelName, days, team, agent, startDate, endDate]
  );
  const { data, failed, retry } = useAnalyticsData(load);

  const userColumns = useMemo<Column<ModelDetailUserRow>[]>(
    () => [
      {
        key: "display_name",
        label: "Developer",
        tooltipKey: "developer_profile_link",
        sortValue: (u) => u.display_name,
        searchValue: (u) => `${u.display_name} ${u.user_identifier}`,
        cellClassName: "font-medium text-slate-900",
        render: (u) => (
          <DeveloperLink developer={u} getUserHref={getUserHref} onSelectUser={onSelectUser} />
        ),
      },
      {
        key: "team_name",
        label: "Team",
        tooltipKey: "detail_team",
        sortValue: (u) => u.team_name,
        cellClassName: "text-slate-600",
        render: (u) => u.team_name,
      },
      {
        key: "requests",
        label: "Requests",
        tooltipKey: "rel_requests",
        align: "right",
        sortValue: (u) => u.requests,
        cellClassName: "tabular-nums font-medium text-slate-900",
        render: (u) => u.requests.toLocaleString(),
      },
      {
        key: "errors",
        label: "Errors",
        tooltipKey: "detail_api_errors",
        align: "right",
        sortValue: (u) => u.errors,
        cellClassName: "tabular-nums text-rose-600",
        render: (u) => u.errors.toLocaleString(),
      },
      {
        key: "total_tokens",
        label: "Total Tokens",
        tooltipKey: "total_tokens",
        align: "right",
        sortValue: (u) => u.total_tokens,
        cellClassName: "tabular-nums text-slate-700",
        render: (u) => formatNumber(u.total_tokens),
      },
      {
        key: "reasoning_tokens",
        label: "Reasoning Tokens",
        tooltipKey: "reasoning_tokens",
        align: "right",
        sortValue: (u) => u.reasoning_tokens,
        cellClassName: "tabular-nums text-indigo-700",
        render: (u) => formatNumber(u.reasoning_tokens),
      },
      {
        key: "cost_usd",
        label: "Known Spend",
        tooltipKey: "estimated_spend",
        align: "right",
        sortValue: (u) => (u.priced_requests > 0 ? u.cost_usd : -1),
        cellClassName: "tabular-nums font-medium text-slate-900",
        render: (u) => (u.priced_requests > 0 ? formatMoney(u.cost_usd) : "—"),
      },
    ],
    [getUserHref, onSelectUser]
  );

  const errorColumns = useMemo<Column<ModelDetailErrorRow>[]>(
    () => [
      {
        key: "error_type",
        label: "Error Category",
        tooltipKey: "model_detail_errors",
        sortValue: (e) => e.error_type,
        cellClassName: "font-mono text-xs font-medium text-slate-900",
        render: (e) => e.error_type,
      },
      {
        key: "agent_type",
        label: "Provider",
        tooltipKey: "rel_agent",
        sortValue: (e) => e.agent_type,
        searchValue: (e) => `${e.agent_type} ${getAgentLabel(e.agent_type)}`,
        cellClassName: "text-slate-600",
        render: (e) => getAgentLabel(e.agent_type),
      },
      {
        key: "count",
        label: "Count",
        tooltipKey: "detail_api_errors",
        align: "right",
        sortValue: (e) => e.count,
        cellClassName: "tabular-nums font-medium text-rose-600",
        render: (e) => e.count.toLocaleString(),
      },
    ],
    []
  );

  if (failed) {
    return <AnalyticsError retry={retry}>{`Could not load model details for ${modelName}.`}</AnalyticsError>;
  }
  if (!data) {
    return <p role="status" className="p-8 text-sm text-slate-500">Loading model details…</p>;
  }

  const { summary } = data;

  return (
    <div className="space-y-6">
      <div className="space-y-2">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1.5 text-xs font-medium text-indigo-600 hover:text-indigo-800"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          Back to {backLabel}
        </button>
        <div>
          <h1 className="font-mono text-xl font-semibold text-slate-900">{data.model}</h1>
          <p className="text-sm text-slate-500">
            Model spend, pricing coverage, reasoning token share, latency percentiles, and reliability ({data.days}d window).
          </p>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Known Spend"
          tooltipKey="estimated_spend"
          value={formatKnownCost(summary.cost_usd, summary.cost_coverage)}
          subtext={formatCostCoverage(summary.cost_coverage)}
          accent="indigo"
          icon={<DollarSign className="h-4 w-4" />}
        />
        <KpiCard
          label="Requests & Errors"
          tooltipKey="model_detail_request_errors"
          value={formatNumber(summary.requests)}
          subtext={`${summary.errors.toLocaleString()} errors (${summary.error_rate_pct}%) · ${summary.rate_limit_errors.toLocaleString()} rate limits`}
          accent={summary.error_rate_pct >= 5 ? "amber" : "default"}
          icon={<AlertTriangle className="h-4 w-4" />}
        />
        <KpiCard
          label="P95 Latency"
          tooltipKey="rel_p95_ms"
          value={summary.p95_ms > 0 ? `${Math.round(summary.p95_ms).toLocaleString()} ms` : "—"}
          subtext={
            summary.p50_ms > 0
              ? `P50: ${Math.round(summary.p50_ms).toLocaleString()} ms · P99: ${Math.round(summary.p99_ms).toLocaleString()} ms`
              : "No latency samples"
          }
          icon={<Gauge className="h-4 w-4" />}
        />
        <KpiCard
          label="Cache Hit / Thinking"
          tooltipKey="model_detail_cache_reasoning"
          value={summary.total_tokens > 0 ? `${summary.cache_hit_ratio_pct}%` : "—"}
          subtext={
            summary.total_tokens > 0
              ? `Thinking share: ${summary.reasoning_share_pct}% (${formatNumber(summary.reasoning_tokens)} tok)`
              : "No token usage in window"
          }
          accent="emerald"
          icon={<Brain className="h-4 w-4" />}
        />
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <ChartCard
          title="Daily Spend & Requests"
          tooltipKey="model_detail_daily_spend"
          isEmpty={data.daily.length === 0}
          emptyMessage="No model requests recorded in this date range."
        >
          <div className="h-60">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={data.daily}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                <XAxis
                  dataKey="day"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(v) => formatChartDate(v)}
                />
                <YAxis
                  yAxisId="left"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(v) => formatMoney(Number(v))}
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
                  labelFormatter={(label) => formatChartDate(String(label))}
                  formatter={(val, name) => {
                    if (typeof val !== "number") return val;
                    return [name === "Spend" ? formatMoney(val) : val.toLocaleString(), name];
                  }}
                />
                <Area
                  yAxisId="left"
                  type="monotone"
                  dataKey="cost_usd"
                  name="Spend"
                  stroke={chartTheme.series.indigo}
                  fill={chartTheme.areaFill.indigo}
                  strokeWidth={2}
                />
                <Line
                  yAxisId="right"
                  type="monotone"
                  dataKey="requests"
                  name="Requests"
                  stroke={chartTheme.series.sky}
                  strokeWidth={2}
                  dot={false}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        <ChartCard
          title="Daily Latency (P50 / P95 ms) & Errors"
          tooltipKey="model_detail_daily_latency"
          isEmpty={data.daily.length === 0}
          emptyMessage="No latency or error samples recorded in this date range."
        >
          <div className="h-60">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={data.daily}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                <XAxis
                  dataKey="day"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(v) => formatChartDate(v)}
                />
                <YAxis
                  yAxisId="left"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(v) => `${v}ms`}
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
                  labelFormatter={(label) => formatChartDate(String(label))}
                  cursor={{ fill: chartTheme.cursorFill }}
                />
                <Bar yAxisId="right" dataKey="errors" name="Errors" fill={chartTheme.series.rose} radius={[3, 3, 0, 0]} />
                <Line yAxisId="left" type="monotone" dataKey="p95_ms" name="P95 (ms)" stroke={chartTheme.series.amber} strokeWidth={2} dot={false} />
                <Line yAxisId="left" type="monotone" dataKey="p50_ms" name="P50 (ms)" stroke={chartTheme.series.emerald} strokeWidth={2} dot={false} />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>
      </div>

      <ChartCard
        title="Daily Token Mix"
        tooltipKey="model_detail_token_mix"
        isEmpty={data.daily.length === 0}
        emptyMessage="No token usage recorded for this model in this date range."
      >
        <div className="h-60">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={data.daily}>
              <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
              <XAxis
                dataKey="day"
                tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                stroke={chartTheme.axisStroke}
                tickFormatter={(v) => formatChartDate(v)}
              />
              <YAxis
                tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                stroke={chartTheme.axisStroke}
                tickFormatter={(v) => formatNumber(v)}
              />
              <Tooltip
                contentStyle={chartTheme.tooltipContentStyle}
                labelStyle={chartTheme.tooltipLabelStyle}
                itemStyle={chartTheme.tooltipItemStyle}
                labelFormatter={(label) => formatChartDate(String(label))}
                formatter={(val, name) => typeof val === "number" ? [formatNumber(val), name] : val}
              />
              <Area type="monotone" dataKey="cache_read_tokens" name="Cache Read" stackId="1" stroke={chartTheme.series.emerald} fill={chartTheme.areaFill.emerald} />
              <Area type="monotone" dataKey="cache_creation_tokens" name="Cache Write" stackId="1" stroke={chartTheme.series.indigoSoft} fill={chartTheme.areaFill.indigo} />
              <Area type="monotone" dataKey="input_tokens" name="Input" stackId="1" stroke={chartTheme.series.amber} fill={chartTheme.areaFill.amber} />
              <Area type="monotone" dataKey="output_tokens" name="Output" stackId="1" stroke={chartTheme.series.sky} fill={chartTheme.areaFill.sky} />
              <Area type="monotone" dataKey="reasoning_tokens" name="Reasoning" stackId="1" stroke={chartTheme.series.rose} fill={chartTheme.areaFill.rose} />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      </ChartCard>

      <DataTable
        title="Model Usage by Developer"
        titleTooltipKey="model_detail_by_user"
        rows={data.by_user}
        columns={userColumns}
        rowKey={(u) => u.user_identifier}
        defaultSortKey="requests"
        defaultSortDir="desc"
        searchPlaceholder="Search developers or teams…"
        emptyMessage="No developer activity recorded for this model."
        onRowClick={(u) => onSelectUser(u.user_identifier)}
      />

      {data.errors_by_type.length > 0 && (
        <DataTable
          title="API Errors by Category"
          titleTooltipKey="model_detail_errors"
          rows={data.errors_by_type}
          columns={errorColumns}
          rowKey={(e) => `${e.agent_type}:${e.error_type}`}
          defaultSortKey="count"
          defaultSortDir="desc"
          searchPlaceholder="Search error categories…"
          emptyMessage="No API errors recorded for this model."
        />
      )}
    </div>
  );
}
