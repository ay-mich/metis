import { useEffect, useState } from "react";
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
import { Cpu, DollarSign, Download, Layers, Zap } from "lucide-react";
import { api, formatNumber, formatUsd, type SpendResponse } from "../lib/api";
import { downloadCsv } from "../lib/csv";
import { KpiCard } from "../components/KpiCard";

interface Props {
  days: number;
  team: string;
}

export function SpendTokenBurn({ days, team }: Props) {
  const [data, setData] = useState<SpendResponse | null>(null);

  useEffect(() => {
    api.spend(days, team).then(setData).catch(console.error);
  }, [days, team]);

  if (!data) {
    return <div className="p-8 text-sm text-slate-500">Loading spend &amp; token burn…</div>;
  }

  const { summary } = data;
  const avgPerReq =
    summary.total_requests > 0 ? summary.total_cost_usd / summary.total_requests : 0;

  const exportSpendCsv = () => {
    downloadCsv(
      `metis-spend-${days}d.csv`,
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

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Estimated Spend"
          value={formatUsd(summary.total_cost_usd)}
          subtext={`Last ${days} days`}
          accent="indigo"
          icon={<DollarSign className="h-4 w-4" />}
        />
        <KpiCard
          label="Total Tokens"
          value={formatNumber(summary.total_tokens)}
          subtext={`In: ${formatNumber(summary.input_tokens)} · Out: ${formatNumber(summary.output_tokens)}`}
          icon={<Layers className="h-4 w-4" />}
        />
        <KpiCard
          label="API Requests"
          value={summary.total_requests.toLocaleString()}
          subtext={`Avg $${avgPerReq.toFixed(4)} / req`}
          icon={<Zap className="h-4 w-4" />}
        />
        <KpiCard
          label="Cache Read Volume"
          value={formatNumber(summary.cache_read_tokens)}
          subtext={`Cache write: ${formatNumber(summary.cache_creation_tokens)}`}
          accent="emerald"
          icon={<Cpu className="h-4 w-4" />}
        />
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs lg:col-span-2">
          <h2 className="mb-4 text-sm font-semibold text-slate-900">Daily Estimated Spend (USD)</h2>
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={data.daily}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="day" tick={{ fontSize: 11 }} tickFormatter={(v) => v.slice(5)} />
                <YAxis tick={{ fontSize: 11 }} tickFormatter={(v) => `$${v}`} />
                <Tooltip formatter={(val: number) => [formatUsd(val), "Spend"]} />
                <Area
                  type="monotone"
                  dataKey="cost_usd"
                  stroke="#4f46e5"
                  fill="#e0e7ff"
                  strokeWidth={2}
                />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <h2 className="mb-4 text-sm font-semibold text-slate-900">Spend by Model</h2>
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={data.by_model} layout="vertical" margin={{ left: 12 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis type="number" tick={{ fontSize: 11 }} tickFormatter={(v) => `$${v}`} />
                <YAxis
                  type="category"
                  dataKey="model"
                  width={120}
                  tick={{ fontSize: 10 }}
                  tickFormatter={(v: string) => v.replace("claude-", "").slice(0, 18)}
                />
                <Tooltip formatter={(val: number) => [formatUsd(val), "Spend"]} />
                <Bar dataKey="cost_usd" fill="#6366f1" radius={[0, 4, 4, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <h2 className="mb-3 text-sm font-semibold text-slate-900">Spend by Team</h2>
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
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white shadow-xs lg:col-span-2">
          <div className="border-b border-slate-200 px-5 py-3.5">
            <h2 className="text-sm font-semibold text-slate-900">Top Spenders</h2>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 bg-slate-50 text-slate-500">
                <tr>
                  <th className="px-5 py-2.5 font-medium">Developer</th>
                  <th className="px-3 py-2.5 font-medium">Team</th>
                  <th className="px-3 py-2.5 text-right font-medium">Requests</th>
                  <th className="px-3 py-2.5 text-right font-medium">In / Out</th>
                  <th className="px-3 py-2.5 text-right font-medium">Cache Read</th>
                  <th className="px-5 py-2.5 text-right font-medium">Est. Cost</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.top_users.map((u) => (
                  <tr key={u.user_identifier} className="hover:bg-slate-50/70">
                    <td className="px-5 py-2.5">
                      <div className="font-medium text-slate-900">{u.display_name}</div>
                      <div className="text-[11px] text-slate-500">{u.user_identifier}</div>
                    </td>
                    <td className="px-3 py-2.5 text-slate-600">{u.team_name}</td>
                    <td className="px-3 py-2.5 text-right tabular-nums">
                      {u.requests.toLocaleString()}
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-600">
                      {formatNumber(u.input_tokens)} / {formatNumber(u.output_tokens)}
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-emerald-700">
                      {formatNumber(u.cache_read_tokens)}
                    </td>
                    <td className="px-5 py-2.5 text-right font-semibold tabular-nums text-slate-900">
                      {formatUsd(u.cost_usd)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
}
