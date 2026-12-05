import { useCallback, useMemo } from "react";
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
import { Activity, ArrowLeft, CheckCircle2, Clock, ShieldAlert } from "lucide-react";
import { AnalyticsError } from "../components/AnalyticsError";
import { DeveloperLink, type DeveloperNavigation } from "../components/DeveloperLink";
import { ToolEventCount, useToolEventDrilldown } from "../components/ToolEventDrilldown";
import { DataTable, KpiCard, type Column } from "../components/ui";
import { ChartCard } from "../components/ui/ChartCard";
import { getAgentLabel } from "../lib/agents";
import {
  api,
  formatNumber,
  type ToolDetailProviderRow,
  type ToolDetailUserRow,
} from "../lib/api";
import { useChartTheme } from "../lib/chartTheme";
import { useLocalization } from "../lib/localization";
import { useAnalyticsData } from "../lib/useAnalyticsData";

interface Props extends DeveloperNavigation {
  toolName: string;
  days: number;
  startDate?: string;
  endDate?: string;
  team: string;
  agent: string;
  backLabel: string;
  onBack: () => void;
}

export function ToolDetail({
  toolName,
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
    (signal: AbortSignal) => api.toolDetail(toolName, days, team, agent, startDate, endDate, signal),
    [toolName, days, team, agent, startDate, endDate]
  );
  const { data, failed, retry } = useAnalyticsData(load);
  const { openToolEvents, toolEventsDialog } = useToolEventDrilldown({ days, startDate, endDate, team, agent });

  const userColumns = useMemo<Column<ToolDetailUserRow>[]>(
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
        key: "calls",
        label: "Calls",
        tooltipKey: "hotspot_calls",
        align: "right",
        sortValue: (u) => u.calls,
        cellClassName: "tabular-nums font-medium text-slate-900",
        render: (u) => (
          <ToolEventCount
            count={u.calls}
            label={`View ${u.calls} calls for ${u.display_name} in ${u.team_name}`}
            onOpen={() => openToolEvents({ tool_name: toolName, outcome: "all", user_identifier: u.user_identifier, team_name: u.team_name })}
          />
        ),
      },
      {
        key: "accept_rate_pct",
        label: "Accept Rate",
        tooltipKey: "tool_detail_accept_rate",
        align: "right",
        sortValue: (u) => u.accept_rate_pct ?? -1,
        cellClassName: "tabular-nums text-emerald-700",
        render: (u) => (u.accept_rate_pct !== null ? `${u.accept_rate_pct}%` : "—"),
      },
      {
        key: "failed",
        label: "Failures",
        tooltipKey: "tool_detail_failures",
        align: "right",
        sortValue: (u) => u.failed,
        cellClassName: "tabular-nums text-rose-600",
        render: (u) => (
          <ToolEventCount
            count={u.failed}
            label={`View ${u.failed} failures for ${u.display_name} in ${u.team_name}`}
            onOpen={() => openToolEvents({ tool_name: toolName, outcome: "failed", user_identifier: u.user_identifier, team_name: u.team_name })}
          />
        ),
      },
      {
        key: "avg_duration_ms",
        label: "Avg Latency",
        tooltipKey: "hotspot_avg_duration",
        align: "right",
        sortValue: (u) => u.avg_duration_ms,
        cellClassName: "tabular-nums text-slate-600",
        render: (u) => (u.avg_duration_ms > 0 ? `${Math.round(u.avg_duration_ms).toLocaleString()} ms` : "—"),
      },
    ],
    [getUserHref, onSelectUser, openToolEvents, toolName]
  );

  const providerColumns = useMemo<Column<ToolDetailProviderRow>[]>(
    () => [
      {
        key: "agent_type",
        label: "Provider",
        tooltipKey: "rel_agent",
        sortValue: (p) => p.agent_type,
        searchValue: (p) => `${p.agent_type} ${getAgentLabel(p.agent_type)}`,
        cellClassName: "font-medium text-slate-900",
        render: (p) => getAgentLabel(p.agent_type),
      },
      {
        key: "team_name",
        label: "Team",
        tooltipKey: "detail_team",
        sortValue: (p) => p.team_name,
        cellClassName: "text-slate-600",
        render: (p) => p.team_name,
      },
      {
        key: "unique_users",
        label: "Active Developers",
        tooltipKey: "tool_detail_developers",
        align: "right",
        sortValue: (p) => p.unique_users,
        cellClassName: "tabular-nums text-slate-700",
        render: (p) => p.unique_users.toLocaleString(),
      },
      {
        key: "calls",
        label: "Calls",
        tooltipKey: "hotspot_calls",
        align: "right",
        sortValue: (p) => p.calls,
        cellClassName: "tabular-nums font-medium text-slate-900",
        render: (p) => (
          <ToolEventCount
            count={p.calls}
            label={`View ${p.calls} calls for ${getAgentLabel(p.agent_type)} in ${p.team_name}`}
            onOpen={() => openToolEvents({ tool_name: toolName, outcome: "all", agent_type: p.agent_type, team_name: p.team_name })}
          />
        ),
      },
      {
        key: "accept_rate_pct",
        label: "Accept Rate",
        tooltipKey: "tool_detail_accept_rate",
        align: "right",
        sortValue: (p) => p.accept_rate_pct ?? -1,
        cellClassName: "tabular-nums text-emerald-700",
        render: (p) => (p.accept_rate_pct !== null ? `${p.accept_rate_pct}%` : "—"),
      },
      {
        key: "failed",
        label: "Failures",
        tooltipKey: "tool_detail_failures",
        align: "right",
        sortValue: (p) => p.failed,
        cellClassName: "tabular-nums text-rose-600",
        render: (p) => (
          <ToolEventCount
            count={p.failed}
            label={`View ${p.failed} failures for ${getAgentLabel(p.agent_type)} in ${p.team_name}`}
            onOpen={() => openToolEvents({ tool_name: toolName, outcome: "failed", agent_type: p.agent_type, team_name: p.team_name })}
          />
        ),
      },
      {
        key: "avg_duration_ms",
        label: "Avg Latency",
        tooltipKey: "hotspot_avg_duration",
        align: "right",
        sortValue: (p) => p.avg_duration_ms,
        cellClassName: "tabular-nums text-slate-600",
        render: (p) => (p.avg_duration_ms > 0 ? `${Math.round(p.avg_duration_ms).toLocaleString()} ms` : "—"),
      },
    ],
    [openToolEvents, toolName]
  );

  if (failed) {
    return <AnalyticsError retry={retry}>{`Could not load tool details for ${toolName}.`}</AnalyticsError>;
  }
  if (!data) {
    return <p role="status" className="p-8 text-sm text-slate-500">Loading tool details…</p>;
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
          <h1 className="font-mono text-xl font-semibold text-slate-900">{data.tool_name}</h1>
          <p className="text-sm text-slate-500">
            Tool execution volume, developer acceptance, failure rate, and latency breakdown ({data.days}d window).
          </p>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Total Calls"
          tooltipKey="hotspot_calls"
          value={formatNumber(summary.calls)}
          subtext={`${summary.unique_users.toLocaleString()} active developers`}
          accent="indigo"
          icon={<Activity className="h-4 w-4" />}
        />
        <KpiCard
          label="Accept Rate"
          tooltipKey="tool_detail_accept_rate"
          value={summary.accept_rate_pct !== null ? `${summary.accept_rate_pct}%` : "—"}
          subtext={`${summary.accepted.toLocaleString()} accepted · ${summary.rejected.toLocaleString()} rejected`}
          accent={summary.accept_rate_pct !== null && summary.accept_rate_pct < 75 ? "amber" : "emerald"}
          icon={<CheckCircle2 className="h-4 w-4" />}
        />
        <KpiCard
          label="Success Rate"
          tooltipKey="tool_detail_success_rate"
          value={summary.success_rate_pct !== null ? `${summary.success_rate_pct}%` : "—"}
          subtext={
            <>
              <ToolEventCount count={summary.failed} label={`View ${summary.failed} failures for ${toolName}`}
                onOpen={() => openToolEvents({ tool_name: toolName, outcome: "failed" })} />{" failures recorded"}
            </>
          }
          accent={summary.failure_rate_pct !== null && summary.failure_rate_pct >= 10 ? "amber" : "default"}
          icon={<ShieldAlert className="h-4 w-4" />}
        />
        <KpiCard
          label="Avg / P95 Latency"
          tooltipKey="tool_detail_duration"
          value={summary.avg_duration_ms > 0 ? `${Math.round(summary.avg_duration_ms).toLocaleString()} ms` : "—"}
          subtext={summary.p95_duration_ms > 0 ? `P95: ${Math.round(summary.p95_duration_ms).toLocaleString()} ms` : "No duration samples"}
          icon={<Clock className="h-4 w-4" />}
        />
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <ChartCard
          title="Daily Tool Calls & Failures"
          tooltipKey="tool_detail_daily_calls"
          isEmpty={data.daily.length === 0}
          emptyMessage="No tool calls recorded in this date range."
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
                <Bar yAxisId="left" dataKey="calls" name="Calls" fill={chartTheme.series.indigo} radius={[4, 4, 0, 0]} />
                <Line yAxisId="right" type="monotone" dataKey="failed" name="Failures" stroke={chartTheme.series.rose} strokeWidth={2} dot={false} />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        <ChartCard
          title="Daily Accept Rate (%) & Avg Latency (ms)"
          tooltipKey="tool_detail_accept_latency"
          isEmpty={data.daily.length === 0}
          emptyMessage="No daily accept rate or latency samples in this date range."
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
                  domain={[0, 100]}
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(v) => `${v}%`}
                />
                <YAxis
                  yAxisId="right"
                  orientation="right"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(v) => `${v}ms`}
                />
                <Tooltip
                  contentStyle={chartTheme.tooltipContentStyle}
                  labelStyle={chartTheme.tooltipLabelStyle}
                  itemStyle={chartTheme.tooltipItemStyle}
                  labelFormatter={(label) => formatChartDate(String(label))}
                />
                <Area
                  yAxisId="right"
                  type="monotone"
                  dataKey="avg_duration_ms"
                  name="Avg Latency (ms)"
                  stroke={chartTheme.series.amber}
                  fill={chartTheme.areaFill.amber}
                  strokeWidth={1.5}
                />
                <Line
                  yAxisId="left"
                  type="monotone"
                  dataKey="accept_rate_pct"
                  name="Accept Rate %"
                  stroke={chartTheme.series.emerald}
                  strokeWidth={2}
                  connectNulls
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>
      </div>

      <DataTable
        title="Tool Usage by Developer"
        titleTooltipKey="tool_detail_by_user"
        rows={data.by_user}
        columns={userColumns}
        rowKey={(u) => JSON.stringify([u.user_identifier, u.team_name])}
        defaultSortKey="calls"
        defaultSortDir="desc"
        searchPlaceholder="Search developers or teams…"
        emptyMessage="No developer activity recorded for this tool."
        onRowClick={(u) => onSelectUser(u.user_identifier)}
      />

      <DataTable
        title="Breakdown by Provider & Team"
        titleTooltipKey="tool_detail_by_provider"
        rows={data.by_provider}
        columns={providerColumns}
        rowKey={(p) => `${p.agent_type}:${p.team_name}`}
        defaultSortKey="calls"
        defaultSortDir="desc"
        searchPlaceholder="Search providers or teams…"
        emptyMessage="No provider breakdown available for this tool."
      />
      {toolEventsDialog}
    </div>
  );
}
