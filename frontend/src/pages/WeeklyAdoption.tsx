import { useEffect, useState } from "react";
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { AlertTriangle, Clock, Monitor, Terminal, TrendingUp } from "lucide-react";
import { api, type AdoptionResponse } from "../lib/api";
import { KpiCard } from "../components/KpiCard";

interface Props {
  team: string;
}

export function WeeklyAdoption({ team }: Props) {
  const [data, setData] = useState<AdoptionResponse | null>(null);

  useEffect(() => {
    api.adoption(8, team).then(setData).catch(console.error);
  }, [team]);

  if (!data) {
    return <div className="p-8 text-sm text-slate-500">Loading weekly adoption trends…</div>;
  }

  const latest = data.weekly[data.weekly.length - 1];
  const prev = data.weekly[data.weekly.length - 2];
  const wauDelta = latest && prev ? latest.wau - prev.wau : null;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold text-slate-900">Weekly Adoption Trends</h1>
        <p className="text-sm text-slate-500">
          Week-over-week WAU, session depth, CLI vs. Desktop mix, tool usage, and API reliability.
        </p>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Latest WAU"
          value={latest ? latest.wau.toLocaleString() : "0"}
          subtext={
            wauDelta !== null
              ? `${wauDelta >= 0 ? "+" : ""}${wauDelta} vs prior week`
              : "Active engineers this week"
          }
          accent="indigo"
          icon={<TrendingUp className="h-4 w-4" />}
        />
        <KpiCard
          label="Sessions / Active User"
          value={latest ? String(latest.sessions_per_user) : "0"}
          subtext={latest ? `${latest.sessions.toLocaleString()} distinct sessions` : undefined}
          icon={<Terminal className="h-4 w-4" />}
        />
        <KpiCard
          label="Active Coding Hours"
          value={latest ? `${latest.active_hours}h` : "0h"}
          subtext="Latest week total"
          accent="emerald"
          icon={<Clock className="h-4 w-4" />}
        />
        <KpiCard
          label="API Error Rate"
          value={latest ? `${latest.error_rate_pct}%` : "0%"}
          subtext={latest ? `${latest.errors} errors` : undefined}
          accent={latest && latest.error_rate_pct > 5 ? "amber" : "default"}
          icon={<AlertTriangle className="h-4 w-4" />}
        />
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs lg:col-span-2">
          <h2 className="mb-4 text-sm font-semibold text-slate-900">
            Weekly Active Users &amp; Sessions
          </h2>
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={data.weekly}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="week_start" tick={{ fontSize: 11 }} tickFormatter={(v) => v.slice(5)} />
                <YAxis yAxisId="left" tick={{ fontSize: 11 }} />
                <YAxis yAxisId="right" orientation="right" tick={{ fontSize: 11 }} />
                <Tooltip />
                <Bar yAxisId="left" dataKey="wau" name="WAU" fill="#4f46e5" radius={[4, 4, 0, 0]} />
                <Line
                  yAxisId="right"
                  type="monotone"
                  dataKey="sessions"
                  name="Sessions"
                  stroke="#10b981"
                  strokeWidth={2}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="space-y-6">
          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <h2 className="mb-3 flex items-center gap-2 text-sm font-semibold text-slate-900">
              <Monitor className="h-4 w-4 text-slate-400" />
              Client Surfaces
            </h2>
            <div className="space-y-3">
              {data.surfaces.map((s) => (
                <div key={s.surface} className="flex items-center justify-between text-xs">
                  <span className="font-medium uppercase text-slate-700">{s.surface}</span>
                  <span className="tabular-nums text-slate-600">
                    {s.users} users · {s.requests.toLocaleString()} reqs
                  </span>
                </div>
              ))}
              {data.surfaces.length === 0 && (
                <p className="text-xs text-slate-400">No surface data yet.</p>
              )}
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <h2 className="mb-3 text-sm font-semibold text-slate-900">API Errors by Category</h2>
            <div className="space-y-2">
              {data.errors.map((e) => (
                <div key={e.error_type} className="flex items-center justify-between text-xs">
                  <span className="font-mono text-slate-700">{e.error_type}</span>
                  <span className="rounded-full bg-rose-50 px-2 py-0.5 font-medium tabular-nums text-rose-700">
                    {e.count}
                  </span>
                </div>
              ))}
              {data.errors.length === 0 && (
                <p className="text-xs text-slate-400">No API errors recorded.</p>
              )}
            </div>
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-slate-200 bg-white shadow-xs">
        <div className="border-b border-slate-200 px-5 py-3.5">
          <h2 className="text-sm font-semibold text-slate-900">Top Tool Calls &amp; Accept Rates</h2>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 bg-slate-50 text-slate-500">
              <tr>
                <th className="px-5 py-2.5 font-medium">Tool</th>
                <th className="px-4 py-2.5 text-right font-medium">Calls</th>
                <th className="px-4 py-2.5 text-right font-medium">Accepted</th>
                <th className="px-4 py-2.5 text-right font-medium">Rejected</th>
                <th className="px-4 py-2.5 text-right font-medium">Accept Rate</th>
                <th className="px-5 py-2.5 text-right font-medium">Avg Duration</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.top_tools.map((t) => (
                <tr key={t.tool_name} className="hover:bg-slate-50/70">
                  <td className="px-5 py-2.5 font-mono font-medium text-slate-900">{t.tool_name}</td>
                  <td className="px-4 py-2.5 text-right tabular-nums">{t.calls.toLocaleString()}</td>
                  <td className="px-4 py-2.5 text-right tabular-nums text-emerald-700">
                    {t.accepted.toLocaleString()}
                  </td>
                  <td className="px-4 py-2.5 text-right tabular-nums text-amber-700">
                    {t.rejected.toLocaleString()}
                  </td>
                  <td className="px-4 py-2.5 text-right tabular-nums">
                    {t.accept_rate_pct !== null ? `${t.accept_rate_pct}%` : "—"}
                  </td>
                  <td className="px-5 py-2.5 text-right tabular-nums text-slate-600">
                    {t.avg_duration_ms} ms
                  </td>
                </tr>
              ))}
              {data.top_tools.length === 0 && (
                <tr>
                  <td colSpan={6} className="px-5 py-6 text-center text-slate-400">
                    No tool calls recorded yet.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
