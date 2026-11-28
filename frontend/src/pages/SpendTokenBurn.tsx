import { useEffect, useMemo, useState } from "react";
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
import { ChevronRight, Cpu, DollarSign, Download, Layers, Zap } from "lucide-react";
import { ChartCard, DataTable, InfoTooltip, InsightsPanel, KpiCard, type Column } from "../components/ui";
import { api, formatNumber, formatUsd, type SpendResponse } from "../lib/api";
import { useChartTheme } from "../lib/chartTheme";
import { downloadCsv } from "../lib/csv";

interface Props {
  days: number;
  startDate?: string;
  endDate?: string;
  team: string;
  agent: string;
  onSelectUser: (userIdentifier: string) => void;
}

type TopUserRow = SpendResponse["top_users"][number];

export function SpendTokenBurn({ days, startDate, endDate, team, agent, onSelectUser }: Props) {
  const chartTheme = useChartTheme();
  const [data, setData] = useState<SpendResponse | null>(null);

  useEffect(() => {
    api.spend(days, team, agent, startDate, endDate).then(setData).catch(console.error);
  }, [days, startDate, endDate, team, agent]);

  const totalSpendUsd = data?.summary.total_cost_usd ?? 0;
  const medianUserCost = data?.insights?.metrics.median_user_cost_usd ?? 0;

  const columns = useMemo<Column<TopUserRow>[]>(
    () => [
      {
        key: "developer",
        label: "Developer",
        sortValue: (u) => u.display_name || u.user_identifier,
        searchValue: (u) => `${u.display_name} ${u.user_identifier}`,
        render: (u) => (
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              onSelectUser(u.user_identifier);
            }}
            className="flex items-center gap-1.5 rounded text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
          >
            <div>
              <div className="font-medium text-slate-900 group-hover:text-indigo-600">
                {u.display_name}
              </div>
              <div className="text-[11px] text-slate-500">{u.user_identifier}</div>
            </div>
            <ChevronRight
              className="h-3.5 w-3.5 text-slate-300 transition group-hover:translate-x-0.5 group-hover:text-indigo-500"
              aria-hidden="true"
            />
          </button>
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
        key: "requests",
        label: "Requests",
        tooltipKey: "api_requests",
        align: "right",
        sortValue: (u) => u.requests,
        cellClassName: "tabular-nums",
        render: (u) => u.requests.toLocaleString(),
      },
      {
        key: "cost_per_req",
        label: "Cost / Req",
        tooltipKey: "spend_cost_per_req",
        align: "right",
        sortValue: (u) => (u.requests > 0 ? u.cost_usd / u.requests : 0),
        cellClassName: "tabular-nums text-slate-600",
        render: (u) =>
          u.requests > 0 ? `$${(u.cost_usd / u.requests).toFixed(4)}` : "—",
      },
      {
        key: "user_cache_hit",
        label: "Cache Hit",
        tooltipKey: "spend_user_cache_hit",
        align: "right",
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
        label: "Share",
        tooltipKey: "spend_share_pct",
        align: "right",
        sortValue: (u) => (totalSpendUsd > 0 ? (u.cost_usd / totalSpendUsd) * 100 : 0),
        render: (u) => {
          const share = totalSpendUsd > 0 ? (u.cost_usd / totalSpendUsd) * 100 : 0;
          const mult = medianUserCost > 0 ? u.cost_usd / medianUserCost : 0;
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
        label: "Est. Cost",
        tooltipKey: "estimated_spend",
        align: "right",
        sortValue: (u) => u.cost_usd,
        searchValue: (u) => formatUsd(u.cost_usd),
        cellClassName: "font-semibold tabular-nums text-slate-900",
        render: (u) => formatUsd(u.cost_usd),
      },
    ],
    [onSelectUser, totalSpendUsd, medianUserCost]
  );

  // Merge historical daily spend with 7-day forecast and anomaly markers
  const chartSeries = useMemo(() => {
    if (!data) return [];
    const anomalyMap = new Map(
      (data.insights?.anomalies ?? []).map((a) => [a.day, a])
    );
    const hist = data.daily.map((d, idx) => {
      const anom = anomalyMap.get(d.day);
      const isLastHist = idx === data.daily.length - 1;
      return {
        day: d.day,
        cost_usd: d.cost_usd as number | null,
        projected_cost_usd: isLastHist ? d.cost_usd : (null as number | null),
        anomaly_cost_usd: anom ? d.cost_usd : (null as number | null),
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

  if (!data) {
    return <div className="p-8 text-sm text-slate-500">Loading spend &amp; token burn…</div>;
  }

  const { summary } = data;
  const avgPerReq =
    summary.total_requests > 0 ? summary.total_cost_usd / summary.total_requests : 0;

  const exportSpendCsv = () => {
    const agentSuffix = agent ? `-${agent}` : "";
    downloadCsv(
      `metis-spend${agentSuffix}-${days}d.csv`,
      [
        "email",
        "display_name",
        "team",
        "requests",
        "input_tokens",
        "output_tokens",
        "cache_creation_tokens",
        "cache_read_tokens",
        "estimated_cost_usd",
      ],
      data.top_users.map((u) => [
        u.user_identifier,
        u.display_name,
        u.team_name,
        u.requests,
        u.input_tokens,
        u.output_tokens,
        u.cache_creation_tokens,
        u.cache_read_tokens,
        u.cost_usd,
      ])
    );
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Spend &amp; Token Burn</h1>
          <p className="text-sm text-slate-500">
            Estimated API cost and token mix across models, teams, and developers.
          </p>
        </div>
        <button
          type="button"
          onClick={exportSpendCsv}
          className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-2 text-xs font-medium text-white hover:bg-indigo-700"
        >
          <Download className="h-3.5 w-3.5" />
          Export CSV
        </button>
      </div>

      {data.insights && (
        <InsightsPanel
          storageKey="spend"
          title="Spend Insights, Forecast & Anomalies"
          headline={data.insights.headline}
          highlights={data.insights.highlights}
        />
      )}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Estimated Spend"
          tooltipKey="estimated_spend"
          value={formatUsd(summary.total_cost_usd)}
          subtext={`Last ${days} days`}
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
          subtext={`Avg $${avgPerReq.toFixed(4)} / req`}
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

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <ChartCard
          title="Daily Spend & 7-Day Forecast (USD)"
          tooltipKey="spend_forecast_chart"
          className="lg:col-span-2"
          headerRight={
            <div className="flex items-center gap-3 text-[11px] text-slate-500">
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-full bg-indigo-600" /> Actual
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-0.5 w-3 border-t-2 border-dashed border-indigo-400" /> 7d Forecast
              </span>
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
                  tickFormatter={(v) => String(v).slice(5)}
                />
                <YAxis
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(v) => `$${v}`}
                />
                <Tooltip
                  contentStyle={chartTheme.tooltipContentStyle}
                  labelStyle={chartTheme.tooltipLabelStyle}
                  itemStyle={chartTheme.tooltipItemStyle}
                  formatter={(val: number, name: string) => [
                    formatUsd(Number(val)),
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
                      value: `Avg ${formatUsd(data.insights.metrics.avg_daily_cost_usd)}`,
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

        <ChartCard title="Spend by Model" tooltipKey="spend_by_model">
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={data.by_model} layout="vertical" margin={{ left: 12 }}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                <XAxis
                  type="number"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(v) => `$${v}`}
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
                  formatter={(val: number) => [formatUsd(val), "Spend"]}
                />
                <Bar dataKey="cost_usd" fill={chartTheme.series.indigoSoft} radius={[0, 4, 4, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <h2 className="mb-3 inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900">
            <span>Spend by Team</span>
            <InfoTooltip tooltipKey="spend_by_team" />
          </h2>
          <div className="space-y-3">
            {data.by_team.map((t) => (
              <div key={t.team_name} className="flex items-center justify-between text-xs">
                <div>
                  <div className="font-medium text-slate-800">{t.team_name}</div>
                  <div className="text-[11px] text-slate-500">
                    {t.active_users} active · {formatNumber(t.total_tokens)} tokens
                  </div>
                </div>
                <div className="font-semibold tabular-nums text-slate-900">
                  {formatUsd(t.cost_usd)}
                </div>
              </div>
            ))}
            {data.by_team.length === 0 && (
              <p className="text-xs text-slate-400">No team spend yet.</p>
            )}
          </div>
        </div>

        <div className="lg:col-span-2">
          <DataTable
            title="Top Spenders"
            titleTooltipKey="top_spenders"
            rows={data.top_users}
            columns={columns}
            rowKey={(u) => u.user_identifier}
            defaultSortKey="cost_usd"
            defaultSortDir="desc"
            searchPlaceholder="Search spenders…"
            emptyMessage="No spend records yet."
            onRowClick={(u) => onSelectUser(u.user_identifier)}
          />
        </div>
      </div>
    </div>
  );
}
