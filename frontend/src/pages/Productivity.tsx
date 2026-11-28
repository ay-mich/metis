import { useMemo } from "react";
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
import { Code2, GitCommitHorizontal, Layers } from "lucide-react";
import { ChartCard, DataTable, InsightsPanel, KpiCard, type Column } from "../components/ui";
import { useChartTheme } from "../lib/chartTheme";
import { useLocalization } from "../lib/localization";
import { formatNumber, formatMoney, type DeepInsightSections, type InsightCard, type TeamProductivityRow } from "../lib/api";

export function Productivity({ productivity, session_depth: sess }: DeepInsightSections["productivity"]) {
  const chartTheme = useChartTheme();
  const { formatChartDate } = useLocalization();
  const teamProdColumns = useMemo<Column<TeamProductivityRow>[]>(
    () => [
      {
        key: "team_name",
        label: "Team",
        tooltipKey: "prod_team",
        sortValue: (r) => r.team_name,
        cellClassName: "font-medium text-slate-900",
        render: (r) => r.team_name,
      },
      {
        key: "loc_added",
        label: "LOC Added",
        tooltipKey: "prod_loc_added",
        align: "right",
        sortValue: (r) => r.loc_added,
        cellClassName: "tabular-nums text-emerald-700",
        render: (r) => `+${formatNumber(r.loc_added)}`,
      },
      {
        key: "loc_removed",
        label: "LOC Removed",
        tooltipKey: "prod_loc_removed",
        align: "right",
        sortValue: (r) => r.loc_removed,
        cellClassName: "tabular-nums text-rose-600",
        render: (r) => `-${formatNumber(r.loc_removed)}`,
      },
      {
        key: "net_loc",
        label: "Net LOC",
        tooltipKey: "prod_net_loc",
        align: "right",
        sortValue: (r) => r.net_loc,
        cellClassName: "font-medium tabular-nums text-slate-900",
        render: (r) => `${r.net_loc >= 0 ? "+" : ""}${formatNumber(r.net_loc)}`,
      },
      {
        key: "commits",
        label: "Commits",
        tooltipKey: "prod_commits",
        align: "right",
        sortValue: (r) => r.commits,
        cellClassName: "tabular-nums text-slate-700",
        render: (r) => r.commits.toLocaleString(),
      },
      {
        key: "prs",
        label: "PRs",
        tooltipKey: "prod_prs",
        align: "right",
        sortValue: (r) => r.prs,
        cellClassName: "tabular-nums text-indigo-700 font-medium",
        render: (r) => r.prs.toLocaleString(),
      },
    ],
    []
  );

  const highlights: InsightCard[] = [];
  if (sess.summary.total_sessions > 0) {
    highlights.push({
      id: "session_depth",
      kind: "benchmark",
      severity: "info",
      title: "Session depth",
      metric: `${sess.summary.median_turns} turns at the median`,
      detail: `Across ${sess.summary.total_sessions.toLocaleString()} recorded sessions, 90% had ${sess.summary.p90_turns} request turns or fewer. The distribution below shows how much activity comes from shorter sessions.`,
    });
  }
  if (productivity.by_team.length > 0) {
    highlights.push({
      id: "code_change_mix",
      kind: "benchmark",
      severity: "info",
      title: "Reported code changes",
      metric: `${formatNumber(productivity.summary.loc_added + productivity.summary.loc_removed)} lines changed`,
      detail: `Agents reported ${formatNumber(productivity.summary.loc_added)} lines added and ${formatNumber(productivity.summary.loc_removed)} removed. The team breakdown shows where those changes were reported.`,
    });
  }

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <KpiCard
          label="Net Code Output"
          value={
            productivity.summary.loc_added > 0 || productivity.summary.loc_removed > 0
              ? `${productivity.summary.net_loc >= 0 ? "+" : ""}${formatNumber(productivity.summary.net_loc)} LOC`
              : "—"
          }
          subtext={
            productivity.summary.loc_added > 0 || productivity.summary.loc_removed > 0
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
          label="Median Session Depth"
          value={sess.summary.total_sessions > 0 ? `${sess.summary.median_turns} turns` : "—"}
          subtext={
            sess.summary.total_sessions > 0
              ? [
                  `P90: ${sess.summary.p90_turns} turns`,
                  sess.summary.priced_sessions && sess.summary.avg_cost_usd !== null
                    ? `${formatMoney(sess.summary.avg_cost_usd)}/priced session`
                    : undefined,
                ].filter(Boolean).join(" · ")
              : "No sessions recorded"
          }
          tooltipKey="session_depth_median"
          icon={<Layers className="h-4 w-4" />}
        />
      </div>

      <InsightsPanel
        storageKey="productivity"
        title="Productivity Insights"
        headline={highlights.length ? "Recorded code changes and session patterns." : "No code output or session telemetry in this date range."}
        highlights={highlights}
      />

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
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
                  labelFormatter={(label) => formatChartDate(label)}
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
        <ChartCard
          title="Session Depth Distribution"
          tooltipKey="session_depth_chart"
          headerRight={
            <span className="text-[11px] tabular-nums text-slate-500">
              Avg {sess.summary.avg_turns} turns · {sess.summary.avg_duration_min} min
            </span>
          }
          isEmpty={sess.summary.total_sessions === 0}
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
                  formatter={(val: number) => [val.toLocaleString(), "Sessions"]}
                />
                <Bar dataKey="sessions" fill={chartTheme.series.indigo} radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>
      </div>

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
  );
}
