import { useEffect, useMemo, useState } from "react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  Activity,
  Blocks,
  Brain,
  Clock,
  Code2,
  GitCommitHorizontal,
  Layers,
  Sparkles,
  Users,
} from "lucide-react";
import { AlertBanner, ChartCard, DataTable, InfoTooltip, KpiCard, type Column } from "../components/ui";
import { getAgentLabel } from "../lib/agents";
import { useChartTheme } from "../lib/chartTheme";
import { useAppSettings } from "../lib/localization";
import {
  api,
  formatNumber,
  formatUsd,
  type ClientVersionRow,
  type DeepInsightsResponse,
  type LatencyReliabilityRow,
  type McpServerRow,
  type ReasoningModelRow,
  type RightSizingCandidateRow,
  type TeamProductivityRow,
  type ToolHotspotRow,
} from "../lib/api";

interface Props {
  days: number;
  team: string;
  agent: string;
  startDate?: string;
  endDate?: string;
}

const DOW_LABELS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const HOURS = Array.from({ length: 24 }, (_, i) => i);

const COHORT_COLORS: Record<string, { bar: string; badge: string }> = {
  power: { bar: "bg-indigo-600", badge: "bg-indigo-50 text-indigo-700 border-indigo-200" },
  regular: { bar: "bg-emerald-500", badge: "bg-emerald-50 text-emerald-700 border-emerald-200" },
  casual: { bar: "bg-amber-400", badge: "bg-amber-50 text-amber-800 border-amber-200" },
  dormant: { bar: "bg-slate-200", badge: "bg-slate-100 text-slate-600 border-slate-200" },
};

function heatCellClass(requests: number, peak: number): string {
  if (requests <= 0 || peak <= 0) return "metis-heat-0";
  const ratio = requests / peak;
  if (ratio >= 0.75) return "metis-heat-4";
  if (ratio >= 0.5) return "metis-heat-3";
  if (ratio >= 0.25) return "metis-heat-2";
  return "metis-heat-1";
}

export function DeepInsights({ days, team, agent, startDate, endDate }: Props) {
  const chartTheme = useChartTheme();
  const appSettings = useAppSettings();
  const [data, setData] = useState<DeepInsightsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setError(null);
    api
      .deepInsights(days, team, agent, startDate, endDate)
      .then(setData)
      .catch((err) => setError((err as Error).message));
  }, [days, team, agent, startDate, endDate]);

  const mcpColumns = useMemo<Column<McpServerRow>[]>(
    () => [
      {
        key: "server_name",
        label: "MCP Server",
        tooltipKey: "mcp_server_col",
        sortValue: (s) => s.server_name,
        cellClassName: "font-mono font-medium text-slate-900",
        render: (s) => s.server_name,
      },
      {
        key: "calls",
        label: "Calls",
        align: "right",
        sortValue: (s) => s.calls,
        cellClassName: "tabular-nums text-slate-800",
        render: (s) => s.calls.toLocaleString(),
      },
      {
        key: "unique_users",
        label: "Active Users",
        align: "right",
        sortValue: (s) => s.unique_users,
        cellClassName: "tabular-nums text-slate-700",
        render: (s) => s.unique_users.toLocaleString(),
      },
      {
        key: "accept_rate_pct",
        label: "Accept Rate",
        align: "right",
        sortValue: (s) => s.accept_rate_pct ?? -1,
        cellClassName: "tabular-nums text-emerald-700",
        render: (s) => (s.accept_rate_pct !== null ? `${s.accept_rate_pct}%` : "—"),
      },
      {
        key: "success_rate_pct",
        label: "Success Rate",
        align: "right",
        sortValue: (s) => s.success_rate_pct ?? -1,
        cellClassName: "tabular-nums text-slate-700",
        render: (s) => (s.success_rate_pct !== null ? `${s.success_rate_pct}%` : "—"),
      },
      {
        key: "avg_duration_ms",
        label: "Avg Latency",
        align: "right",
        sortValue: (s) => s.avg_duration_ms,
        cellClassName: "tabular-nums text-slate-600",
        render: (s) => `${Math.round(s.avg_duration_ms)} ms`,
      },
    ],
    []
  );

  const teamProdColumns = useMemo<Column<TeamProductivityRow>[]>(
    () => [
      {
        key: "team_name",
        label: "Team",
        sortValue: (r) => r.team_name,
        cellClassName: "font-medium text-slate-900",
        render: (r) => r.team_name,
      },
      {
        key: "loc_added",
        label: "LOC Added",
        align: "right",
        sortValue: (r) => r.loc_added,
        cellClassName: "tabular-nums text-emerald-700",
        render: (r) => `+${formatNumber(r.loc_added)}`,
      },
      {
        key: "loc_removed",
        label: "LOC Removed",
        align: "right",
        sortValue: (r) => r.loc_removed,
        cellClassName: "tabular-nums text-rose-600",
        render: (r) => `-${formatNumber(r.loc_removed)}`,
      },
      {
        key: "net_loc",
        label: "Net LOC",
        align: "right",
        sortValue: (r) => r.net_loc,
        cellClassName: "font-medium tabular-nums text-slate-900",
        render: (r) => `${r.net_loc >= 0 ? "+" : ""}${formatNumber(r.net_loc)}`,
      },
      {
        key: "commits",
        label: "Commits",
        align: "right",
        sortValue: (r) => r.commits,
        cellClassName: "tabular-nums text-slate-700",
        render: (r) => r.commits.toLocaleString(),
      },
      {
        key: "prs",
        label: "PRs",
        align: "right",
        sortValue: (r) => r.prs,
        cellClassName: "tabular-nums text-indigo-700 font-medium",
        render: (r) => r.prs.toLocaleString(),
      },
    ],
    []
  );

  const reasoningColumns = useMemo<Column<ReasoningModelRow>[]>(
    () => [
      {
        key: "model",
        label: "Model",
        sortValue: (r) => r.model,
        cellClassName: "font-mono text-xs font-medium text-slate-900",
        render: (r) => r.model,
      },
      {
        key: "agent_type",
        label: "Provider",
        sortValue: (r) => r.agent_type,
        cellClassName: "text-xs text-slate-600",
        render: (r) => getAgentLabel(r.agent_type),
      },
      {
        key: "reasoning_tokens",
        label: "Reasoning Tokens",
        align: "right",
        sortValue: (r) => r.reasoning_tokens,
        cellClassName: "tabular-nums font-medium text-indigo-700",
        render: (r) => formatNumber(r.reasoning_tokens),
      },
      {
        key: "output_tokens",
        label: "Output Tokens",
        align: "right",
        sortValue: (r) => r.output_tokens,
        cellClassName: "tabular-nums text-slate-700",
        render: (r) => formatNumber(r.output_tokens),
      },
      {
        key: "reasoning_share_pct",
        label: "Thinking Share",
        align: "right",
        sortValue: (r) => r.reasoning_share_pct,
        cellClassName: "tabular-nums text-slate-800",
        render: (r) => `${r.reasoning_share_pct}%`,
      },
    ],
    []
  );

  const rightSizingColumns = useMemo<Column<RightSizingCandidateRow>[]>(
    () => [
      {
        key: "model",
        label: "Frontier Model",
        sortValue: (r) => r.model,
        cellClassName: "font-mono text-xs font-medium text-slate-900",
        render: (r) => r.model,
      },
      {
        key: "agent_type",
        label: "Provider",
        sortValue: (r) => r.agent_type,
        cellClassName: "text-xs text-slate-600",
        render: (r) => getAgentLabel(r.agent_type),
      },
      {
        key: "short_sessions",
        label: "1–2 Turn Sessions",
        align: "right",
        sortValue: (r) => r.short_sessions,
        cellClassName: "tabular-nums text-slate-800",
        render: (r) => `${r.short_sessions.toLocaleString()} / ${r.total_sessions.toLocaleString()}`,
      },
      {
        key: "short_cost_usd",
        label: "Short-Session Spend",
        align: "right",
        sortValue: (r) => r.short_cost_usd,
        cellClassName: "tabular-nums text-slate-700",
        render: (r) => formatUsd(r.short_cost_usd),
      },
      {
        key: "estimated_monthly_savings_usd",
        label: "Est. Monthly Savings",
        align: "right",
        sortValue: (r) => r.estimated_monthly_savings_usd,
        cellClassName: "tabular-nums font-semibold text-emerald-700",
        render: (r) => formatUsd(r.estimated_monthly_savings_usd),
      },
    ],
    []
  );

  const latencyColumns = useMemo<Column<LatencyReliabilityRow>[]>(
    () => [
      {
        key: "model",
        label: "Model",
        sortValue: (r) => r.model,
        cellClassName: "font-mono text-xs font-medium text-slate-900",
        render: (r) => r.model,
      },
      {
        key: "agent_type",
        label: "Provider",
        sortValue: (r) => r.agent_type,
        cellClassName: "text-xs text-slate-600",
        render: (r) => getAgentLabel(r.agent_type),
      },
      {
        key: "requests",
        label: "Requests",
        align: "right",
        sortValue: (r) => r.requests,
        cellClassName: "tabular-nums text-slate-800",
        render: (r) => r.requests.toLocaleString(),
      },
      {
        key: "p50_ms",
        label: "P50",
        align: "right",
        sortValue: (r) => r.p50_ms,
        cellClassName: "tabular-nums text-slate-700",
        render: (r) => (r.p50_ms > 0 ? `${Math.round(r.p50_ms).toLocaleString()} ms` : "—"),
      },
      {
        key: "p95_ms",
        label: "P95",
        align: "right",
        sortValue: (r) => r.p95_ms,
        cellClassName: "tabular-nums font-medium text-slate-900",
        render: (r) => (r.p95_ms > 0 ? `${Math.round(r.p95_ms).toLocaleString()} ms` : "—"),
      },
      {
        key: "p99_ms",
        label: "P99",
        align: "right",
        sortValue: (r) => r.p99_ms,
        cellClassName: "tabular-nums text-slate-600",
        render: (r) => (r.p99_ms > 0 ? `${Math.round(r.p99_ms).toLocaleString()} ms` : "—"),
      },
      {
        key: "rate_limit_errors",
        label: "429 / 529",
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

  const toolHotspotColumns = useMemo<Column<ToolHotspotRow>[]>(
    () => [
      {
        key: "tool_name",
        label: "Tool",
        sortValue: (r) => r.tool_name,
        cellClassName: "font-mono text-xs font-medium text-slate-900",
        render: (r) => r.tool_name,
      },
      {
        key: "calls",
        label: "Calls",
        align: "right",
        sortValue: (r) => r.calls,
        cellClassName: "tabular-nums text-slate-800",
        render: (r) => r.calls.toLocaleString(),
      },
      {
        key: "failure_rate_pct",
        label: "Failure Rate",
        align: "right",
        sortValue: (r) => r.failure_rate_pct,
        cellClassName: "tabular-nums",
        render: (r) => (
          <span className={r.failure_rate_pct >= 10 ? "font-medium text-rose-600" : "text-slate-700"}>
            {r.failure_rate_pct}% ({r.failure_count})
          </span>
        ),
      },
      {
        key: "reject_rate_pct",
        label: "Reject Rate",
        align: "right",
        sortValue: (r) => r.reject_rate_pct,
        cellClassName: "tabular-nums",
        render: (r) => (
          <span className={r.reject_rate_pct >= 20 ? "font-medium text-amber-700" : "text-slate-700"}>
            {r.reject_rate_pct}%
          </span>
        ),
      },
      {
        key: "avg_duration_ms",
        label: "Avg Latency",
        align: "right",
        sortValue: (r) => r.avg_duration_ms,
        cellClassName: "tabular-nums text-slate-600",
        render: (r) => (r.avg_duration_ms > 0 ? `${Math.round(r.avg_duration_ms).toLocaleString()} ms` : "—"),
      },
      {
        key: "p95_duration_ms",
        label: "P95 Latency",
        align: "right",
        sortValue: (r) => r.p95_duration_ms,
        cellClassName: "tabular-nums font-medium text-slate-900",
        render: (r) => (r.p95_duration_ms > 0 ? `${Math.round(r.p95_duration_ms).toLocaleString()} ms` : "—"),
      },
    ],
    []
  );

  const clientVersionColumns = useMemo<Column<ClientVersionRow>[]>(
    () => [
      {
        key: "agent_type",
        label: "Provider",
        sortValue: (r) => r.agent_type,
        cellClassName: "font-medium text-slate-900",
        render: (r) => getAgentLabel(r.agent_type),
      },
      {
        key: "client_version",
        label: "Client Version",
        sortValue: (r) => r.client_version,
        cellClassName: "font-mono text-xs text-slate-800",
        render: (r) => r.client_version,
      },
      {
        key: "client_surface",
        label: "Surface",
        sortValue: (r) => r.client_surface,
        cellClassName: "text-xs uppercase tracking-wide text-slate-500",
        render: (r) => r.client_surface,
      },
      {
        key: "active_users",
        label: "Active Users",
        align: "right",
        sortValue: (r) => r.active_users,
        cellClassName: "tabular-nums font-medium text-slate-900",
        render: (r) => r.active_users.toLocaleString(),
      },
      {
        key: "requests",
        label: "Requests",
        align: "right",
        sortValue: (r) => r.requests,
        cellClassName: "tabular-nums text-slate-700",
        render: (r) => r.requests.toLocaleString(),
      },
      {
        key: "last_seen_at",
        label: "Last Seen",
        align: "right",
        sortValue: (r) => r.last_seen_at ?? "",
        cellClassName: "text-xs tabular-nums text-slate-500",
        render: (r) => (r.last_seen_at ? new Date(r.last_seen_at).toLocaleDateString() : "—"),
      },
    ],
    []
  );

  const heatmapMap = useMemo(() => {
    const map = new Map<string, { requests: number; active_users: number }>();
    for (const c of data?.heatmap.cells ?? []) {
      map.set(`${c.dow}-${c.hour}`, { requests: c.requests, active_users: c.active_users });
    }
    return map;
  }, [data?.heatmap.cells]);

  if (error) {
    return (
      <AlertBanner variant="rose">
        Failed to load deep insights: {error}
      </AlertBanner>
    );
  }

  if (!data) {
    return <div className="p-8 text-sm text-slate-500">Loading deep OTLP insights…</div>;
  }

  const {
    productivity,
    mcp,
    session_depth: sess,
    heatmap,
    cohorts,
    reasoning,
    client_versions: clientVersions,
    latency_reliability: latencyRel,
    right_sizing: rightSizing,
    tool_hotspots: toolHotspots,
  } = data;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold text-slate-900">
          Deep Insights, Productivity &amp; MCP
        </h1>
        <p className="text-sm text-slate-500">
          OTLP-native code output, MCP server adoption, session depth, reasoning token overhead,
          model right-sizing, latency percentiles, tool hotspots, and client version drift.
        </p>
      </div>

      {/* Headline KPIs */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Net Code Output"
          value={
            productivity.summary.loc_added > 0
              ? `${productivity.summary.net_loc >= 0 ? "+" : ""}${formatNumber(productivity.summary.net_loc)} LOC`
              : "—"
          }
          subtext={
            productivity.summary.loc_added > 0
              ? `+${formatNumber(productivity.summary.loc_added)} / -${formatNumber(productivity.summary.loc_removed)}`
              : "Emitted by Claude Code & Gemini CLI"
          }
          accent="emerald"
          tooltipKey="productivity_net_loc"
          icon={<Code2 className="h-4 w-4" />}
        />
        <KpiCard
          label="Commits & PRs"
          value={
            productivity.summary.commits > 0 || productivity.summary.prs > 0
              ? `${productivity.summary.commits.toLocaleString()} / ${productivity.summary.prs.toLocaleString()}`
              : "—"
          }
          subtext={
            productivity.summary.loc_per_commit > 0
              ? `Avg ${productivity.summary.loc_per_commit} LOC / commit`
              : "Commits / Pull Requests"
          }
          accent="indigo"
          tooltipKey="productivity_commits_prs"
          icon={<GitCommitHorizontal className="h-4 w-4" />}
        />
        <KpiCard
          label="MCP Server Share"
          value={`${mcp.summary.mcp_share_pct}%`}
          subtext={`${formatNumber(mcp.summary.total_mcp_calls)} calls across ${mcp.summary.unique_servers} servers`}
          tooltipKey="mcp_share"
          icon={<Blocks className="h-4 w-4" />}
        />
        <KpiCard
          label="Median Session Depth"
          value={sess.summary.total_sessions > 0 ? `${sess.summary.median_turns} turns` : "—"}
          subtext={
            sess.summary.total_sessions > 0
              ? `P90: ${sess.summary.p90_turns} turns · ${formatUsd(sess.summary.avg_cost_usd)}/session`
              : "No sessions recorded"
          }
          tooltipKey="session_depth_median"
          icon={<Layers className="h-4 w-4" />}
        />
      </div>

      {/* Adoption Maturity Cohorts */}
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1.5">
            <Users className="h-4 w-4 text-indigo-600" />
            <h2 className="text-sm font-semibold text-slate-900">Adoption Maturity Cohorts</h2>
            <InfoTooltip tooltipKey="adoption_cohorts" />
          </div>
          <span className="text-xs text-slate-500">
            {cohorts.total_seats.toLocaleString()} total seats in scope
          </span>
        </div>

        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          {cohorts.summary.map((c) => {
            const style = COHORT_COLORS[c.tier] ?? COHORT_COLORS.dormant;
            return (
              <div
                key={c.tier}
                className="rounded-lg border border-slate-200 bg-slate-50/70 p-3.5 text-xs"
              >
                <div className="flex items-center justify-between">
                  <span
                    className={`inline-flex rounded-full border px-2 py-0.5 text-[10px] font-semibold ${style.badge}`}
                  >
                    {c.label}
                  </span>
                  <span className="font-semibold tabular-nums text-slate-900">{c.pct}%</span>
                </div>
                <div className="mt-2 text-lg font-semibold tabular-nums text-slate-900">
                  {c.users.toLocaleString()} seats
                </div>
                <div className="mt-0.5 text-[11px] tabular-nums text-slate-500">
                  {formatNumber(c.total_requests)} reqs · {formatUsd(c.total_cost_usd)}
                </div>
              </div>
            );
          })}
        </div>

        {cohorts.by_team.length > 0 && (
          <div className="space-y-2 pt-1">
            <div className="text-[11px] font-medium text-slate-500">Team Cohort Distribution</div>
            <div className="space-y-2">
              {cohorts.by_team.map((t) => {
                const total = Math.max(1, t.total);
                return (
                  <div key={t.team_name} className="grid grid-cols-12 items-center gap-3 text-xs">
                    <div className="col-span-3 truncate font-medium text-slate-700">
                      {t.team_name}
                    </div>
                    <div className="col-span-7 flex h-3 overflow-hidden rounded-full bg-slate-100">
                      <div
                        className="bg-indigo-600"
                        style={{ width: `${(t.power / total) * 100}%` }}
                        title={`Power: ${t.power}`}
                      />
                      <div
                        className="bg-emerald-500"
                        style={{ width: `${(t.regular / total) * 100}%` }}
                        title={`Regular: ${t.regular}`}
                      />
                      <div
                        className="bg-amber-400"
                        style={{ width: `${(t.casual / total) * 100}%` }}
                        title={`Casual: ${t.casual}`}
                      />
                      <div
                        className="bg-slate-300"
                        style={{ width: `${(t.dormant / total) * 100}%` }}
                        title={`Dormant: ${t.dormant}`}
                      />
                    </div>
                    <div className="col-span-2 text-right text-[11px] tabular-nums text-slate-500">
                      {t.power}P / {t.regular}R / {t.dormant}D
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {/* Session Depth & Activity Cadence Heatmap */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <ChartCard
          title="Session Depth Distribution"
          tooltipKey="session_depth_chart"
          headerRight={
            <span className="text-[11px] tabular-nums text-slate-500">
              Avg {sess.summary.avg_turns} turns · {sess.summary.avg_duration_min} min
            </span>
          }
          isEmpty={sess.buckets.length === 0}
          emptyMessage="No session depth data recorded in this window."
        >
          <div className="h-56">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={sess.buckets}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                <XAxis
                  dataKey="bucket"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                />
                <YAxis
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                />
                <Tooltip
                  contentStyle={chartTheme.tooltipContentStyle}
                  labelStyle={chartTheme.tooltipLabelStyle}
                  itemStyle={chartTheme.tooltipItemStyle}
                  cursor={{ fill: chartTheme.cursorFill }}
                  formatter={(val: number, name: string) =>
                    name === "sessions"
                      ? [val.toLocaleString(), "Sessions"]
                      : [formatUsd(val), "Avg Cost"]
                  }
                />
                <Bar dataKey="sessions" fill={chartTheme.series.indigo} radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        <ChartCard
          title={`Activity Cadence Heatmap (${heatmap.timezone || appSettings.timezone || "UTC"})`}
          tooltipKey="cadence_heatmap"
          icon={<Clock className="h-4 w-4" />}
          headerRight={
            heatmap.peak_dow !== null && heatmap.peak_hour !== null ? (
              <span className="text-[11px] text-slate-500">
                Peak: {DOW_LABELS[heatmap.peak_dow]} {String(heatmap.peak_hour).padStart(2, "0")}:00{" "}
                ({heatmap.peak_requests} reqs)
              </span>
            ) : undefined
          }
        >
          <div className="overflow-x-auto">
            <div className="min-w-[460px] space-y-1">
              <div className="grid grid-cols-[36px_repeat(24,minmax(0,1fr))] gap-1 text-[9px] text-slate-400">
                <div />
                {HOURS.map((h) => (
                  <div key={h} className="text-center tabular-nums">
                    {h % 3 === 0 ? h : ""}
                  </div>
                ))}
              </div>
              {(appSettings.week_starts_on === "monday"
                ? [1, 2, 3, 4, 5, 6, 0]
                : [0, 1, 2, 3, 4, 5, 6]
              ).map((dow) => {
                const dayLabel = DOW_LABELS[dow];
                const tzLabel = heatmap.timezone || appSettings.timezone || "UTC";
                return (
                  <div
                    key={dayLabel}
                    className="grid grid-cols-[36px_repeat(24,minmax(0,1fr))] items-center gap-1"
                  >
                    <div className="text-[10px] font-medium text-slate-500">{dayLabel}</div>
                    {HOURS.map((h) => {
                      const cell = heatmapMap.get(`${dow}-${h}`);
                      const reqs = cell?.requests ?? 0;
                      const users = cell?.active_users ?? 0;
                      return (
                        <div
                          key={h}
                          title={`${dayLabel} ${String(h).padStart(2, "0")}:00 ${tzLabel} — ${reqs} requests, ${users} active users`}
                          className={`h-5 rounded-[3px] transition ${heatCellClass(reqs, heatmap.peak_requests)}`}
                        />
                      );
                    })}
                  </div>
                );
              })}
            </div>
          </div>
        </ChartCard>
      </div>

      {/* Productivity Trend & Team Productivity */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <ChartCard
          title="Daily Lines of Code (Added vs. Removed)"
          tooltipKey="productivity_daily_chart"
          isEmpty={productivity.daily.length === 0}
          emptyMessage="No LOC metrics recorded yet. Claude Code and Gemini CLI emit lines_of_code metrics automatically over OTLP."
        >
          <div className="h-56">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={productivity.daily}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                <XAxis
                  dataKey="day"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(v) => v.slice(5)}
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
                />
                <Area
                  type="monotone"
                  dataKey="loc_added"
                  name="LOC Added"
                  stroke={chartTheme.series.emerald}
                  fill={chartTheme.areaFill.emerald}
                  strokeWidth={2}
                />
                <Area
                  type="monotone"
                  dataKey="loc_removed"
                  name="LOC Removed"
                  stroke={chartTheme.series.rose}
                  fill={chartTheme.areaFill.rose}
                  strokeWidth={1.5}
                />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        <DataTable
          title="Productivity by Team"
          titleTooltipKey="productivity_by_team"
          rows={productivity.by_team}
          columns={teamProdColumns}
          rowKey={(r) => r.team_name}
          defaultSortKey="loc_added"
          defaultSortDir="desc"
          searchPlaceholder="Search teams…"
          emptyMessage="No team productivity metrics recorded in this window."
        />
      </div>

      {/* MCP Server Analytics Table */}
      <DataTable
        title="MCP Server Analytics"
        titleTooltipKey="mcp_server_table"
        rows={mcp.servers}
        columns={mcpColumns}
        rowKey={(s) => s.server_name}
        defaultSortKey="calls"
        defaultSortDir="desc"
        searchPlaceholder="Search MCP servers…"
        emptyMessage="No MCP server tool calls (MCP:* or mcp__*) recorded yet."
      />

      {/* OTLP Fleet Reliability, Reasoning & Optimization KPIs */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Reasoning Token Share"
          value={`${reasoning.summary.reasoning_share_pct}%`}
          subtext={
            reasoning.summary.total_reasoning_tokens > 0
              ? `${formatNumber(reasoning.summary.total_reasoning_tokens)} thinking tokens across ${reasoning.summary.requests_with_reasoning.toLocaleString()} calls`
              : "No reasoning tokens emitted in this window"
          }
          accent="indigo"
          tooltipKey="reasoning_share"
          icon={<Brain className="h-4 w-4" />}
        />
        <KpiCard
          label="Model Right-Sizing Savings"
          value={
            rightSizing.summary.estimated_monthly_savings_usd > 0
              ? `${formatUsd(rightSizing.summary.estimated_monthly_savings_usd)}/mo`
              : "$0.00/mo"
          }
          subtext={
            rightSizing.summary.frontier_short_sessions > 0
              ? `${rightSizing.summary.frontier_short_sessions.toLocaleString()} short frontier sessions (${rightSizing.summary.short_session_pct}%)`
              : "No 1–2 turn frontier sessions detected"
          }
          accent="emerald"
          tooltipKey="right_sizing_savings"
          icon={<Sparkles className="h-4 w-4" />}
        />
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
      </div>

      {/* Reasoning Breakdown & Model Right-Sizing Candidates */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <DataTable
          title="Reasoning / Thinking Token Split"
          titleTooltipKey="reasoning_table"
          rows={reasoning.by_model}
          columns={reasoningColumns}
          rowKey={(r) => `${r.agent_type}:${r.model}`}
          defaultSortKey="reasoning_tokens"
          defaultSortDir="desc"
          searchPlaceholder="Search models…"
          emptyMessage="No model output telemetry recorded in this window."
        />

        <DataTable
          title="Model Right-Sizing Candidates"
          titleTooltipKey="right_sizing_table"
          rows={rightSizing.candidates}
          columns={rightSizingColumns}
          rowKey={(r) => `${r.agent_type}:${r.model}`}
          defaultSortKey="estimated_monthly_savings_usd"
          defaultSortDir="desc"
          searchPlaceholder="Search frontier models…"
          emptyMessage="No short 1–2 turn frontier model sessions found in this window."
        />
      </div>

      {/* Model Latency Percentiles & Rate-Limit Reliability */}
      <DataTable
        title="Model Latency Percentiles (P50 / P95 / P99) & Reliability"
        titleTooltipKey="latency_reliability_table"
        rows={latencyRel.by_model}
        columns={latencyColumns}
        rowKey={(r) => `${r.agent_type}:${r.model}`}
        defaultSortKey="requests"
        defaultSortDir="desc"
        searchPlaceholder="Search models or providers…"
        emptyMessage="No model latency telemetry recorded in this window."
      />

      {/* Tool Hotspots & Client Version Drift */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <DataTable
          title="Tool Latency & Error Hotspots"
          titleTooltipKey="tool_hotspots_table"
          rows={toolHotspots}
          columns={toolHotspotColumns}
          rowKey={(r) => r.tool_name}
          defaultSortKey="failure_rate_pct"
          defaultSortDir="desc"
          searchPlaceholder="Search tools…"
          emptyMessage="No tool execution telemetry recorded in this window."
        />

        <DataTable
          title="Client Version Drift (IT Fleet Hygiene)"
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
    </div>
  );
}
