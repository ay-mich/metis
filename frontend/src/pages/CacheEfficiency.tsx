import { useEffect, useMemo, useState } from "react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { ChevronRight, Database, Gauge, PiggyBank, Sparkles } from "lucide-react";
import { DataTable, type Column } from "../components/DataTable";
import { InfoTooltip } from "../components/InfoTooltip";
import { KpiCard } from "../components/KpiCard";
import { api, formatNumber, formatUsd, type CacheResponse } from "../lib/api";

interface Props {
  days: number;
  team: string;
  agent: string;
  onSelectUser: (userIdentifier: string) => void;
}

type CacheUserRow = CacheResponse["by_user"][number];

export function CacheEfficiency({ days, team, agent, onSelectUser }: Props) {
  const [data, setData] = useState<CacheResponse | null>(null);

  useEffect(() => {
    api.cache(days, team, agent).then(setData).catch(console.error);
  }, [days, team, agent]);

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
        key: "total_prompt",
        label: "Total Prompt",
        tooltipKey: "total_prompt_tokens",
        align: "right",
        sortValue: (u) => u.total_prompt_tokens,
        searchValue: (u) => formatNumber(u.total_prompt_tokens),
        cellClassName: "tabular-nums text-slate-600",
        render: (u) => formatNumber(u.total_prompt_tokens),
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
    ],
    [onSelectUser]
  );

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

      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <h2 className="mb-4 inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900">
          <span>Daily Cache Hit Ratio (%)</span>
          <InfoTooltip tooltipKey="daily_cache_hit_ratio" />
        </h2>
        <div className="h-64">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={data.daily}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis dataKey="day" tick={{ fontSize: 11 }} tickFormatter={(v) => v.slice(5)} />
              <YAxis domain={[0, 100]} tick={{ fontSize: 11 }} tickFormatter={(v) => `${v}%`} />
              <Tooltip formatter={(val: number) => [`${val}%`, "Cache Hit Ratio"]} />
              <Line
                type="monotone"
                dataKey="cache_hit_ratio_pct"
                stroke="#10b981"
                strokeWidth={2}
                dot={false}
              />
            </LineChart>
          </ResponsiveContainer>
        </div>
      </div>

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
