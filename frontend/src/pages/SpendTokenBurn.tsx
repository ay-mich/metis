import { useCallback, useMemo } from "react";
import {
  Area,
  Bar,
  BarChart,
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
import { ChartCard, DataTable, InsightsPanel, KpiCard, type Column } from "../components/ui";
import { api, formatCostCoverage, formatKnownCost, formatNumber, formatMoney, knownCost, type SpendResponse } from "../lib/api";
import { formatMoneyAxis } from "../lib/money";
import { useLocalization } from "../lib/localization";
import { useChartTheme } from "../lib/chartTheme";

import { DeveloperBulkEdit } from "../components/DeveloperBulkEdit";
import { useBulkDeveloperSelection } from "../lib/useBulkDeveloperSelection";
import { AnalyticsError } from "../components/AnalyticsError";
import { InsightHeading } from "../components/InsightHeading";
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
  onTeamsChanged: () => void;
  agent: string;
}

type TopUserRow = SpendResponse["top_users"][number];
type TeamSpendRow = SpendResponse["by_team"][number];
type ModelSpendRow = SpendResponse["by_model"][number];

export function SpendTokenBurn({ days, startDate, endDate, team, agent, availableTeams, canEdit, onTeamsChanged, onSelectUser, getUserHref }: Props) {
  const chartTheme = useChartTheme();
  const { formatChartDate } = useLocalization();
  const load = useCallback(
    () => api.spend(days, team, agent, startDate, endDate),
    [days, team, agent, startDate, endDate]
  );
  const { data, failed, retry } = useAnalyticsData(load);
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
                <span className="rounded bg-amber-100 px-1.5 py-0.25 text-[10px] font-semibold text-amber-800">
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

  const modelCoverageColumns = useMemo<Column<ModelSpendRow>[]>(
    () => [
      {
        key: "model",
        label: "Model",
        sortValue: (row) => row.model,
        cellClassName: "font-mono text-xs text-slate-900",
        render: (row) => row.model,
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
    []
  );

  // Merge historical daily spend with 7-day forecast and anomaly markers
  const chartSeries = useMemo(() => {
    if (!data) return [];
    const anomalyMap = new Map(
      (data.insights?.anomalies ?? []).map((a) => [a.day, a])
    );
    const hist = data.daily.map((d, idx) => {
      const anom = anomalyMap.get(d.day);
      const known = knownCost(d.cost_usd, d.cost_coverage);
      const isLastHist = idx === data.daily.length - 1 && Boolean(data.insights?.forecast.length);
      return {
        day: d.day,
        cost_usd: known,
        projected_cost_usd: isLastHist ? known : (null as number | null),
        anomaly_cost_usd: anom ? known : (null as number | null),
      };
    });
    const proj = (data.insights?.forecast ?? []).map((f) => ({
      day: f.day,
      cost_usd: null as number | null,
      projected_cost_usd: f.projected_cost_usd,
      anomaly_cost_usd: null as number | null,
    }));
    return [...hist, ...proj];
  }, [data]);

  const modelSpendChartData = useMemo(
    () =>
      (data?.by_model ?? [])
        .map((row) => ({ ...row, cost_usd: knownCost(row.cost_usd, row.cost_coverage) }))
        .filter((row): row is typeof row & { cost_usd: number } => row.cost_usd !== null),
    [data?.by_model]
  );

  if (!data) {
    return (
      <div className="space-y-6">
        <InsightHeading page="spend" />
        {failed ? (
          <AnalyticsError retry={retry}>Could not load spend metrics.</AnalyticsError>
        ) : (
          <p role="status" className="text-sm text-slate-500">Loading spend metrics…</p>
        )}
      </div>
    );
  }

  const { summary } = data;
  const avgPerReq =
    summary.total_requests > 0 && !summary.cost_coverage?.unavailable
      ? summary.total_cost_usd / summary.total_requests : null;


  return (
    <div className="space-y-6">
      <InsightHeading
        page="spend"
        sections={[
          { id: "model-costs", label: "Model optimization" },
          { id: "developer-spend", label: "Developer spend" },
        ]}
      />

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Known API Spend"
          tooltipKey="estimated_spend"
          value={formatKnownCost(summary.total_cost_usd, summary.cost_coverage)}
          subtext={formatCostCoverage(summary.cost_coverage)}
          accent="indigo"
          icon={<DollarSign className="h-4 w-4" />}
        />
        <KpiCard
          label="Total Tokens"
          tooltipKey="total_tokens"
          value={formatNumber(summary.total_tokens)}
          subtext={`In: ${formatNumber(summary.input_tokens)} · Out: ${formatNumber(summary.output_tokens)}`}
          icon={<Layers className="h-4 w-4" />}
        />
        <KpiCard
          label="API Requests"
          tooltipKey="api_requests"
          value={summary.total_requests.toLocaleString()}
          subtext={avgPerReq === null ? undefined : `Avg ${formatMoney(avgPerReq)} / request`}
          icon={<Zap className="h-4 w-4" />}
        />
        <KpiCard
          label="Cache Read Volume"
          tooltipKey="cache_read_volume"
          value={formatNumber(summary.cache_read_tokens)}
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

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <ChartCard
          title={data.insights?.forecast.length ? "Known Daily Spend and Forecast" : "Known Daily Spend"}
          isEmpty={!chartSeries.some((day) => day.cost_usd !== null)}
          emptyMessage="No priced requests in the selected period."
          tooltipKey="spend_forecast_chart"
          className="lg:col-span-2"
          headerRight={
            <div className="flex items-center gap-3 text-[11px] text-slate-500">
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-full bg-indigo-600" /> Actual
              </span>
              {Boolean(data.insights?.forecast.length) && (
                <span className="inline-flex items-center gap-1">
                  <span className="h-0.5 w-3 border-t-2 border-dashed border-indigo-400" /> 7d Forecast
                </span>
              )}
              {(data.insights?.anomalies.length ?? 0) > 0 && (
                <span className="inline-flex items-center gap-1 text-amber-700">
                  <span className="h-2 w-2 rounded-full bg-amber-500" /> Spike
                </span>
              )}
            </div>
          }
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
                  formatter={(val: number, name: string) => [
                    formatMoney(Number(val)),
                    name === "projected_cost_usd"
                      ? "Forecast"
                      : name === "anomaly_cost_usd"
                        ? "Anomaly Spike"
                        : "Actual Spend",
                  ]}
                />
                {data.insights && data.insights.metrics.avg_daily_cost_usd > 0 && (
                  <ReferenceLine
                    y={data.insights.metrics.avg_daily_cost_usd}
                    stroke={chartTheme.series.slate}
                    strokeDasharray="4 4"
                    label={{
                      value: `Avg ${formatMoney(data.insights.metrics.avg_daily_cost_usd)}`,
                      position: "insideTopRight",
                      fontSize: 10,
                      fill: chartTheme.tickFill,
                    }}
                  />
                )}
                <Area
                  type="monotone"
                  dataKey="cost_usd"
                  stroke={chartTheme.series.indigo}
                  fill={chartTheme.areaFill.indigo}
                  strokeWidth={2}
                  connectNulls={false}
                />
                <Line
                  type="monotone"
                  dataKey="projected_cost_usd"
                  stroke={chartTheme.series.indigoSoft}
                  strokeDasharray="5 4"
                  strokeWidth={2}
                  dot={false}
                  connectNulls
                />
                <Line
                  type="monotone"
                  dataKey="anomaly_cost_usd"
                  stroke="transparent"
                  dot={{ r: 5, fill: chartTheme.series.amber, stroke: "#b45309", strokeWidth: 2 }}
                  activeDot={{ r: 6 }}
                  connectNulls={false}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        <ChartCard
          title="Known Spend by Model"
          tooltipKey="spend_by_model"
          isEmpty={modelSpendChartData.length === 0}
          emptyMessage="No priced model requests in the selected period."
        >
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={modelSpendChartData} layout="vertical" margin={{ left: 12 }}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                <XAxis
                  type="number"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={formatMoneyAxis}
                />
                <YAxis
                  type="category"
                  dataKey="model"
                  width={120}
                  tick={{ fontSize: 10, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(v: string) => v.replace("claude-", "").slice(0, 18)}
                />
                <Tooltip
                  contentStyle={chartTheme.tooltipContentStyle}
                  labelStyle={chartTheme.tooltipLabelStyle}
                  itemStyle={chartTheme.tooltipItemStyle}
                  cursor={{ fill: chartTheme.cursorFill }}
                  formatter={(val: number) => [formatMoney(val), "Spend"]}
                />
                <Bar dataKey="cost_usd" fill={chartTheme.series.indigoSoft} radius={[0, 4, 4, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>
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
      />

      <section id="model-costs" tabIndex={-1} aria-label="Model optimization">
        <InsightSection section="spend" label="model optimization metrics" days={days} team={team}
          agent={agent} startDate={startDate} endDate={endDate}>
          {(metrics) => <ModelCosts {...metrics} />}
        </InsightSection>
      </section>
    </div>
  );
}
