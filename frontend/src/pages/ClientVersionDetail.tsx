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
import { Activity, AlertTriangle, ArrowLeft, Clock, Users } from "lucide-react";
import { AnalyticsError } from "../components/AnalyticsError";
import { DeveloperLink, type DeveloperNavigation } from "../components/DeveloperLink";
import { DataTable, KpiCard, type Column } from "../components/ui";
import { ChartCard } from "../components/ui/ChartCard";
import { getAgentLabel } from "../lib/agents";
import {
  api,
  formatNumber,
  formatRelativeTime,
  type ClientVersionDetailUserRow,
} from "../lib/api";
import { useChartTheme } from "../lib/chartTheme";
import { formatDateTime, useAppSettings, useLocalization } from "../lib/localization";
import { useAnalyticsData } from "../lib/useAnalyticsData";

interface Props extends DeveloperNavigation {
  agentType: string;
  clientVersion: string;
  days: number;
  startDate?: string;
  endDate?: string;
  team: string;
  backLabel: string;
  onBack: () => void;
}

export function ClientVersionDetail({
  agentType,
  clientVersion,
  days,
  startDate,
  endDate,
  team,
  backLabel,
  onBack,
  onSelectUser,
  getUserHref,
}: Props) {
  const chartTheme = useChartTheme();
  const appSettings = useAppSettings();
  const { formatChartDate } = useLocalization();
  const load = useCallback(
    (signal: AbortSignal) => api.clientVersionDetail(agentType, clientVersion, days, team, startDate, endDate, signal),
    [agentType, clientVersion, days, team, startDate, endDate]
  );
  const { data, failed, retry } = useAnalyticsData(load);

  const userColumns = useMemo<Column<ClientVersionDetailUserRow>[]>(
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
        key: "client_surface",
        label: "Surface",
        tooltipKey: "client_surface",
        sortValue: (u) => u.client_surface,
        cellClassName: "uppercase text-slate-600",
        render: (u) => u.client_surface,
      },
      {
        key: "requests",
        label: "Requests",
        tooltipKey: "client_requests",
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
        key: "last_seen_at",
        label: "Last Seen",
        tooltipKey: "client_last_seen",
        align: "right",
        sortValue: (u) => (u.last_seen_at ? new Date(u.last_seen_at).getTime() : 0),
        cellClassName: "tabular-nums text-slate-500",
        render: (u) =>
          u.last_seen_at ? (
            <span title={formatDateTime(u.last_seen_at, appSettings)}>
              {formatRelativeTime(u.last_seen_at)}
            </span>
          ) : (
            "—"
          ),
      },
    ],
    [appSettings, getUserHref, onSelectUser]
  );

  if (failed) {
    return (
      <AnalyticsError retry={retry}>
        {`Could not load client version details for ${getAgentLabel(agentType)} ${clientVersion}.`}
      </AnalyticsError>
    );
  }
  if (!data) {
    return <p role="status" className="p-8 text-sm text-slate-500">Loading client version details…</p>;
  }

  const { summary } = data;
  const providerLabel = getAgentLabel(data.agent_type);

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
          <h1 className="text-xl font-semibold text-slate-900">
            {providerLabel} <span className="font-mono text-indigo-600">v{data.client_version}</span>
          </h1>
          <p className="text-sm text-slate-500">
            Active developers, request volume, latency, and error reliability for this client version ({data.days}d window).
          </p>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Active Developers"
          tooltipKey="client_active_users"
          value={summary.active_users.toLocaleString()}
          subtext={summary.last_seen_at ? `Last seen ${formatRelativeTime(summary.last_seen_at)}` : "No recent activity"}
          accent="indigo"
          icon={<Users className="h-4 w-4" />}
        />
        <KpiCard
          label="API Requests"
          tooltipKey="client_requests"
          value={formatNumber(summary.requests)}
          subtext={`${summary.errors.toLocaleString()} API errors`}
          icon={<Activity className="h-4 w-4" />}
        />
        <KpiCard
          label="Error Rate"
          tooltipKey="rel_error_rate"
          value={`${summary.error_rate_pct}%`}
          subtext={`${summary.rate_limit_errors.toLocaleString()} rate-limit (429/529) errors`}
          accent={summary.error_rate_pct >= 5 ? "amber" : "emerald"}
          icon={<AlertTriangle className="h-4 w-4" />}
        />
        <KpiCard
          label="Avg / P95 Latency"
          tooltipKey="client_detail_duration"
          value={summary.avg_ms > 0 ? `${Math.round(summary.avg_ms).toLocaleString()} ms` : "—"}
          subtext={summary.p95_ms > 0 ? `P95: ${Math.round(summary.p95_ms).toLocaleString()} ms` : "No duration samples"}
          icon={<Clock className="h-4 w-4" />}
        />
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <ChartCard
          title="Daily Active Developers & Requests"
          tooltipKey="client_detail_daily_usage"
          isEmpty={data.daily.length === 0}
          emptyMessage="No usage recorded for this client version in this date range."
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
                  allowDecimals={false}
                />
                <Tooltip
                  contentStyle={chartTheme.tooltipContentStyle}
                  labelStyle={chartTheme.tooltipLabelStyle}
                  itemStyle={chartTheme.tooltipItemStyle}
                  labelFormatter={(label) => formatChartDate(String(label))}
                  cursor={{ fill: chartTheme.cursorFill }}
                />
                <Bar yAxisId="left" dataKey="requests" name="Requests" fill={chartTheme.series.indigo} radius={[4, 4, 0, 0]} />
                <Line yAxisId="right" type="monotone" dataKey="active_users" name="Active Developers" stroke={chartTheme.series.emerald} strokeWidth={2} />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        <ChartCard
          title="Daily Latency (ms) & Error Rate (%)"
          tooltipKey="client_detail_daily_reliability"
          isEmpty={data.daily.length === 0}
          emptyMessage="No reliability metrics recorded for this client version in this date range."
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
                  tickFormatter={(v) => `${v}%`}
                />
                <Tooltip
                  contentStyle={chartTheme.tooltipContentStyle}
                  labelStyle={chartTheme.tooltipLabelStyle}
                  itemStyle={chartTheme.tooltipItemStyle}
                  labelFormatter={(label) => formatChartDate(String(label))}
                />
                <Area yAxisId="left" type="monotone" dataKey="avg_ms" name="Avg Latency (ms)" stroke={chartTheme.series.amber} fill={chartTheme.areaFill.amber} strokeWidth={1.5} />
                <Line yAxisId="right" type="monotone" dataKey="error_rate_pct" name="Error Rate %" stroke={chartTheme.series.rose} strokeWidth={2} />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>
      </div>

      <DataTable
        title="Developers on This Client Version"
        titleTooltipKey="client_detail_by_user"
        rows={data.by_user}
        columns={userColumns}
        rowKey={(u) => u.user_identifier}
        defaultSortKey="requests"
        defaultSortDir="desc"
        searchPlaceholder="Search developers or teams…"
        emptyMessage="No developers recorded on this client version."
        onRowClick={(u) => onSelectUser(u.user_identifier)}
      />
    </div>
  );
}
