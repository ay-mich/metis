import { useCallback, useMemo } from "react";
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
import { ChartCard, DataTable, InsightsPanel, KpiCard, type Column } from "../components/ui";
import { api, formatCacheSavings, formatNumber, formatMoney, type CacheResponse } from "../lib/api";
import { useChartTheme } from "../lib/chartTheme";
import { useAppSettings, useLocalization } from "../lib/localization";

import { AnalyticsError } from "../components/AnalyticsError";
import { InsightHeading } from "../components/InsightHeading";
import { useAnalyticsData } from "../lib/useAnalyticsData";
import { DeveloperLink, type DeveloperNavigation } from "../components/DeveloperLink";

interface Props extends DeveloperNavigation {
  days: number;
  startDate?: string;
  endDate?: string;
  team: string;
  agent: string;
}

type CacheUserRow = CacheResponse["by_user"][number];

export function CacheEfficiency({ days, startDate, endDate, team, agent, onSelectUser, getUserHref }: Props) {
  const chartTheme = useChartTheme();
  const appSettings = useAppSettings();
  const { formatChartDate } = useLocalization();
  const load = useCallback(
    () => api.cache(days, team, agent, startDate, endDate),
    [days, team, agent, startDate, endDate]
  );
  const { data, failed, retry } = useAnalyticsData(load);

  const orgHitRatio = data?.summary.cache_hit_ratio_pct ?? 0;
  const savingsPerReadToken =
    data?.insights?.metrics.avg_savings_per_read_token ?? 0;
  const targetHitPct = appSettings.cache_hit_target_pct || data?.insights?.metrics.target_hit_ratio_pct || 70;

  const userUpsideUsd = (u: CacheUserRow): number => {
    if (u.cache_hit_ratio_pct >= targetHitPct || u.total_prompt_tokens <= 0) return 0;
    const targetReads = u.total_prompt_tokens * (targetHitPct / 100);
    return Math.max(0, (targetReads - u.cache_read_tokens) * savingsPerReadToken);
  };
  const potentialSavings = (data?.by_user ?? []).reduce(
    (sum, developer) => sum + userUpsideUsd(developer),
    0
  );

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
        sortValue: (u) => userUpsideUsd(u),
        cellClassName: "tabular-nums",
        render: (u) => {
          const up = userUpsideUsd(u);
          return up >= 0.01 ? (
            <span className="font-medium text-indigo-700">+{formatMoney(up)}</span>
          ) : (
            <span className="text-slate-400">—</span>
          );
        },
      },
    ],
    [getUserHref, onSelectUser, orgHitRatio, savingsPerReadToken, targetHitPct]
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
    return (
      <div className="space-y-6">
        <InsightHeading page="cache" />
        {failed ? (
          <AnalyticsError retry={retry}>Could not load cache metrics.</AnalyticsError>
        ) : (
          <p role="status" className="text-sm text-slate-500">Loading cache metrics…</p>
        )}
      </div>
    );
  }

  const { summary } = data;

  return (
    <div className="space-y-6">
      <InsightHeading
        page="cache"
        sections={[
          ...(data.insights ? [{ id: "cache-opportunities", label: "Savings opportunities" }] : []),
          { id: "developer-cache", label: "Developer cache usage" },
        ]}
      />

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Org Cache Hit Ratio"
          tooltipKey="cache_hit_ratio"
          value={`${summary.cache_hit_ratio_pct}%`}
          subtext="cache_read / all prompt tokens"
          accent={summary.cache_hit_ratio_pct >= targetHitPct ? "emerald" : "amber"}
          icon={<Gauge className="h-4 w-4" />}
        />
        <KpiCard
          label="Estimated Cache Savings"
          tooltipKey="cache_savings_usd"
          value={formatCacheSavings(summary.estimated_savings_usd, summary.cache_read_tokens, summary.priced_cache_reads)}
          subtext={summary.priced_cache_reads !== undefined && summary.priced_cache_reads < summary.cache_read_tokens
            ? `${formatNumber(summary.cache_read_tokens - summary.priced_cache_reads)} read tokens unpriced`
            : "Compared with uncached input rates"}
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

      {data.insights && (
        <InsightsPanel
          storageKey="cache"
          title="Cache Insights"
          headline={data.insights.headline}
          highlights={data.insights.highlights}
        />
      )}

      <ChartCard
        title={`Daily Cache Hit Ratio (%) vs. ${targetHitPct}% Target`}
        tooltipKey="daily_cache_hit_ratio"
        isEmpty={dailySeries.length === 0}
        emptyMessage="No prompt cache telemetry in the selected period."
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
                tickFormatter={(v) => formatChartDate(v)}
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
                labelFormatter={(label) => formatChartDate(label)}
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

      {data.insights && (
        <section id="cache-opportunities" tabIndex={-1} aria-label="Savings opportunities" className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <KpiCard
            label="Potential Additional Savings"
            value={savingsPerReadToken > 0 ? formatMoney(potentialSavings) : "Unavailable"}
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
            label="Cache Reuse"
            value={summary.cache_creation_tokens > 0 ? `${data.insights.metrics.reuse_multiplier}×` : "—"}
            tooltipKey="cache_reuse_multiplier"
          />
        </section>
      )}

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
        />
      </section>
    </div>
  );
}
