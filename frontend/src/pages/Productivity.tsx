import { productivityFindings, productivityHeadline } from "../lib/reportFindings";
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
import { ExporterMetricsTable } from "../components/ExporterMetricsTable";
import { DeliveryOutcomes } from "../components/ImportedReports";
import { DataTable, EmptyState, InsightsPanel, KpiCard, type Column } from "../components/ui";
import { ChartCard } from "../components/ui/ChartCard";
import { useChartTheme } from "../lib/chartTheme";
import { useLocalization } from "../lib/localization";
import { buildPctDelta, buildPpDelta, windowDeltaContext } from "../lib/periodDelta";
import { resolveReportEmptyState } from "../lib/reportStates";
import { formatNumber, formatMoney, type DeepInsightSections, type TeamProductivityRow } from "../lib/api";

function DailyProductivity({ rows, kind }: {
  rows: Array<{ day: string; primary: number; secondary: number }>;
  kind: "code" | "tools";
}) {
  const theme = useChartTheme();
  const { formatChartDate } = useLocalization();
  const code = kind === "code";
  const tick = { fontSize: 11, fill: theme.tickFill };

  return <ChartCard title={code ? "Daily Lines of Code (Added vs. Removed)" : "Daily Tool Activity"}
    tooltipKey={code ? "productivity_daily_chart" : "productivity_tool_activity"} isEmpty={!rows.length}
    exportFilename={code ? "metis-productivity-daily-loc" : "metis-productivity-daily-tools"}
    exportCsv={() => ({
      headers: ["Day", code ? "LOC Added" : "Tool Events", code ? "LOC Removed" : "Successful Tool Events"],
      rows: rows.map((row) => [row.day, row.primary, row.secondary]),
    })}
    emptyMessage={code ? "No lines-of-code telemetry in this date range." : "No tool activity in this date range."}>
    <ResponsiveContainer width="100%" height={224}>
      <AreaChart data={rows}>
        <CartesianGrid strokeDasharray="3 3" stroke={theme.gridStroke} />
        <XAxis dataKey="day" tick={tick} minTickGap={20} stroke={theme.axisStroke}
          tickFormatter={(day: string) => formatChartDate(day)} />
        <YAxis tick={tick} stroke={theme.axisStroke} tickFormatter={formatNumber} />
        <Tooltip contentStyle={theme.tooltipContentStyle} labelStyle={theme.tooltipLabelStyle}
          itemStyle={theme.tooltipItemStyle} labelFormatter={(day) => formatChartDate(day)} />
        <Area type="monotone" dataKey="primary" name={code ? "LOC added" : "Tool events"}
          stroke={code ? theme.series.emerald : theme.series.indigo}
          fill={code ? theme.areaFill.emerald : theme.areaFill.indigo} strokeWidth={2} />
        <Area type="monotone" dataKey="secondary" name={code ? "LOC removed" : "Successful tool events"}
          stroke={code ? theme.series.rose : theme.series.emerald}
          fill={code ? theme.areaFill.rose : theme.areaFill.emerald} strokeWidth={1.5} />
      </AreaChart>
    </ResponsiveContainer>
  </ChartCard>;
}

export function Productivity({
  days = 30,
  productivity,
  session_depth: sess,
  exporter_productivity: exporterMetrics = [],
  delivery_outcomes: delivery = [],
  productivity_insights: productivityInsights,
  canConfigure = true,
  hasActiveFilters = false,
  onClearFilters,
  onOpenSetup,
}: DeepInsightSections["productivity"] & {
  canConfigure?: boolean;
  hasActiveFilters?: boolean;
  onClearFilters?: () => void;
  onOpenSetup?: () => void;
}) {
  const chartTheme = useChartTheme();
  const hasCodeOutput = productivity.summary.loc_added > 0 || productivity.summary.loc_removed > 0;
  const hasDeliveryCounts = productivity.summary.commits > 0 || productivity.summary.prs > 0;
  const importedPullRequests = delivery.reduce((total, row) => total + row.pull_requests, 0);
  const isEmptyReport =
    productivity.summary.tool_events === 0 &&
    !hasCodeOutput &&
    !hasDeliveryCounts &&
    sess.summary.total_sessions === 0 &&
    delivery.length === 0 &&
    exporterMetrics.length === 0;
  const emptyCopy = resolveReportEmptyState("productivity telemetry", hasActiveFilters);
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

  const highlights = productivityFindings({
    session_depth: sess,
    productivity,
    productivity_insights: productivityInsights,
  });
  const headline = productivityHeadline({
    session_depth: sess,
    productivity,
    productivity_insights: productivityInsights,
  });

  const modelObservedSessions = sess.summary.model_observed_sessions ?? 0;
  const multiModelSessions = sess.summary.multi_model_sessions ?? 0;
  const deltaContext = windowDeltaContext(days);
  const prevProd = productivity.previous_summary;
  const prevSess = sess.previous_summary;
  const prevObservedSessions = prevSess?.model_observed_sessions ?? 0;
  const currMultiPct = modelObservedSessions > 0 ? (100 * multiModelSessions) / modelObservedSessions : null;
  const prevMultiPct = prevObservedSessions > 0
    ? (100 * (prevSess?.multi_model_sessions ?? 0)) / prevObservedSessions
    : null;
  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label={hasCodeOutput ? "Net Code Output" : "Observed Tool Activity"}
          value={
            hasCodeOutput
              ? `${productivity.summary.net_loc >= 0 ? "+" : ""}${formatNumber(productivity.summary.net_loc)} LOC`
              : productivity.summary.tool_events > 0 ? formatNumber(productivity.summary.tool_events) : "—"
          }
          delta={hasCodeOutput
            ? buildPctDelta(
                productivity.summary.net_loc,
                prevProd && prevProd.net_loc > 0 ? prevProd.net_loc : null,
                { context: deltaContext, polarity: "up-good", metricLabel: "Net code output" }
              )
            : buildPctDelta(
                productivity.summary.tool_events,
                prevProd?.tool_events,
                { context: deltaContext, polarity: "neutral", metricLabel: "Observed tool activity" }
              )}
          subtext={
            hasCodeOutput
              ? `+${formatNumber(productivity.summary.loc_added)} / -${formatNumber(productivity.summary.loc_removed)}`
              : "Recorded tool executions"
          }
          accent="emerald"
          tooltipKey={hasCodeOutput ? "productivity_net_loc" : "productivity_tool_activity"}
          icon={<Code2 className="h-4 w-4" />}
        />
        {hasDeliveryCounts ? (
          <KpiCard
            label="Reported Commits & PRs"
            value={`${productivity.summary.commits ? productivity.summary.commits.toLocaleString() : "—"} / ${productivity.summary.prs ? productivity.summary.prs.toLocaleString() : "—"}`}
            delta={buildPctDelta(
              productivity.summary.commits + productivity.summary.prs,
              prevProd ? prevProd.commits + prevProd.prs : null,
              { context: deltaContext, polarity: "up-good", metricLabel: "Commits and pull requests" }
            )}
            subtext="Agent-reported commits / pull requests"
            accent="indigo"
            tooltipKey="productivity_commits_prs"
            icon={<GitCommitHorizontal className="h-4 w-4" />}
          />
        ) : importedPullRequests > 0 ? (
          <KpiCard
            label="Imported Pull Requests"
            value={formatNumber(importedPullRequests)}
            subtext="From delivery reports"
            accent="indigo"
            tooltipKey="delivery_pr_count"
          />
        ) : (
          <KpiCard
            label="Recorded Sessions"
            value={formatNumber(sess.summary.total_sessions)}
            delta={buildPctDelta(sess.summary.total_sessions, prevSess?.total_sessions, {
              context: deltaContext,
              polarity: "neutral",
              metricLabel: "Recorded sessions",
            })}
            subtext="Sessions with recorded API requests"
            accent="indigo"
            tooltipKey="productivity_recorded_sessions"
          />
        )}
        <KpiCard
          label="Median Session Depth"
          value={sess.summary.total_sessions > 0 ? `${sess.summary.median_turns} turns` : "—"}
          delta={buildPctDelta(
            sess.summary.total_sessions > 0 ? sess.summary.median_turns : null,
            prevSess && prevSess.total_sessions > 0 ? prevSess.median_turns : null,
            { context: deltaContext, polarity: "neutral", metricLabel: "Median session depth" }
          )}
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
        <KpiCard label="Multi-Model Sessions" tooltipKey="productivity_multi_model_sessions"
          value={modelObservedSessions ? `${(100 * multiModelSessions / modelObservedSessions).toFixed(1)}%` : "—"}
          delta={buildPpDelta(currMultiPct, prevMultiPct, {
            context: deltaContext,
            polarity: "neutral",
            metricLabel: "Multi-model sessions",
          })}
          subtext={modelObservedSessions ? `${multiModelSessions.toLocaleString()} of ${modelObservedSessions.toLocaleString()} sessions with model data` : "No sessions with model data"}
        />
      </div>

      <InsightsPanel
        storageKey="productivity"
        title="Productivity Insights"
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

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
        <DailyProductivity kind="tools" rows={(productivity.tool_activity ?? []).map((row) => ({
          day: row.day, primary: row.tool_events, secondary: row.successful_tools,
        }))} />
        <ChartCard
          title="Session Depth Distribution"
          tooltipKey="session_depth_chart"
          exportFilename="metis-productivity-session-depth"
          exportCsv={() => ({
            headers: ["Session Bucket", "Sessions"],
            rows: sess.buckets.map((b) => [b.bucket, b.sessions]),
          })}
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
                  formatter={(val) => typeof val === "number" ? [val.toLocaleString(), "Sessions"] : val}
                />
                <Bar dataKey="sessions" name="Sessions" fill={chartTheme.series.indigo} radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>
      </div>

      {hasCodeOutput && (
        <DailyProductivity kind="code" rows={productivity.daily.map((row) => ({
          day: row.day, primary: row.loc_added, secondary: row.loc_removed,
        }))} />
      )}

      <ExporterMetricsTable rows={exporterMetrics} kind="productivity" />
      <DeliveryOutcomes rows={delivery} />

      {productivity.by_team.length > 0 ? (
        <DataTable
          title="Productivity by Team"
          titleTooltipKey="productivity_by_team"
          rows={productivity.by_team}
          columns={teamProdColumns}
          rowKey={(r) => r.team_name}
          defaultSortKey="loc_added"
          defaultSortDir="desc"
          searchPlaceholder="Search teams…"
          exportFilename="metis-productivity-by-team.csv"
        />
      ) : (
        <p className="text-xs text-slate-600">
          Line, commit, and pull request counts appear when a supported agent reports them.
        </p>
      )}
    </div>
  );
}
