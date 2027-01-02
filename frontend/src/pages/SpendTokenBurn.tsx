import { useCallback, useMemo, useState } from "react";
import { DrilldownLink } from "../components/DrilldownLink";
import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Cpu, DollarSign, Layers, Zap } from "lucide-react";
import { Button, DataTable, EmptyState, InfoTooltip, InsightsPanel, KpiCard, ReportSkeleton, type Column } from "../components/ui";
import { ChartCard } from "../components/ui/ChartCard";
import { api, formatCostCoverage, formatKnownCost, formatNumber, formatMoney, knownCost, type SpendResponse } from "../lib/api";
import { getAgentLabel } from "../lib/agents";
import { formatMoneyAxis } from "../lib/money";
import { useLocalization } from "../lib/localization";
import { buildPctDelta, windowDeltaContext } from "../lib/periodDelta";
import { resolveReportEmptyState } from "../lib/reportStates";
import { getTooltip } from "../lib/tooltips";
import { useChartTheme } from "../lib/chartTheme";

import { DeveloperBulkEdit } from "../components/DeveloperBulkEdit";
import { useBulkDeveloperSelection } from "../lib/useBulkDeveloperSelection";
import { AnalyticsError } from "../components/AnalyticsError";
import { InsightHeading } from "../components/InsightHeading";
import { InsightBars } from "../components/InsightBars";
import { useAnalyticsData } from "../lib/useAnalyticsData";
import { DeveloperLink, type DeveloperNavigation } from "../components/DeveloperLink";
import { InsightSection } from "../components/InsightSection";
import { ModelCosts } from "./ModelCosts";

interface Props extends DeveloperNavigation {
  days: number;
  startDate?: string;
  endDate?: string;
  team: string;
  availableTeams: string[];
  canEdit: boolean;
  hasActiveFilters?: boolean;
  onClearFilters?: () => void;
  onOpenSetup?: () => void;
  onTeamsChanged: () => void;
  agent: string;
  onSelectModel: (modelName: string) => void;
  getModelHref: (modelName: string) => string;
}

type TopUserRow = SpendResponse["top_users"][number];
type ProviderSpendRow = NonNullable<SpendResponse["by_provider"]>[number];
type TeamSpendRow = SpendResponse["by_team"][number];
type ModelSpendRow = SpendResponse["by_model"][number];

export function SpendTokenBurn({
  days,
  startDate,
  endDate,
  team,
  agent,
  availableTeams,
  canEdit,
  hasActiveFilters = false,
  onClearFilters,
  onOpenSetup,
  onTeamsChanged,
  onSelectUser,
  getUserHref,
  onSelectModel,
  getModelHref,
}: Props) {
  const chartTheme = useChartTheme();
  const { formatChartDate } = useLocalization();
  const load = useCallback(
    (signal: AbortSignal) => api.spend(days, team, agent, startDate, endDate, signal),
    [days, team, agent, startDate, endDate]
  );
  const { data, failed, retry } = useAnalyticsData(load);
  const [comparePrevious, setComparePrevious] = useState(false);
  const bulk = useBulkDeveloperSelection(
    JSON.stringify([days, startDate, endDate, team, agent]), retry, onTeamsChanged
  );

  const totalSpendUsd = data?.summary.total_cost_usd ?? 0;
  const medianUserCost = data?.insights?.metrics.median_user_cost_usd ?? 0;

  const columns = useMemo<Column<TopUserRow>[]>(
    () => [
      {
        key: "developer",
        label: "Developer",
        sortValue: (u) => u.display_name || u.user_identifier,
        searchValue: (u) => `${u.display_name} ${u.user_identifier}`,
        tooltipKey: "developer_profile_link",
        render: (u) => (
          <div>
            <DeveloperLink developer={u} getUserHref={getUserHref} onSelectUser={onSelectUser} />
            <div className="mt-0.5 text-[11px] text-slate-500 [overflow-wrap:anywhere] lg:hidden">
              {u.team_name}
              <span className="tabular-nums sm:hidden"> · {u.requests.toLocaleString()} requests</span>
            </div>
          </div>
        ),
      },
      {
        key: "team",
        headerClassName: "hidden lg:table-cell",
        label: "Team",
        sortValue: (u) => u.team_name,
        cellClassName: "hidden lg:table-cell text-slate-600",
        render: (u) => u.team_name,
      },
      {
        key: "requests",
        label: "Requests",
        headerClassName: "hidden sm:table-cell",
        tooltipKey: "api_requests",
        align: "right",
        sortValue: (u) => u.requests,
        cellClassName: "hidden tabular-nums sm:table-cell",
        render: (u) => u.requests.toLocaleString(),
      },
      {
        key: "cost_per_req",
        headerClassName: "hidden lg:table-cell",
        label: "Cost / Req",
        tooltipKey: "spend_cost_per_req",
        align: "right",
        sortValue: (u) => u.requests > 0 && !u.cost_coverage?.unavailable ? u.cost_usd / u.requests : null,
        cellClassName: "hidden lg:table-cell tabular-nums text-slate-600",
        render: (u) =>
          u.requests > 0 && !u.cost_coverage?.unavailable ? formatMoney(u.cost_usd / u.requests) : "—",
      },
      {
        key: "user_cache_hit",
        headerClassName: "hidden lg:table-cell",
        label: "Cache Hit",
        tooltipKey: "spend_user_cache_hit",
        align: "right",
        cellClassName: "hidden lg:table-cell",
        sortValue: (u) => {
          const denom = u.input_tokens + u.cache_creation_tokens + u.cache_read_tokens;
          return denom > 0 ? (u.cache_read_tokens / denom) * 100 : 0;
        },
        render: (u) => {
          const denom = u.input_tokens + u.cache_creation_tokens + u.cache_read_tokens;
          if (denom === 0) return <span className="text-slate-400">—</span>;
          const pct = (u.cache_read_tokens / denom) * 100;
          return (
            <span
              className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium tabular-nums ${
                pct < 50 ? "bg-amber-50 text-amber-700" : "bg-emerald-50 text-emerald-700"
              }`}
            >
              {pct.toFixed(0)}%
            </span>
          );
        },
      },
      {
        key: "share_pct",
        headerClassName: "hidden lg:table-cell",
        label: "Share",
        tooltipKey: "spend_share_pct",
        align: "right",
        cellClassName: "hidden lg:table-cell",
        sortValue: (u) => {
          const cost = knownCost(u.cost_usd, u.cost_coverage);
          if (cost === null) return null;
          return totalSpendUsd > 0 ? (cost / totalSpendUsd) * 100 : 0;
        },
        render: (u) => {
          const cost = knownCost(u.cost_usd, u.cost_coverage);
          if (cost === null) return <span className="text-slate-400">—</span>;
          const share = totalSpendUsd > 0 ? (cost / totalSpendUsd) * 100 : 0;
          const mult = medianUserCost > 0 ? cost / medianUserCost : 0;
          return (
            <div className="inline-flex flex-col items-end gap-0.5 tabular-nums">
              <span className="text-slate-700">{share.toFixed(1)}%</span>
              {mult >= 2.0 && (
                <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-800">
                  {mult.toFixed(1)}× med
                </span>
              )}
            </div>
          );
        },
      },
      {
        key: "cost_usd",
        label: "Known Cost",
        tooltipKey: "estimated_spend",
        align: "right",
        sortValue: (u) => knownCost(u.cost_usd, u.cost_coverage),
        searchValue: (u) => formatKnownCost(u.cost_usd, u.cost_coverage),
        cellClassName: "font-semibold tabular-nums text-slate-900",
        render: (u) => (
          <div>
            {formatKnownCost(u.cost_usd, u.cost_coverage)}
            {u.cost_coverage?.unavailable ? (
              <div className="text-[11px] text-slate-500">{u.cost_coverage.unavailable.toLocaleString()} unpriced</div>
            ) : null}
          </div>
        ),
      },
    ],
    [getUserHref, onSelectUser, totalSpendUsd, medianUserCost]
  );

  const teamColumns = useMemo<Column<TeamSpendRow>[]>(
    () => [
      {
        key: "team",
        label: "Team",
        sortValue: (row) => row.team_name,
        render: (row) => (
          <div className="[overflow-wrap:anywhere]">
            <div className="font-medium text-slate-900">{row.team_name}</div>
            <div className="mt-0.5 text-[11px] tabular-nums text-slate-500 sm:hidden">
              {row.active_users.toLocaleString()} active · {formatNumber(row.total_tokens)} tokens
            </div>
          </div>
        ),
      },
      {
        key: "developers",
        label: "Active Developers",
        tooltipKey: "spend_team_developers",
        align: "right",
        headerClassName: "hidden sm:table-cell",
        cellClassName: "hidden sm:table-cell tabular-nums",
        sortValue: (row) => row.active_users,
        render: (row) => row.active_users.toLocaleString(),
      },
      {
        key: "tokens",
        label: "Tokens",
        tooltipKey: "total_tokens",
        align: "right",
        headerClassName: "hidden sm:table-cell",
        cellClassName: "hidden sm:table-cell tabular-nums",
        sortValue: (row) => row.total_tokens,
        render: (row) => formatNumber(row.total_tokens),
      },
      {
        key: "cost",
        label: "Known Cost",
        tooltipKey: "estimated_spend",
        align: "right",
        cellClassName: "font-semibold tabular-nums",
        sortValue: (row) => knownCost(row.cost_usd, row.cost_coverage),
        searchValue: (row) => formatKnownCost(row.cost_usd, row.cost_coverage),
        render: (row) => formatKnownCost(row.cost_usd, row.cost_coverage),
      },
    ],
    []
  );

  const providerColumns = useMemo<Column<ProviderSpendRow>[]>(
    () => [
      {
        key: "agent_type",
        label: "Provider",
        sortValue: (row) => getAgentLabel(row.agent_type),
        searchValue: (row) => `${getAgentLabel(row.agent_type)} ${row.agent_type}`,
        render: (row) => (
          <div className="[overflow-wrap:anywhere]">
            <div className="font-medium text-slate-900">{getAgentLabel(row.agent_type)}</div>
            <div className="mt-0.5 text-[11px] tabular-nums text-slate-500 sm:hidden">
              {row.active_users.toLocaleString()} active · {row.requests.toLocaleString()} reqs · {formatNumber(row.total_tokens)} tokens
            </div>
          </div>
        ),
      },
      {
        key: "developers",
        label: "Active Developers",
        tooltipKey: "spend_provider_developers",
        align: "right",
        headerClassName: "hidden sm:table-cell",
        cellClassName: "hidden sm:table-cell tabular-nums",
        sortValue: (row) => row.active_users,
        render: (row) => row.active_users.toLocaleString(),
      },
      {
        key: "requests",
        label: "Requests",
        tooltipKey: "api_requests",
        align: "right",
        headerClassName: "hidden md:table-cell",
        cellClassName: "hidden md:table-cell tabular-nums",
        sortValue: (row) => row.requests,
        render: (row) => row.requests.toLocaleString(),
      },
      {
        key: "tokens",
        label: "Tokens",
        tooltipKey: "total_tokens",
        align: "right",
        headerClassName: "hidden sm:table-cell",
        cellClassName: "hidden sm:table-cell tabular-nums",
        sortValue: (row) => row.total_tokens,
        render: (row) => formatNumber(row.total_tokens),
      },
      {
        key: "cost",
        label: "Known Cost",
        tooltipKey: "estimated_spend",
        align: "right",
        cellClassName: "font-semibold tabular-nums",
        sortValue: (row) => knownCost(row.cost_usd, row.cost_coverage),
        searchValue: (row) => formatKnownCost(row.cost_usd, row.cost_coverage),
        render: (row) => formatKnownCost(row.cost_usd, row.cost_coverage),
      },
    ],
    []
  );

  const modelCoverageColumns = useMemo<Column<ModelSpendRow>[]>(
    () => [
      {
        key: "model",
        label: "Model",
        sortValue: (row) => row.model,
        cellClassName: "font-mono text-xs text-slate-900",
        render: (row) => (
          <DrilldownLink href={getModelHref(row.model)} onNavigate={() => onSelectModel(row.model)}>
            {row.model}
          </DrilldownLink>
        ),
      },
      {
        key: "requests",
        label: "Requests",
        tooltipKey: "api_requests",
        align: "right",
        cellClassName: "tabular-nums",
        sortValue: (row) => row.requests,
        render: (row) => row.requests.toLocaleString(),
      },
      {
        key: "cost",
        label: "Known Cost",
        tooltipKey: "estimated_spend",
        align: "right",
        cellClassName: "tabular-nums",
        sortValue: (row) => knownCost(row.cost_usd, row.cost_coverage),
        searchValue: (row) => formatKnownCost(row.cost_usd, row.cost_coverage),
        render: (row) => formatKnownCost(row.cost_usd, row.cost_coverage),
      },
      {
        key: "coverage",
        label: "Request Pricing",
        tooltipKey: "pricing_coverage",
        sortValue: (row) => row.cost_coverage?.unavailable,
        searchValue: (row) => formatCostCoverage(row.cost_coverage) ?? "",
        render: (row) => formatCostCoverage(row.cost_coverage) ?? "—",
      },
    ],
    [getModelHref, onSelectModel]
  );

  // Merge historical daily spend with 7-day forecast, anomaly markers, and optional previous-period overlay
  const chartSeries = useMemo(() => {
    if (!data) return [];
    const anomalyMap = new Map(
      (data.insights?.anomalies ?? []).map((a) => [a.day, a])
    );
    const prevMap = new Map(
      (data.previous_daily ?? []).map((d) => [
        d.aligned_day ?? d.day,
        knownCost(d.cost_usd, d.cost_coverage),
      ])
    );
    const currMap = new Map(data.daily.map((d) => [d.day, d]));
    const histDays = comparePrevious
      ? Array.from(new Set([...currMap.keys(), ...prevMap.keys()])).sort()
      : data.daily.map((d) => d.day);

    const hist = histDays.map((day, idx) => {
      const d = currMap.get(day);
      const anom = anomalyMap.get(day);
      const known = d ? knownCost(d.cost_usd, d.cost_coverage) : null;
      const isLastHist = idx === histDays.length - 1 && Boolean(data.insights?.forecast.length);
      return {
        day,
        cost_usd: known,
        prev_cost_usd: comparePrevious ? (prevMap.get(day) ?? null) : null,
        projected_cost_usd: isLastHist ? known : (null as number | null),
        anomaly_spike_cost_usd: anom && anom.direction !== "drop" ? known : (null as number | null),
        anomaly_drop_cost_usd: anom && anom.direction === "drop" ? known : (null as number | null),
      };
    });
    const proj = (data.insights?.forecast ?? []).map((f) => ({
      day: f.day,
      cost_usd: null as number | null,
      prev_cost_usd: null as number | null,
      projected_cost_usd: f.projected_cost_usd,
      anomaly_spike_cost_usd: null as number | null,
      anomaly_drop_cost_usd: null as number | null,
    }));
    return [...hist, ...proj];
  }, [data, comparePrevious]);

  const modelSpendChartData = useMemo(
    () =>
      (data?.by_model ?? [])
        .map((row) => ({ ...row, cost_usd: knownCost(row.cost_usd, row.cost_coverage) }))
        .filter((row): row is typeof row & { cost_usd: number } => row.cost_usd !== null),
    [data?.by_model]
  );

  const providerSpendChartData = useMemo(
    () =>
      (data?.by_provider ?? [])
        .map((row) => ({ ...row, label: getAgentLabel(row.agent_type), cost_usd: knownCost(row.cost_usd, row.cost_coverage) }))
        .filter((row): row is typeof row & { cost_usd: number } => row.cost_usd !== null),
    [data?.by_provider]
  );

  if (!data) {
    return (
      <div className="space-y-6">
        <InsightHeading page="spend" />
        {failed ? (
          <AnalyticsError retry={retry}>Could not load spend metrics.</AnalyticsError>
        ) : (
          <ReportSkeleton label="Loading spend metrics…" kpiCount={4} charts={2} showTable />
        )}
      </div>
    );
  }

  const { summary, previous_summary: prevSummary } = data;
  const windowDays = data.days ?? days;
  const deltaContext = windowDeltaContext(windowDays);
  const currKnownCost = knownCost(summary.total_cost_usd, summary.cost_coverage);
  const prevKnownCost = prevSummary ? knownCost(prevSummary.total_cost_usd, prevSummary.cost_coverage) : null;
  const isEmptyReport =
    summary.total_requests === 0 &&
    (data.by_provider ?? []).length === 0 &&
    data.by_team.length === 0 &&
    data.top_users.length === 0 &&
    data.by_model.length === 0;
  const spendEmptyCopy = resolveReportEmptyState("spend telemetry", hasActiveFilters);
  const avgPerReq =
    summary.total_requests > 0 && !summary.cost_coverage?.unavailable
      ? summary.total_cost_usd / summary.total_requests : null;


  return (
    <div className="space-y-6">
      <InsightHeading
        page="spend"
      />

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Known API Spend"
          tooltipKey="estimated_spend"
          value={formatKnownCost(summary.total_cost_usd, summary.cost_coverage)}
          delta={buildPctDelta(currKnownCost, prevKnownCost, {
            context: deltaContext,
            polarity: "down-good",
            metricLabel: "Known API spend",
          })}
          subtext={formatCostCoverage(summary.cost_coverage)}
          accent="indigo"
          icon={<DollarSign className="h-4 w-4" />}
        />
        <KpiCard
          label="Total Tokens"
          tooltipKey="total_tokens"
          value={formatNumber(summary.total_tokens)}
          delta={buildPctDelta(summary.total_tokens, prevSummary?.total_tokens, {
            context: deltaContext,
            polarity: "neutral",
            metricLabel: "Total tokens",
          })}
          subtext={`In: ${formatNumber(summary.input_tokens)} · Out: ${formatNumber(summary.output_tokens)}`}
          icon={<Layers className="h-4 w-4" />}
        />
        <KpiCard
          label="API Requests"
          tooltipKey="api_requests"
          value={summary.total_requests.toLocaleString()}
          delta={buildPctDelta(summary.total_requests, prevSummary?.total_requests, {
            context: deltaContext,
            polarity: "neutral",
            metricLabel: "API requests",
          })}
          subtext={avgPerReq === null ? undefined : `Avg ${formatMoney(avgPerReq)} / request`}
          icon={<Zap className="h-4 w-4" />}
        />
        <KpiCard
          label="Cache Read Volume"
          tooltipKey="cache_read_volume"
          value={formatNumber(summary.cache_read_tokens)}
          delta={buildPctDelta(summary.cache_read_tokens, prevSummary?.cache_read_tokens, {
            context: deltaContext,
            polarity: "up-good",
            metricLabel: "Cache read volume",
          })}
          subtext={`Cache write: ${formatNumber(summary.cache_creation_tokens)}`}
          accent="emerald"
          icon={<Cpu className="h-4 w-4" />}
        />
      </div>

      {data.insights && (
        <InsightsPanel
          storageKey="spend"
          title="Spend Insights"
          headline={data.insights.headline}
          highlights={data.insights.highlights}
        />
      )}

      {isEmptyReport && (
        <EmptyState
          title={spendEmptyCopy.title}
          description={spendEmptyCopy.description}
          hasActiveFilters={hasActiveFilters}
          onClearFilters={onClearFilters}
          onOpenSetup={onOpenSetup}
          canConfigure={canEdit}
        />
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <ChartCard
          title={data.insights?.forecast.length ? "Known Daily Spend and Forecast" : "Known Daily Spend"}
          isEmpty={!chartSeries.some((day) => day.cost_usd !== null || (comparePrevious && day.prev_cost_usd !== null))}
          emptyMessage="No priced requests in the selected period."
          tooltipKey="spend_forecast_chart"
          headerRight={(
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
          )}
          exportFilename="metis-spend-daily"
          exportCsv={() => ({
            headers: [
              "Day",
              "Actual Spend (USD)",
              ...(comparePrevious ? ["Previous Period Spend (USD)"] : []),
              "Forecast Spend (USD)",
              "Spend Spike (USD)",
              "Spend Drop (USD)",
            ],
            rows: chartSeries.map((d) => [
              d.day,
              d.cost_usd,
              ...(comparePrevious ? [d.prev_cost_usd] : []),
              d.projected_cost_usd,
              d.anomaly_spike_cost_usd,
              d.anomaly_drop_cost_usd,
            ]),
          })}
          className="lg:col-span-2"
        >
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={chartSeries}>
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
                  tickFormatter={formatMoneyAxis}
                />
                <Tooltip
                  contentStyle={chartTheme.tooltipContentStyle}
                  labelStyle={chartTheme.tooltipLabelStyle}
                  itemStyle={chartTheme.tooltipItemStyle}
                  labelFormatter={(label) => formatChartDate(label)}
                  formatter={(val) => typeof val === "number" ? formatMoney(val) : val}
                />
                {data.insights && data.insights.metrics.avg_daily_cost_usd > 0 && (
                  <ReferenceLine
                    y={data.insights.metrics.avg_daily_cost_usd}
                    stroke={chartTheme.series.slate}
                    strokeDasharray="4 4"
                    label={{
                      value: `Average ${formatMoney(data.insights.metrics.avg_daily_cost_usd)}`,
                      position: "insideTopRight",
                      fontSize: 10,
                      fill: chartTheme.tickFill,
                    }}
                  />
                )}
                <Area
                  type="monotone"
                  dataKey="cost_usd"
                  name="Actual spend"
                  stroke={chartTheme.series.indigo}
                  fill={chartTheme.areaFill.indigo}
                  strokeWidth={2}
                  connectNulls={false}
                  dot={{ r: 3 }}
                />
                {comparePrevious && (
                  <Line
                    type="monotone"
                    dataKey="prev_cost_usd"
                    name="Previous period"
                    stroke={chartTheme.series.slate}
                    strokeDasharray="4 4"
                    strokeWidth={2}
                    dot={false}
                    connectNulls
                  />
                )}
                {!!data.insights?.forecast.length && <Line
                  type="monotone"
                  dataKey="projected_cost_usd"
                  name="Forecast spend"
                  stroke={chartTheme.series.indigoSoft}
                  strokeDasharray="5 4"
                  strokeWidth={2}
                  dot={false}
                  connectNulls
                />}
                {chartSeries.some((day) => day.anomaly_spike_cost_usd !== null) && <Line
                  type="monotone"
                  dataKey="anomaly_spike_cost_usd"
                  name="Spend spike"
                  stroke="transparent"
                  dot={{ r: 5, fill: chartTheme.series.amber, stroke: "#b45309", strokeWidth: 2 }}
                  activeDot={{ r: 6 }}
                  connectNulls={false}
                />}
                {chartSeries.some((day) => day.anomaly_drop_cost_usd !== null) && <Line
                  type="monotone"
                  dataKey="anomaly_drop_cost_usd"
                  name="Spend drop"
                  stroke="transparent"
                  dot={{ r: 5, fill: chartTheme.series.rose, stroke: "#be123c", strokeWidth: 2 }}
                  activeDot={{ r: 6 }}
                  connectNulls={false}
                />}
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        <InsightBars
          title="Known Spend by Model"
          tooltipKey="spend_by_model"
          exportFilename="metis-spend-by-model-chart"
          exportCsv={() => ({
            headers: ["Model", "Known Spend (USD)"],
            rows: modelSpendChartData.map((r) => [r.model, r.cost_usd]),
          })}
          categoryWidth={156}
          emptyMessage="No priced model requests in the selected period."
          rows={modelSpendChartData.map((r) => ({ label: r.model, cost_usd: r.cost_usd }))}
          series={[{ key: "cost_usd", label: "Known spend", color: "indigoSoft" }]}
          formatAxis={formatMoneyAxis}
          formatValue={formatMoney}
        />
      </div>

      <div id="spend-by-provider" className="grid scroll-mt-6 grid-cols-1 gap-6 xl:grid-cols-2">
        <InsightBars
          title="Known Spend by Provider"
          tooltipKey="spend_by_provider"
          exportFilename="metis-spend-by-provider-chart"
          exportCsv={() => ({
            headers: ["Provider", "Known Spend (USD)"],
            rows: providerSpendChartData.map((r) => [r.label, r.cost_usd]),
          })}
          minHeight={200}
          emptyMessage="No priced provider requests in the selected period."
          rows={providerSpendChartData.map((r) => ({
            label: r.label,
            detail: `${r.active_users.toLocaleString()} active · ${r.requests.toLocaleString()} reqs`,
            cost_usd: r.cost_usd,
          }))}
          series={[{ key: "cost_usd", label: "Known spend", color: "indigo" }]}
          formatAxis={formatMoneyAxis}
          formatValue={formatMoney}
        />
        <DataTable
          title="Spend by Provider"
          titleTooltipKey="spend_by_provider"
          rows={data.by_provider ?? []}
          rowKey={(row) => row.agent_type}
          defaultSortKey="cost"
          defaultSortDir="desc"
          searchPlaceholder="Search providers…"
          emptyMessage="No provider spend records in this period."
          columns={providerColumns}
          exportFilename="metis-spend-by-provider.csv"
          exportRows={(rows) => ({
            headers: ["Provider", "Active Developers", "Requests", "Total Tokens", "Known Cost (USD)", "Unpriced Requests"],
            rows: rows.map((row) => [
              getAgentLabel(row.agent_type),
              row.active_users,
              row.requests,
              row.total_tokens,
              knownCost(row.cost_usd, row.cost_coverage),
              row.cost_coverage?.unavailable ?? 0,
            ]),
          })}
        />
      </div>

      <DataTable
        title="Spend by Team"
        titleTooltipKey="spend_by_team"
        rows={data.by_team}
        rowKey={(row) => row.team_name}
        defaultSortKey="cost"
        defaultSortDir="desc"
        searchPlaceholder="Search teams…"
        emptyMessage="No team spend records in this period."
        columns={teamColumns}
        exportFilename="metis-spend-by-team.csv"
        exportRows={(rows) => ({
          headers: ["Team", "Active Developers", "Total Tokens", "Known Cost (USD)", "Unpriced Requests"],
          rows: rows.map((row) => [
            row.team_name,
            row.active_users,
            row.total_tokens,
            knownCost(row.cost_usd, row.cost_coverage),
            row.cost_coverage?.unavailable ?? 0,
          ]),
        })}
      />

      <section id="developer-spend" tabIndex={-1} aria-label="Developer spend" className="min-w-0">
        {bulk.notice && <p role="status" className="mb-2 text-xs font-medium text-emerald-700">{bulk.notice}</p>}
        <DataTable
          title="Developer Spend"
          titleTooltipKey="top_spenders"
          selection={canEdit ? bulk.selection : undefined}
          toolbarRight={canEdit && (
            <DeveloperBulkEdit
              identifiers={bulk.selection.selected}
              teams={availableTeams}
              onClear={bulk.clear}
              onSaved={bulk.saved}
            />
          )}
          rows={data.top_users}
          columns={columns}
          rowKey={(u) => u.user_identifier}
          defaultSortKey="cost_usd"
          defaultSortDir="desc"
          searchPlaceholder="Search developers…"
          emptyMessage="No spend records yet."
          onRowClick={(u) => onSelectUser(u.user_identifier)}
          exportFilename="metis-spend-by-developer.csv"
          exportRows={(rows) => ({
            headers: [
              "Developer",
              "User ID",
              "Team",
              "Requests",
              "Cost / Req (USD)",
              "Cache Hit (%)",
              "Share (%)",
              "Known Cost (USD)",
              "Unpriced Requests",
            ],
            rows: rows.map((u) => {
              const denom = u.input_tokens + u.cache_creation_tokens + u.cache_read_tokens;
              const cacheHitPct = denom > 0 ? Number(((u.cache_read_tokens / denom) * 100).toFixed(1)) : null;
              const cost = knownCost(u.cost_usd, u.cost_coverage);
              const sharePct = cost !== null && totalSpendUsd > 0 ? Number(((cost / totalSpendUsd) * 100).toFixed(2)) : null;
              const costPerReq = u.requests > 0 && !u.cost_coverage?.unavailable
                ? Number((u.cost_usd / u.requests).toFixed(6))
                : null;
              return [
                u.display_name || u.user_identifier,
                u.user_identifier,
                u.team_name,
                u.requests,
                costPerReq,
                cacheHitPct,
                sharePct,
                cost,
                u.cost_coverage?.unavailable ?? 0,
              ];
            }),
          })}
        />
      </section>

      <DataTable
        title="Pricing Coverage by Model"
        titleTooltipKey="pricing_coverage"
        rows={data.by_model}
        rowKey={(row) => row.model}
        searchPlaceholder="Search models…"
        emptyMessage="No model requests recorded in this period."
        defaultSortKey="requests"
        columns={modelCoverageColumns}
        onRowClick={(row) => onSelectModel(row.model)}
        exportFilename="metis-spend-by-model.csv"
        exportRows={(rows) => ({
          headers: ["Model", "Requests", "Known Cost (USD)", "Unpriced Requests"],
          rows: rows.map((row) => [
            row.model,
            row.requests,
            knownCost(row.cost_usd, row.cost_coverage),
            row.cost_coverage?.unavailable ?? 0,
          ]),
        })}
      />

      <section id="model-costs" tabIndex={-1} aria-label="Model optimization">
        <InsightSection section="spend" label="model optimization metrics" days={days} team={team}
          agent={agent} startDate={startDate} endDate={endDate}>
          {(metrics) => <ModelCosts {...metrics} onSelectModel={onSelectModel} getModelHref={getModelHref} />}
        </InsightSection>
      </section>
    </div>
  );
}
