import { useEffect, useState } from "react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Database, Gauge, PiggyBank, Sparkles } from "lucide-react";
import { api, formatNumber, formatUsd, type CacheResponse } from "../lib/api";
import { KpiCard } from "../components/KpiCard";

interface Props {
  days: number;
  team: string;
}

export function CacheEfficiency({ days, team }: Props) {
  const [data, setData] = useState<CacheResponse | null>(null);

  useEffect(() => {
    api.cache(days, team).then(setData).catch(console.error);
  }, [days, team]);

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
          value={`${summary.cache_hit_ratio_pct}%`}
          subtext="cache_read / all prompt tokens"
          accent={summary.cache_hit_ratio_pct >= 70 ? "emerald" : "amber"}
          icon={<Gauge className="h-4 w-4" />}
        />
        <KpiCard
          label="Est. Savings via Caching"
          value={formatUsd(summary.estimated_savings_usd)}
          subtext={`vs. uncached input rates (${days}d)`}
          accent="emerald"
          icon={<PiggyBank className="h-4 w-4" />}
        />
        <KpiCard
          label="Cache Read Tokens"
          value={formatNumber(summary.cache_read_tokens)}
          subtext="Billed at 90% discount"
          icon={<Sparkles className="h-4 w-4" />}
        />
        <KpiCard
          label="Uncached Input Tokens"
          value={formatNumber(summary.uncached_input_tokens)}
          subtext={`Cache writes: ${formatNumber(summary.cache_creation_tokens)}`}
          icon={<Database className="h-4 w-4" />}
        />
      </div>

      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <h2 className="mb-4 text-sm font-semibold text-slate-900">Daily Cache Hit Ratio (%)</h2>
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

      <div className="rounded-xl border border-slate-200 bg-white shadow-xs">
        <div className="border-b border-slate-200 px-5 py-3.5">
          <h2 className="text-sm font-semibold text-slate-900">
            Per-User Cache Efficiency (Lowest First)
          </h2>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 bg-slate-50 text-slate-500">
              <tr>
                <th className="px-5 py-2.5 font-medium">Developer</th>
                <th className="px-4 py-2.5 font-medium">Team</th>
                <th className="px-4 py-2.5 text-right font-medium">Hit Ratio</th>
                <th className="px-4 py-2.5 text-right font-medium">Cache Read</th>
                <th className="px-4 py-2.5 text-right font-medium">Total Prompt</th>
                <th className="px-5 py-2.5 text-right font-medium">Est. Saved</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.by_user.map((u) => (
                <tr key={u.user_identifier} className="hover:bg-slate-50/70">
                  <td className="px-5 py-2.5">
                    <div className="font-medium text-slate-900">{u.display_name}</div>
                    <div className="text-[11px] text-slate-500">{u.user_identifier}</div>
                  </td>
                  <td className="px-4 py-2.5 text-slate-600">{u.team_name}</td>
                  <td className="px-4 py-2.5 text-right">
                    <span
                      className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium tabular-nums ${
                        u.cache_hit_ratio_pct < 50
                          ? "bg-amber-50 text-amber-700"
                          : "bg-emerald-50 text-emerald-700"
                      }`}
                    >
                      {u.cache_hit_ratio_pct}%
                    </span>
                  </td>
                  <td className="px-4 py-2.5 text-right tabular-nums text-slate-700">
                    {formatNumber(u.cache_read_tokens)}
                  </td>
                  <td className="px-4 py-2.5 text-right tabular-nums text-slate-600">
                    {formatNumber(u.total_prompt_tokens)}
                  </td>
                  <td className="px-5 py-2.5 text-right font-medium tabular-nums text-emerald-700">
                    {formatUsd(u.estimated_savings_usd)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
