import { useEffect, useMemo, useState } from "react";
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
import { ChevronRight, Database, Gauge, PiggyBank, Sparkles } from "lucide-react";
import { ChartCard, DataTable, InsightsPanel, KpiCard, type Column } from "../components/ui";
import { api, formatNumber, formatUsd, type CacheResponse } from "../lib/api";
import { useChartTheme } from "../lib/chartTheme";
import { useAppSettings } from "../lib/localization";

interface Props {
  days: number;
  startDate?: string;
  endDate?: string;
  team: string;
  agent: string;
  onSelectUser: (userIdentifier: string) => void;
}

type CacheUserRow = CacheResponse["by_user"][number];

export function CacheEfficiency({ days, startDate, endDate, team, agent, onSelectUser }: Props) {
  const chartTheme = useChartTheme();
  const appSettings = useAppSettings();
  const [data, setData] = useState<CacheResponse | null>(null);

  useEffect(() => {
    api.cache(days, team, agent, startDate, endDate).then(setData).catch(console.error);
  }, [days, startDate, endDate, team, agent]);

  const orgHitRatio = data?.summary.cache_hit_ratio_pct ?? 0;
  const savingsPerReadToken =
    data?.insights?.metrics.avg_savings_per_read_token ?? 2.7 / 1_000_000;
  const targetHitPct = appSettings.cache_hit_target_pct || data?.insights?.metrics.target_hit_ratio_pct || 70;

  const userUpsideUsd = (u: CacheUserRow): number => {
    if (u.cache_hit_ratio_pct >= targetHitPct || u.total_prompt_tokens <= 0) return 0;
    const targetReads = u.total_prompt_tokens * (targetHitPct / 100);
    return Math.max(0, (targetReads - u.cache_read_tokens) * savingsPerReadToken);
  };

  const columns = useMemo<Column<CacheUserRow>[]>(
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
        sortValue: (u) => u.estimated_savings_usd,
        searchValue: (u) => formatUsd(u.estimated_savings_usd),
        cellClassName: "font-medium tabular-nums text-emerald-700",
        render: (u) => formatUsd(u.estimated_savings_usd),
      },
      {
        key: "est_upside",
        label: "Est. Upside",
        tooltipKey: "cache_est_upside",
        align: "right",
        sortValue: (u) => userUpsideUsd(u),
        cellClassName: "tabular-nums",
        render: (u) => {
          const up = userUpsideUsd(u);
          return up >= 0.01 ? (
            <span className="font-medium text-indigo-700">+{formatUsd(up)}</span>
          ) : (
            <span className="text-slate-400">—</span>
          );
        },
      },
    ],
    [onSelectUser, orgHitRatio, savingsPerReadToken, targetHitPct]
  );

  const dailySeries = useMemo(() => {
    if (!data) return [];
    const anomSet = new Set((data.insights?.anomalies ?? []).map((a) => a.day));
    return data.daily.map((d) => ({
      ...d,
      anomaly_hit_ratio: anomSet.has(d.day) ? d.cache_hit_ratio_pct : null,
    }));
  }, [data]);

  if (!data) {
    return <div className="p-8 text-sm text-slate-500">Loading cache efficiency…</div>;
  }

  const { summary } = data;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold text-slate-900">Prompt Cache Efficiency</h1>
        <p className="text-sm text-slate-500">
          Measure prompt cache hit ratios, dollars saved, and flag workflows with low cache reuse.
        </p>
      </div>

      {data.insights && (
        <InsightsPanel
          storageKey="cache"
          title="Cache Insights & Savings Upside"
          headline={data.insights.headline}
          highlights={data.insights.highlights}
        />
      )}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Org Cache Hit Ratio"
          tooltipKey="cache_hit_ratio"
          value={`${summary.cache_hit_ratio_pct}%`}
          subtext="cache_read / all prompt tokens"
          accent={summary.cache_hit_ratio_pct >= 70 ? "emerald" : "amber"}
          icon={<Gauge className="h-4 w-4" />}
        />
        <KpiCard
          label="Est. Savings via Caching"
          tooltipKey="cache_savings_usd"
          value={formatUsd(summary.estimated_savings_usd)}
          subtext={`vs. uncached input rates (${days}d)`}
          accent="emerald"
          icon={<PiggyBank className="h-4 w-4" />}
        />
        <KpiCard
          label="Cache Read Tokens"
          tooltipKey="cache_read_tokens"
          value={formatNumber(summary.cache_read_tokens)}
          subtext="Billed at 90% discount"
          icon={<Sparkles className="h-4 w-4" />}
        />
        <KpiCard
          label="Uncached Input Tokens"
          tooltipKey="uncached_input_tokens"
          value={formatNumber(summary.uncached_input_tokens)}
          subtext={`Cache writes: ${formatNumber(summary.cache_creation_tokens)}`}
          icon={<Database className="h-4 w-4" />}
        />
      </div>

      <ChartCard
        title={`Daily Cache Hit Ratio (%) vs. ${targetHitPct}% Target`}
        tooltipKey="daily_cache_hit_ratio"
        headerRight={
          <div className="flex items-center gap-3 text-[11px] text-slate-500">
            <span className="inline-flex items-center gap-1">
              <span className="h-0.5 w-3 border-t-2 border-dashed border-emerald-500" /> {targetHitPct}% Target
            </span>
            {(data.insights?.anomalies.length ?? 0) > 0 && (
              <span className="inline-flex items-center gap-1 text-amber-700">
                <span className="h-2 w-2 rounded-full bg-amber-500" /> Drop Anomaly
              </span>
            )}
          </div>
        }
      >
        <div className="h-64">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={dailySeries}>
              <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
              <XAxis
                dataKey="day"
                tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                stroke={chartTheme.axisStroke}
                tickFormatter={(v) => v.slice(5)}
              />
              <YAxis
                domain={[0, 100]}
                tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                stroke={chartTheme.axisStroke}
                tickFormatter={(v) => `${v}%`}
              />
              <Tooltip
                contentStyle={chartTheme.tooltipContentStyle}
                labelStyle={chartTheme.tooltipLabelStyle}
                itemStyle={chartTheme.tooltipItemStyle}
                formatter={(val: number, name: string) => [
                  `${val}%`,
                  name === "anomaly_hit_ratio" ? "Drop Anomaly" : "Cache Hit Ratio",
                ]}
              />
              <ReferenceLine
                y={targetHitPct}
                stroke={chartTheme.series.emerald}
                strokeDasharray="4 4"
                label={{
                  value: `${targetHitPct}% target`,
                  position: "insideTopRight",
                  fontSize: 10,
                  fill: chartTheme.series.emerald,
                }}
              />
              <Line
                type="monotone"
                dataKey="cache_hit_ratio_pct"
                stroke={chartTheme.series.emerald}
                strokeWidth={2}
                dot={false}
              />
              <Line
                type="monotone"
                dataKey="anomaly_hit_ratio"
                stroke="transparent"
                dot={{ r: 5, fill: chartTheme.series.amber, stroke: "#b45309", strokeWidth: 2 }}
                connectNulls={false}
              />
            </LineChart>
          </ResponsiveContainer>
        </div>
      </ChartCard>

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
      />
    </div>
  );
}
