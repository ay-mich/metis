import { useCallback, useMemo, useState } from "react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Database, Gauge, PiggyBank, Sparkles } from "lucide-react";
import { Button, DataTable, EmptyState, InfoTooltip, InsightsPanel, KpiCard, ReportSkeleton, type Column } from "../components/ui";
import { ChartCard } from "../components/ui/ChartCard";
import { api, formatCacheSavings, formatNumber, formatMoney, type CacheResponse } from "../lib/api";
import { DrilldownLink } from "../components/DrilldownLink";
import { useChartTheme } from "../lib/chartTheme";
import { useAppSettings, useLocalization } from "../lib/localization";
import { buildPctDelta, buildPpDelta, windowDeltaContext } from "../lib/periodDelta";
import { resolveReportEmptyState } from "../lib/reportStates";

import { AnalyticsError } from "../components/AnalyticsError";
import { InsightHeading } from "../components/InsightHeading";
import { InsightBars } from "../components/InsightBars";
import { getTooltip } from "../lib/tooltips";
import { useAnalyticsData } from "../lib/useAnalyticsData";
import { DeveloperLink, type DeveloperNavigation } from "../components/DeveloperLink";

interface Props extends DeveloperNavigation {
  days: number;
  startDate?: string;
  endDate?: string;
  team: string;
  agent: string;
  canConfigure?: boolean;
  hasActiveFilters?: boolean;
  onClearFilters?: () => void;
  onOpenSetup?: () => void;
  onSelectModel?: (modelName: string) => void;
  getModelHref?: (modelName: string) => string;
}

type CacheUserRow = CacheResponse["by_user"][number];
type CacheTeamRow = NonNullable<CacheResponse["by_team"]>[number];
type CacheModelRow = NonNullable<CacheResponse["by_model"]>[number];
type CachePhaseRow = NonNullable<CacheResponse["session_phases"]>[number];

const cachePhaseColumns: Column<CachePhaseRow>[] = [
  { key: "phase", label: "Session phase", tooltipKey: "cache_session_phase", sortValue: (r) => r.phase,
    render: (r) => r.phase === "first" ? "First observed request" : "Later requests" },
  { key: "requests", label: "Requests", tooltipKey: "cache_phase_requests", align: "right",
    sortValue: (r) => r.requests, render: (r) => r.requests.toLocaleString() },
  { key: "rate", label: "Cache read share", tooltipKey: "cache_hit_ratio", align: "right",
    cellClassName: "tabular-nums",
    sortValue: (r) => (r.prompt_tokens > 0 ? r.cache_reads / r.prompt_tokens : null),
    render: (r) => (r.prompt_tokens > 0 ? `${((100 * r.cache_reads) / r.prompt_tokens).toFixed(1)}%` : "—") },
];

export function CacheEfficiency({
  days,
  startDate,
  endDate,
  team,
  agent,
  canConfigure = true,
  hasActiveFilters = false,
  onClearFilters,
  onOpenSetup,
  onSelectUser,
  getUserHref,
  onSelectModel,
  getModelHref,
}: Props) {
  const chartTheme = useChartTheme();
  const appSettings = useAppSettings();
  const { formatChartDate } = useLocalization();
  const load = useCallback(
    (signal: AbortSignal) => api.cache(days, team, agent, startDate, endDate, signal),
    [days, team, agent, startDate, endDate]
  );
  const { data, failed, retry } = useAnalyticsData(load);

  const [fullCacheScale, setFullCacheScale] = useState(false);
  const [comparePrevious, setComparePrevious] = useState(false);
  const orgHitRatio = data?.summary.cache_hit_ratio_pct ?? 0;
  const targetHitPct = appSettings.cache_hit_target_pct || data?.insights?.metrics.target_hit_ratio_pct || 70;

  const columns = useMemo<Column<CacheUserRow>[]>(
    () => [
      {
        key: "developer",
        label: "Developer",
        sortValue: (u) => u.display_name || u.user_identifier,
        searchValue: (u) => `${u.display_name} ${u.user_identifier}`,
        tooltipKey: "developer_profile_link",
        render: (u) => (
          <DeveloperLink developer={u} getUserHref={getUserHref} onSelectUser={onSelectUser} />
        ),
      },
      {
        key: "team",
        label: "Team",
        sortValue: (u) => u.team_name,
        cellClassName: "text-slate-600",
        render: (u) => u.team_name,
      },
      {
        key: "hit_ratio",
        label: "Hit Ratio",
        tooltipKey: "cache_hit_ratio",
        align: "right",
        sortValue: (u) => u.cache_hit_ratio_pct,
        searchValue: (u) => `${u.cache_hit_ratio_pct}%`,
        render: (u) => (
          <span
            className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium tabular-nums ${
              u.cache_hit_ratio_pct < 50
                ? "bg-amber-50 text-amber-700"
                : "bg-emerald-50 text-emerald-700"
            }`}
          >
            {u.cache_hit_ratio_pct}%
          </span>
        ),
      },
      {
        key: "vs_org_avg",
        label: "vs. Org Avg",
        tooltipKey: "cache_vs_org_avg",
        align: "right",
        sortValue: (u) => u.cache_hit_ratio_pct - orgHitRatio,
        cellClassName: "tabular-nums",
        render: (u) => {
          const diff = u.cache_hit_ratio_pct - orgHitRatio;
          const sign = diff > 0 ? "+" : "";
          return (
            <span className={diff <= -15 ? "font-medium text-amber-700" : diff >= 5 ? "text-emerald-700" : "text-slate-600"}>
              {sign}
              {diff.toFixed(1)}pp
            </span>
          );
        },
      },
      {
        key: "cache_read",
        label: "Cache Read",
        tooltipKey: "cache_read_tokens",
        align: "right",
        sortValue: (u) => u.cache_read_tokens,
        searchValue: (u) => formatNumber(u.cache_read_tokens),
        cellClassName: "tabular-nums text-slate-700",
        render: (u) => formatNumber(u.cache_read_tokens),
      },
      {
        key: "saved",
        label: "Est. Saved",
        tooltipKey: "cache_savings_usd",
        align: "right",
        sortValue: (u) =>
          u.priced_cache_reads === 0 && u.cache_read_tokens > 0 ? null : u.estimated_savings_usd,
        searchValue: (u) => formatCacheSavings(u.estimated_savings_usd, u.cache_read_tokens, u.priced_cache_reads),
        cellClassName: "tabular-nums",
        render: (u) => {
          const text = formatCacheSavings(u.estimated_savings_usd, u.cache_read_tokens, u.priced_cache_reads);
          return (
            <span className={text === "Unavailable" ? "font-normal text-slate-400" : "font-medium text-emerald-700"}>
              {text}
            </span>
          );
        },
      },
      {
        key: "est_upside",
        label: "Est. Upside",
        tooltipKey: "cache_est_upside",
        align: "right",
        sortValue: (u) => u.cache_upside_usd,
        cellClassName: "tabular-nums",
        render: (u) => {
          if (u.cache_upside_usd == null) return <span className="text-slate-400">Unavailable</span>;
          return u.cache_upside_usd > 0
            ? <span className="font-medium text-indigo-700">+{formatMoney(u.cache_upside_usd)}</span>
            : <span className="text-slate-400">—</span>;
        },
      },
    ],
    [getUserHref, onSelectUser, orgHitRatio]
  );

  const teamColumns = useMemo<Column<CacheTeamRow>[]>(
    () => [
      {
        key: "team",
        label: "Team",
        sortValue: (t) => t.team_name,
        cellClassName: "font-medium text-slate-900",
        render: (t) => t.team_name,
      },
      {
        key: "developers",
        label: "Active Developers",
        tooltipKey: "cache_team_developers",
        align: "right",
        sortValue: (t) => t.active_users,
        cellClassName: "tabular-nums text-slate-700",
        render: (t) => t.active_users.toLocaleString(),
      },
      {
        key: "hit_ratio",
        label: "Hit Ratio",
        tooltipKey: "cache_hit_ratio",
        align: "right",
        sortValue: (t) => t.cache_hit_ratio_pct,
        searchValue: (t) => `${t.cache_hit_ratio_pct}%`,
        render: (t) => (
          <span
            className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium tabular-nums ${
              t.cache_hit_ratio_pct < 50 ? "bg-amber-50 text-amber-700" : "bg-emerald-50 text-emerald-700"
            }`}
          >
            {t.cache_hit_ratio_pct}%
          </span>
        ),
      },
      {
        key: "cache_read",
        label: "Cache Read",
        tooltipKey: "cache_read_tokens",
        align: "right",
        sortValue: (t) => t.cache_read_tokens,
        searchValue: (t) => formatNumber(t.cache_read_tokens),
        cellClassName: "tabular-nums text-slate-700",
        render: (t) => formatNumber(t.cache_read_tokens),
      },
      {
        key: "saved",
        label: "Est. Saved",
        tooltipKey: "cache_savings_usd",
        align: "right",
        sortValue: (t) =>
          t.priced_cache_reads === 0 && t.cache_read_tokens > 0 ? null : t.estimated_savings_usd,
        searchValue: (t) => formatCacheSavings(t.estimated_savings_usd, t.cache_read_tokens, t.priced_cache_reads),
        cellClassName: "tabular-nums",
        render: (t) => {
          const text = formatCacheSavings(t.estimated_savings_usd, t.cache_read_tokens, t.priced_cache_reads);
          return (
            <span className={text === "Unavailable" ? "font-normal text-slate-400" : "font-medium text-emerald-700"}>
              {text}
            </span>
          );
        },
      },
      {
        key: "est_upside",
        label: "Est. Upside",
        tooltipKey: "cache_est_upside",
        align: "right",
        sortValue: (t) => t.cache_upside_usd,
        cellClassName: "tabular-nums",
        render: (t) => {
          if (t.cache_upside_usd == null) return <span className="text-slate-400">Unavailable</span>;
          return t.cache_upside_usd > 0
            ? <span className="font-medium text-indigo-700">+{formatMoney(t.cache_upside_usd)}</span>
            : <span className="text-slate-400">—</span>;
        },
      },
    ],
    []
  );

  const modelColumns = useMemo<Column<CacheModelRow>[]>(
    () => [
      {
        key: "model",
        label: "Model",
        sortValue: (m) => m.model,
        cellClassName: "font-mono text-xs font-medium text-slate-900",
        render: (m) =>
          onSelectModel && getModelHref ? (
            <DrilldownLink href={getModelHref(m.model)} onNavigate={() => onSelectModel(m.model)}>
              {m.model}
            </DrilldownLink>
          ) : (
            m.model
          ),
      },
      {
        key: "developers",
        label: "Active Developers",
        tooltipKey: "cache_model_developers",
        align: "right",
        sortValue: (m) => m.active_users,
        cellClassName: "tabular-nums text-slate-700",
        render: (m) => m.active_users.toLocaleString(),
      },
      {
        key: "hit_ratio",
        label: "Hit Ratio",
        tooltipKey: "cache_hit_ratio",
        align: "right",
        sortValue: (m) => m.cache_hit_ratio_pct,
        searchValue: (m) => `${m.cache_hit_ratio_pct}%`,
        render: (m) => (
          <span
            className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium tabular-nums ${
              m.cache_hit_ratio_pct < 50 ? "bg-amber-50 text-amber-700" : "bg-emerald-50 text-emerald-700"
            }`}
          >
            {m.cache_hit_ratio_pct}%
          </span>
        ),
      },
      {
        key: "cache_read",
        label: "Cache Read",
        tooltipKey: "cache_read_tokens",
        align: "right",
        sortValue: (m) => m.cache_read_tokens,
        searchValue: (m) => formatNumber(m.cache_read_tokens),
        cellClassName: "tabular-nums text-slate-700",
        render: (m) => formatNumber(m.cache_read_tokens),
      },
      {
        key: "saved",
        label: "Est. Saved",
        tooltipKey: "cache_savings_usd",
        align: "right",
        sortValue: (m) =>
          m.priced_cache_reads === 0 && m.cache_read_tokens > 0 ? null : m.estimated_savings_usd,
        searchValue: (m) => formatCacheSavings(m.estimated_savings_usd, m.cache_read_tokens, m.priced_cache_reads),
        cellClassName: "tabular-nums",
        render: (m) => {
          const text = formatCacheSavings(m.estimated_savings_usd, m.cache_read_tokens, m.priced_cache_reads);
          return (
            <span className={text === "Unavailable" ? "font-normal text-slate-400" : "font-medium text-emerald-700"}>
              {text}
            </span>
          );
        },
      },
      {
        key: "est_upside",
        label: "Est. Upside",
        tooltipKey: "cache_est_upside",
        align: "right",
        sortValue: (m) => m.cache_upside_usd,
        cellClassName: "tabular-nums",
        render: (m) => {
          if (m.cache_upside_usd == null) return <span className="text-slate-400">Unavailable</span>;
          return m.cache_upside_usd > 0
            ? <span className="font-medium text-indigo-700">+{formatMoney(m.cache_upside_usd)}</span>
            : <span className="text-slate-400">—</span>;
        },
      },
    ],
    [getModelHref, onSelectModel]
  );

  const dailySeries = useMemo(() => {
    if (!data) return [];
    const anomSet = new Set((data.insights?.anomalies ?? []).map((a) => a.day));
    const prevMap = new Map(
      (data.previous_daily ?? []).map((d) => [d.aligned_day ?? d.day, d])
    );
    const currMap = new Map(data.daily.map((d) => [d.day, d]));
    const daysList = comparePrevious
      ? Array.from(new Set([...currMap.keys(), ...prevMap.keys()])).sort()
      : data.daily.map((d) => d.day);
    return daysList.map((day) => {
      const curr = currMap.get(day);
      const prev = prevMap.get(day);
      const hitRatio = curr ? curr.cache_hit_ratio_pct : null;
      return {
        day,
        cache_hit_ratio_pct: hitRatio,
        cache_read_tokens: curr ? curr.cache_read_tokens : 0,
        prev_cache_hit_ratio_pct: comparePrevious ? (prev ? prev.cache_hit_ratio_pct : null) : null,
        anomaly_hit_ratio: curr && anomSet.has(day) ? curr.cache_hit_ratio_pct : null,
      };
    });
  }, [data, comparePrevious]);
  const lowestRatio = dailySeries.reduce((min, day) => {
    let next = min;
    if (day.cache_hit_ratio_pct !== null) next = Math.min(next, day.cache_hit_ratio_pct);
    if (comparePrevious && day.prev_cache_hit_ratio_pct !== null) {
      next = Math.min(next, day.prev_cache_hit_ratio_pct);
    }
    return next;
  }, 100);
  const canFocusScale = dailySeries.length > 0 && lowestRatio >= 85;
  const hitRatioFloor = canFocusScale && !fullCacheScale ? Math.min(95, Math.floor(lowestRatio) - 1) : 0;
  const targetInView = targetHitPct >= hitRatioFloor;

  if (!data) {
    return (
      <div className="space-y-6">
        <InsightHeading page="cache" />
        {failed ? (
          <AnalyticsError retry={retry}>Could not load cache metrics.</AnalyticsError>
        ) : (
          <ReportSkeleton label="Loading cache metrics…" kpiCount={5} charts={1} showTable />
        )}
      </div>
    );
  }

  const { summary, previous_summary: prevSummary } = data;
  const windowDays = data.days ?? days;
  const deltaContext = windowDeltaContext(windowDays);
  const hasPromptTokens =
    summary.cache_read_tokens + summary.cache_creation_tokens + summary.uncached_input_tokens > 0;
  const currSavingsPriced =
    summary.cache_read_tokens > 0 && (summary.priced_cache_reads ?? summary.cache_read_tokens) > 0;
  const prevSavingsPriced =
    prevSummary != null &&
    prevSummary.cache_read_tokens > 0 &&
    (prevSummary.priced_cache_reads ?? prevSummary.cache_read_tokens) > 0;
  const isEmptyReport =
    !hasPromptTokens &&
    data.by_user.length === 0 &&
    (data.by_team ?? []).length === 0 &&
    (data.by_model ?? []).length === 0;
  const cacheEmptyCopy = resolveReportEmptyState("prompt cache telemetry", hasActiveFilters);

  return (
    <div className="space-y-6">
      <InsightHeading
        page="cache"
      />

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
        <KpiCard
          label="Org Cache Hit Ratio"
          tooltipKey="cache_hit_ratio"
          value={hasPromptTokens ? `${summary.cache_hit_ratio_pct}%` : "—"}
          delta={buildPpDelta(
            hasPromptTokens ? summary.cache_hit_ratio_pct : null,
            prevSummary?.cache_hit_ratio_pct,
            { context: deltaContext, polarity: "up-good", metricLabel: "Cache hit ratio" }
          )}
          subtext="cache_read / all prompt tokens"
          accent={summary.cache_hit_ratio_pct >= targetHitPct ? "emerald" : "amber"}
          icon={<Gauge className="h-4 w-4" />}
        />
        <KpiCard
          label="Estimated Cache Savings"
          tooltipKey="cache_savings_usd"
          value={formatCacheSavings(summary.estimated_savings_usd, summary.cache_read_tokens, summary.priced_cache_reads)}
          delta={buildPctDelta(
            currSavingsPriced ? summary.estimated_savings_usd : null,
            prevSavingsPriced ? prevSummary?.estimated_savings_usd : null,
            { context: deltaContext, polarity: "up-good", metricLabel: "Estimated cache savings" }
          )}
          subtext={summary.priced_cache_reads !== undefined && summary.priced_cache_reads < summary.cache_read_tokens
            ? `${formatNumber(summary.cache_read_tokens - summary.priced_cache_reads)} read tokens unpriced`
            : "Compared with uncached input rates"}
          accent="emerald"
          icon={<PiggyBank className="h-4 w-4" />}
        />
        <KpiCard
          label="Net Cache Savings"
          tooltipKey="cache_net_savings"
          value={summary.net_cache_savings_usd == null ? "Unavailable" : formatMoney(summary.net_cache_savings_usd)}
          delta={buildPctDelta(summary.net_cache_savings_usd, prevSummary?.net_cache_savings_usd, {
            context: deltaContext,
            polarity: "up-good",
            metricLabel: "Net cache savings",
          })}
          subtext="After incremental cache-write cost"
          accent={summary.net_cache_savings_usd != null && summary.net_cache_savings_usd < 0 ? "amber" : "default"}
        />
        <KpiCard
          label="Cache Read Tokens"
          tooltipKey="cache_read_tokens"
          value={formatNumber(summary.cache_read_tokens)}
          delta={buildPctDelta(summary.cache_read_tokens, prevSummary?.cache_read_tokens, {
            context: deltaContext,
            polarity: "up-good",
            metricLabel: "Cache read tokens",
          })}
          subtext="Observed cached input"
          icon={<Sparkles className="h-4 w-4" />}
        />
        <KpiCard
          label="Uncached Input Tokens"
          tooltipKey="uncached_input_tokens"
          value={formatNumber(summary.uncached_input_tokens)}
          delta={buildPctDelta(summary.uncached_input_tokens, prevSummary?.uncached_input_tokens, {
            context: deltaContext,
            polarity: "neutral",
            metricLabel: "Uncached input tokens",
          })}
          subtext={`Cache writes: ${formatNumber(summary.cache_creation_tokens)}`}
          icon={<Database className="h-4 w-4" />}
        />
      </div>

      {data.insights && (
        <InsightsPanel
          storageKey="cache"
          title="Cache Insights"
          headline={data.insights.headline}
          highlights={data.insights.highlights}
        />
      )}

      {isEmptyReport && (
        <EmptyState
          title={cacheEmptyCopy.title}
          description={cacheEmptyCopy.description}
          hasActiveFilters={hasActiveFilters}
          onClearFilters={onClearFilters}
          onOpenSetup={onOpenSetup}
          canConfigure={canConfigure}
        />
      )}

      <ChartCard
        title={`Daily Cache Hit Ratio (%) vs. ${targetHitPct}% Target`}
        tooltipKey="daily_cache_hit_ratio"
        exportFilename="metis-cache-daily-hit-ratio"
        exportCsv={() => ({
          headers: [
            "Day",
            "Cache Hit Ratio (%)",
            ...(comparePrevious ? ["Previous Period Hit Ratio (%)"] : []),
            "Cache Read Tokens",
            "Anomaly",
          ],
          rows: dailySeries.map((d) => [
            d.day,
            d.cache_hit_ratio_pct,
            ...(comparePrevious ? [d.prev_cache_hit_ratio_pct] : []),
            d.cache_read_tokens,
            d.anomaly_hit_ratio !== null ? "Yes" : "No",
          ]),
        })}
        subtitle={hitRatioFloor > 0
          ? `Focused scale ${hitRatioFloor}–100%.${targetInView ? "" : ` The ${targetHitPct}% target is below this range.`}`
          : undefined}
        headerRight={(
          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex items-center gap-1">
              <Button
                type="button"
                variant="secondary"
                aria-pressed={comparePrevious}
                title={getTooltip("compare_previous_period").text}
                onClick={() => setComparePrevious((prev) => !prev)}
              >
                Compare previous period
              </Button>
              <InfoTooltip tooltipKey="compare_previous_period" />
            </div>
            {canFocusScale && (
              <Button type="button" variant="secondary" aria-pressed={fullCacheScale}
                title={getTooltip("cache_ratio_scale").text} onClick={() => setFullCacheScale((full) => !full)}>
                Full scale
              </Button>
            )}
          </div>
        )}
        isEmpty={dailySeries.length === 0}
        emptyMessage="No prompt cache telemetry in the selected period."
      >
        <div className="h-64">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={dailySeries}>
              <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
              <XAxis
                dataKey="day"
                tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                stroke={chartTheme.axisStroke}
                tickFormatter={(v) => formatChartDate(v)}
              />
              <YAxis
                domain={[hitRatioFloor, 100]}
                scale="linear"
                allowDataOverflow
                tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                stroke={chartTheme.axisStroke}
                tickFormatter={(v) => `${v}%`}
              />
              <Tooltip
                contentStyle={chartTheme.tooltipContentStyle}
                labelStyle={chartTheme.tooltipLabelStyle}
                itemStyle={chartTheme.tooltipItemStyle}
                labelFormatter={(label) => formatChartDate(label)}
                formatter={(val) => typeof val === "number" ? `${val.toFixed(1)}%` : val}
              />
              {targetInView && <ReferenceLine
                y={targetHitPct}
                stroke={chartTheme.series.emerald}
                strokeDasharray="4 4"
                label={{
                  value: `${targetHitPct}% target`,
                  position: "insideTopRight",
                  fontSize: 10,
                  fill: chartTheme.series.emerald,
                }}
              />}
              <Line
                type="monotone"
                dataKey="cache_hit_ratio_pct"
                name="Cache hit ratio"
                stroke={chartTheme.series.emerald}
                strokeWidth={2}
                dot={{ r: 3 }}
                connectNulls={false}
              />
              {comparePrevious && (
                <Line
                  type="monotone"
                  dataKey="prev_cache_hit_ratio_pct"
                  name="Previous period"
                  stroke={chartTheme.series.slate}
                  strokeDasharray="4 4"
                  strokeWidth={2}
                  dot={false}
                  connectNulls
                />
              )}
              {dailySeries.some((day) => day.anomaly_hit_ratio !== null) && <Line
                type="monotone"
                dataKey="anomaly_hit_ratio"
                name="Cache drop anomaly"
                stroke="transparent"
                dot={{ r: 5, fill: chartTheme.series.amber, stroke: "#b45309", strokeWidth: 2 }}
                connectNulls={false}
              />}
            </LineChart>
          </ResponsiveContainer>
        </div>
      </ChartCard>

      <div id="cache-session-phases" className="scroll-mt-6 grid gap-4 xl:grid-cols-2">
        <InsightBars title="Cache Reads by Session Phase" tooltipKey="cache_phase_chart" unit="%"
          exportFilename="metis-cache-session-phases-chart"
          exportCsv={() => ({
            headers: ["Session Phase", "Cache Read Share (%)"],
            rows: (data.session_phases ?? [])
              .filter((row) => row.prompt_tokens > 0)
              .map((row) => [
                row.phase === "first" ? "First request" : "Later requests",
                Number(((100 * row.cache_reads) / row.prompt_tokens).toFixed(2)),
              ]),
          })}
          emptyMessage="No session-linked requests with token usage in this date range."
          rows={(data.session_phases ?? []).filter((row) => row.prompt_tokens > 0).map((row) => ({
            label: row.phase === "first" ? "First request" : "Later requests",
            share: 100 * row.cache_reads / row.prompt_tokens,
          }))}
          series={[{ key: "share", label: "Cache read share", color: "indigo" }]} />
        <DataTable title="Cache by Session Phase" titleTooltipKey="cache_session_phase" rows={data.session_phases ?? []}
          columns={cachePhaseColumns} rowKey={(r) => r.phase} defaultSortKey="phase"
          exportFilename="metis-cache-session-phases.csv"
          exportRows={(rows) => ({
            headers: ["Session Phase", "Requests", "Cache Read Share (%)"],
            rows: rows.map((r) => [
              r.phase === "first" ? "First observed request" : "Later requests",
              r.requests,
              r.prompt_tokens > 0 ? Number(((100 * r.cache_reads) / r.prompt_tokens).toFixed(2)) : null,
            ]),
          })}
          emptyMessage="No session-linked requests with token usage in this date range." />
      </div>

      {data.insights && (
        <section id="cache-opportunities" tabIndex={-1} aria-label="Savings opportunities" className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <KpiCard
            label="Potential Additional Savings"
            value={data.insights.metrics.potential_extra_savings_available
              ? formatMoney(data.insights.metrics.potential_extra_savings_usd) : "Unavailable"}
            subtext={`At the ${targetHitPct}% cache hit target`}
            accent="emerald"
            tooltipKey="cache_savings_upside"
          />
          <KpiCard
            label="Listed Developers Below 50% Cache Hits"
            value={data.insights.metrics.low_cache_user_count.toLocaleString()}
            tooltipKey="cache_below_target"
          />
          <KpiCard
            label={data.insights.metrics.reuse_mode === "implicit" ? "Prompt Cache Coverage" : "Cache Reuse"}
            value={summary.cache_creation_tokens > 0 ? `${data.insights.metrics.reuse_multiplier}×`
              : summary.cache_read_tokens > 0 ? `${summary.cache_hit_ratio_pct}%` : "—"}
            tooltipKey="cache_reuse_multiplier"
          />
        </section>
      )}

      <div id="cache-team-model" className="scroll-mt-6 grid gap-4 xl:grid-cols-2">
        <InsightBars
          title="Cache Hit Ratio by Team"
          tooltipKey="cache_by_team"
          unit="%"
          minHeight={200}
          exportFilename="metis-cache-by-team-chart"
          exportCsv={() => ({
            headers: ["Team", "Cache Hit Ratio (%)", "Cache Read Tokens"],
            rows: (data.by_team ?? []).map((t) => [t.team_name, t.cache_hit_ratio_pct, t.cache_read_tokens]),
          })}
          emptyMessage="No team cache records in this date range."
          rows={(data.by_team ?? []).map((t) => ({
            label: t.team_name,
            detail: `${t.active_users.toLocaleString()} devs · ${formatNumber(t.cache_read_tokens)} reads`,
            ratio: t.cache_hit_ratio_pct,
          }))}
          series={[{ key: "ratio", label: "Cache hit ratio", color: "emerald" }]}
        />
        <InsightBars
          title="Cache Hit Ratio by Model"
          tooltipKey="cache_by_model"
          unit="%"
          categoryWidth={156}
          minHeight={200}
          exportFilename="metis-cache-by-model-chart"
          exportCsv={() => ({
            headers: ["Model", "Cache Hit Ratio (%)", "Cache Read Tokens"],
            rows: (data.by_model ?? []).map((m) => [m.model, m.cache_hit_ratio_pct, m.cache_read_tokens]),
          })}
          emptyMessage="No model cache records in this date range."
          rows={(data.by_model ?? []).map((m) => ({
            label: m.model,
            detail: `${m.active_users.toLocaleString()} devs · ${formatNumber(m.cache_read_tokens)} reads`,
            ratio: m.cache_hit_ratio_pct,
          }))}
          series={[{ key: "ratio", label: "Cache hit ratio", color: "indigoSoft" }]}
        />
      </div>

      <DataTable
        title="Cache Efficiency by Team"
        titleTooltipKey="cache_by_team"
        rows={data.by_team ?? []}
        columns={teamColumns}
        rowKey={(t) => t.team_name}
        defaultSortKey="cache_read"
        defaultSortDir="desc"
        searchPlaceholder="Search teams…"
        emptyMessage="No team cache efficiency records yet."
        exportFilename="metis-cache-by-team.csv"
        exportRows={(rows) => ({
          headers: ["Team", "Active Developers", "Hit Ratio (%)", "Cache Read Tokens", "Est. Saved (USD)", "Est. Upside (USD)"],
          rows: rows.map((t) => [
            t.team_name,
            t.active_users,
            t.cache_hit_ratio_pct,
            t.cache_read_tokens,
            t.priced_cache_reads === 0 && t.cache_read_tokens > 0 ? null : t.estimated_savings_usd,
            t.cache_upside_usd,
          ]),
        })}
      />

      <DataTable
        title="Cache Efficiency by Model"
        titleTooltipKey="cache_by_model"
        rows={data.by_model ?? []}
        columns={modelColumns}
        rowKey={(m) => m.model}
        defaultSortKey="cache_read"
        defaultSortDir="desc"
        searchPlaceholder="Search models…"
        emptyMessage="No model cache efficiency records yet."
        onRowClick={onSelectModel ? (m) => onSelectModel(m.model) : undefined}
        exportFilename="metis-cache-by-model.csv"
        exportRows={(rows) => ({
          headers: ["Model", "Active Developers", "Hit Ratio (%)", "Cache Read Tokens", "Est. Saved (USD)", "Est. Upside (USD)"],
          rows: rows.map((m) => [
            m.model,
            m.active_users,
            m.cache_hit_ratio_pct,
            m.cache_read_tokens,
            m.priced_cache_reads === 0 && m.cache_read_tokens > 0 ? null : m.estimated_savings_usd,
            m.cache_upside_usd,
          ]),
        })}
      />

      <section id="developer-cache" tabIndex={-1} aria-label="Developer cache usage">
        <DataTable
          title="Per-User Cache Efficiency"
          titleTooltipKey="per_user_cache_efficiency"
          rows={data.by_user}
          columns={columns}
          rowKey={(u) => u.user_identifier}
          defaultSortKey="hit_ratio"
          defaultSortDir="asc"
          searchPlaceholder="Search users or teams…"
          emptyMessage="No cache efficiency records yet."
          onRowClick={(u) => onSelectUser(u.user_identifier)}
          exportFilename="metis-cache-by-developer.csv"
          exportRows={(rows) => ({
            headers: [
              "Developer",
              "User ID",
              "Team",
              "Hit Ratio (%)",
              "vs. Org Avg (pp)",
              "Cache Read Tokens",
              "Est. Saved (USD)",
              "Est. Upside (USD)",
            ],
            rows: rows.map((u) => [
              u.display_name || u.user_identifier,
              u.user_identifier,
              u.team_name,
              u.cache_hit_ratio_pct,
              Number((u.cache_hit_ratio_pct - orgHitRatio).toFixed(1)),
              u.cache_read_tokens,
              u.priced_cache_reads === 0 && u.cache_read_tokens > 0 ? null : u.estimated_savings_usd,
              u.cache_upside_usd,
            ]),
          })}
        />
      </section>
    </div>
  );
}
